"""`almnc worker`: Almnc's layers as a worker for a host (almux), with no proxy of its own.

Transport: newline-delimited JSON on stdin and stdout, one reply line per request line. Bodies travel as text.
Nothing else is ever written to stdout; notices go to stderr.

    {"id": 1, "call": "hello", "host_version": "0.1.0"}
      -> {"id": 1, "ok": true, "name": "almnc", "version": "...", "protocol": 2, "capabilities": ["rewrite", "observe", "startup_only", "hints"]}
    {"id": 2, "call": "rewrite", "request_id": "r1", "headers": {...}, "body": "<request JSON text>",
     "login": "work", "profile": "default", "recompact": false, "kind": "messages",
     "identity": {"role": "builder", "session": "s2", "lead": "s1", "feature": "f", "attempt": 1, ...}}  optional
      -> {"id": 2, "ok": true, "body": "<text to send>", "beta": "<anthropic-beta value to add>"}
      or {"id": 2, "ok": true, "reply": {"status": 400, "body": "<JSON text>"}}   answer with this instead of sending
    {"id": 3, "call": "observe", "request_id": "r1", "status": 200, "login": "work", "reply_body": "<reply text>"}
      -> {"id": 3, "ok": true, "hints": {}}
    With "hints" (protocol 2) a rewrite may add "layers": "compaction" (only the compaction layer and trigger),
    "context_tokens" (the host's measured context size) and "cold" (the host's verdict that the cache expired).
    Each given hint replaces almnc's own estimate or verdict for that request; absent hints change nothing.
    A failed call answers {"id": N, "ok": false, "error": "..."} and the host skips this worker for that request.

The rewrite is `Pipeline.decide`, the same call `almnc serve` makes, so the same body gives the same bytes. Keepalive and
login switching do not exist here: the host is the proxy and owns both. The login named in `rewrite` is only recorded.
"""
import json
import sys
import time
from collections import OrderedDict

from . import __version__, config
from .pipeline import Pipeline

PROTOCOL = 2
KEEP = 256  # requests whose `observe` may still arrive
from . import layerdata

IDENTITY = ("role", "session", "parent", "lead", "feature", "profile", "project", "worktree", "config_home")


class Worker:
    def __init__(self, pipeline: Pipeline):
        self.pipeline = pipeline
        self.open = OrderedDict()  # request_id -> (ctx, orig, raw, sent, started)
        self.host_version = ""

    def handle(self, msg: dict) -> dict:
        call = msg.get("call")
        try:
            if call == "hello":
                self.host_version = str(msg.get("host_version") or "")
                return {"ok": True, "name": "almnc", "version": __version__, "protocol": PROTOCOL,
                        "capabilities": ["rewrite", "observe", "startup_only", "hints", "layers"],
                        "layers_version": layerdata.VERSION}
            if call == "rewrite":
                return self.rewrite(msg)
            if call == "observe":
                return self.observe(msg)
            return {"ok": False, "error": f"unknown call {call!r}"}
        except Exception as exc:  # the host skips this worker for the request; the loop goes on
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}

    def rewrite(self, msg):
        raw = str(msg.get("body") or "").encode("utf-8")
        headers = {str(k): str(v) for k, v in (msg.get("headers") or {}).items()}
        started = time.time()
        tokens, cold = msg.get("context_tokens"), msg.get("cold")
        tokens = tokens if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0 else None
        cold = cold if isinstance(cold, bool) else None
        ctx, sent, orig, refusal = self.pipeline.decide(raw, headers, msg.get("kind") or "messages", started,
                                                         recompact=bool(msg.get("recompact")),
                                                         scope=(str(msg["profile"]), str(msg.get("role") or "")) if msg.get("profile") else None,
                                                         startup_only=msg.get("layers") == "startup", settings=msg.get("settings"),
                                                         compaction_only=msg.get("layers") == "compaction",
                                                         context_tokens=tokens, cold=cold)
        if ctx:
            ctx.stats["login"] = str(msg.get("login") or "main")
            if msg.get("profile"):
                ctx.stats["profile"] = str(msg["profile"])
                if msg.get("role"):
                    ctx.stats["role"] = str(msg["role"])
            ident = identity(msg.get("identity"))
            if ident:
                if msg.get("request_id"):
                    ident["request_id"] = str(msg["request_id"])[:64]  # keys the records this request writes, so a replay adds none
                ctx.identity = ctx.stats["identity"] = ident
                if self.pipeline.memory_store is not None:
                    from . import layers
                    try:
                        layers.remember(self.pipeline.memory_store, ident)
                    except Exception as exc:
                        from . import report
                        report.log_error("worker:identity", exc)
            if msg.get("request_id"):
                ctx.stats["host_request_id"] = str(msg["request_id"])[:64]
        if refusal:
            return {"ok": True, "reply": {"status": refusal[0], "body": json.dumps(refusal[1])}}
        if ctx and msg.get("request_id"):
            self.open[str(msg["request_id"])] = (ctx, orig, raw, sent, started)
            while len(self.open) > KEEP:
                self.open.popitem(last=False)
        return {"ok": True, "body": sent.decode("utf-8"), "beta": ctx.beta if ctx else ""}

    def observe(self, msg):
        job = self.open.pop(str(msg.get("request_id") or ""), None)
        if job:
            ctx, orig, raw, sent, started = job
            ctx.stats["login"] = str(msg.get("login") or ctx.stats.get("login") or "main")
            self.pipeline.finish(ctx, orig, raw, sent, int(msg.get("status") or 0),
                                 str(msg.get("reply_body") or "").encode("utf-8"), started)
        return {"ok": True, "hints": {}}


def _encodable(s):
    try:
        s.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def identity(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("session"), str) or not raw["session"]:
        return None
    out = {k: str(raw[k])[:200] for k in IDENTITY if isinstance(raw.get(k), str) and raw[k] and _encodable(raw[k])}
    if type(raw.get("attempt")) is int and 0 < raw["attempt"] <= 999_999_999:
        out["attempt"] = raw["attempt"]
    if not out.get("session"):
        return None
    return out


def serve(stdin=None, stdout=None, worker=None) -> int:
    for stream in (sys.stdin, sys.stdout):  # the protocol is UTF-8 whatever the machine's locale is (a Rust host writes raw UTF-8)
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    stdin, out = stdin or sys.stdin, stdout or sys.stdout
    if worker is None:
        from .proxy import build_layers
        cfg = config.load()
        layers, memory, store = build_layers(cfg)
        worker = Worker(Pipeline(cfg, state=memory.state, memory_store=store, layers=layers))
    sys.stdout = sys.stderr  # a stray print must not corrupt the protocol
    try:
        for line in stdin:
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
                reply = worker.handle(msg) if isinstance(msg, dict) else {"ok": False, "error": "not an object"}
                reply = {"id": msg.get("id") if isinstance(msg, dict) else None, **reply}
            except ValueError:
                reply = {"id": None, "ok": False, "error": "not JSON"}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        worker.pipeline.drain()
    finally:
        sys.stdout = out
    return 0
