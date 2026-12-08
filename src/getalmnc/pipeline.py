"""The decisions of Almnc, without the HTTP handler: run the layers on a request, learn from its reply.

`Pipeline` holds the layers, the per-conversation memory of what was rewritten, the baselines used for the
compaction trigger, and the background workers for `observe`. `proxy.Proxy` adds the loopback server, login
switching and keepalive on top of it; `worker.py` serves it to almux. Neither adds a rule to the other.
"""
import http.client
import json
import os
import queue
import re
import threading
import time
from urllib.parse import urlsplit

from . import accounts, compact, config
from . import request as rq
from . import sse
from . import upstream, usage
from .memory import redact
from .report import Log, cache_marks, is_cold, log_error, sections

UPSTREAM_TIMEOUT = 900
FUSE_FOR = 40  # messages: a refused rewrite switches the layers off for this much growth, then they are tried again


def _tell(proxy, method, *args):
    """Call `method` on every layer that has it. A failure here must never drop the request."""
    for layer in proxy.layers:
        if hasattr(layer, method):
            try:
                getattr(layer, method)(*args)
            except Exception as exc:
                log_error("tell:" + method, exc, args[0] if args else None, proxy.log)


# What a host such as almux may ask for (decision 0003): the startup listings only, in the host's order, and its own
# settings for them. Every other layer reads almnc's own config.
STARTUP_LAYERS = ("SkillsLayer", "AgentsLayer", "ForceAgentsLayer", "ToolsLayer", "SubTtlLayer", "SysPrefixLayer")
COMPACTION_LAYERS = ("ProjectLayer", "CompactLayer")  # what a host that measures context itself asks for ("layers": "compaction")
HOST_SETTINGS = ("startup", "skills", "tools")

class Ctx:
    """What the layers know about one request.

    `headers` holds the request's own headers, login included, for background jobs that call
    the upstream as the same user. It lives in memory until the job ends and is never written.
    """

    def __init__(self, proxy, headers, kind, sent=None):
        self.cfg, self.state, self.memory_store, self.kind, self.proxy, self.headers = proxy.cfg, proxy.state, proxy.memory_store, kind, proxy, dict(sent or {})
        self.session = headers.get("x-claude-code-session-id") or ""
        self.agent = headers.get("x-claude-code-agent-id") or headers.get("x-claude-code-parent-agent-id") or ""
        self.klass = headers.get("x-claude-code-request-class") or ""
        self.agent_type = headers.get("x-claude-code-agent-type") or ""
        self.parent = headers.get("x-claude-code-parent-agent-id") or ""
        self.lane = self.model = self.cwd = self.project = ""
        self.profile = self.role = ""  # what a host passed for this request (decision 0002)
        self.identity = None  # the host's pane identity (decision 0004)
        self.startup_only = False  # run only STARTUP_LAYERS (decision 0003)
        self.compaction_only = False  # run only COMPACTION_LAYERS
        self.hint_tokens = None  # the host's measured context size, used instead of compact.estimate
        self.hint_cold = None  # the host's cold verdict, used instead of is_cold
        self.thread = None  # "main", "sub", "fork" or None, see rq.thread
        self.frozen_lane = ""  # where startup decisions are kept: a fork reads its parent's, so both send the same bytes
        self.stats = {}
        self.beta = ""  # an anthropic-beta value a layer needs on the request, added to the client's own
        self.cold = False  # the cache this request would have read has expired (see Proxy.rewrite)
        self.recompact = ""  # "on": compact as on a cold return
        self.after = None  # the rewritten body, when a layer changed it
        self.orig = None  # the body as Claude Code sent it, for layers that decide from the whole history


class Baselines(dict):
    """lane -> its smallest main-thread size in tokens, kept in state.db too so a restart does not start the count again.

    Reads fall back to the store; writes and removals go to both. A store error leaves the in-memory value."""

    def __init__(self, state=None):
        super().__init__()
        self.state = state

    def get(self, lane, default=None):
        if lane not in self and self.state is not None:
            try:
                kept = self.state.get(f"baseline:{lane}")
            except Exception:
                kept = None
            if isinstance(kept, int):
                super().__setitem__(lane, kept)
        return super().get(lane, default)

    def __getitem__(self, lane):
        if self.get(lane) is None:
            raise KeyError(lane)
        return super().__getitem__(lane)

    def __setitem__(self, lane, tokens):
        super().__setitem__(lane, tokens)
        self._put(lane, tokens)

    def pop(self, lane, *default):
        self._put(lane, None)
        return super().pop(lane, *default)

    def _put(self, lane, value):
        if self.state is not None:
            try:
                self.state.put(f"baseline:{lane}", value)
            except Exception:
                pass


class Pipeline:
    def __init__(self, cfg, state=None, layers=(), log=None, memory_store=None):
        up = urlsplit(cfg["upstream"])
        if up.scheme not in ("http", "https") or not up.netloc:
            raise ValueError(f"upstream must be an http(s) URL, got {cfg['upstream']!r}")
        self.cfg, self.state, self.memory_store, self.layers = cfg, state, memory_store, list(layers)  # state.db and almnc.db: two connections
        self.log = log or Log(config.home() / "logs" / "requests.jsonl")
        self.secure, self.netloc, self.base = up.scheme == "https", up.netloc, up.path.rstrip("/")
        self.host, self.port = up.hostname, up.port or (443 if self.secure else 80)
        # The environment as launched: HTTPS-proxy mode later points the child's proxy at this process.
        self.env = dict(os.environ)
        self.hop = self.hop_for(self.host)
        self.ctx = upstream.context(cfg, self.env) if self.secure else None
        self.last_seen = {}  # lane -> start time of its previous request; state.db keeps it across a restart
        self.fused = {}  # lane -> why its rewrites were switched off
        self.baseline = Baselines(state)  # a compaction starts a new lane
        self.started, self.count = time.time(), 0
        self._jobs, self._slow = queue.Queue(), queue.Queue()
        threading.Thread(target=self._work, args=(self._jobs,), daemon=True).start()
        threading.Thread(target=self._work, args=(self._slow,), daemon=True).start()  # model calls: their network waits stay off the first

    def hop_for(self, host):
        """The corporate proxy to reach `host` through, or None to connect directly."""
        hop = upstream.find(self.cfg, host, self.env)
        return hop if hop and hop.supported else None

    def connect(self):
        cls = http.client.HTTPSConnection if self.secure else http.client.HTTPConnection
        kw = {"context": self.ctx} if self.secure else {}
        if not self.hop:
            return cls(self.netloc, timeout=UPSTREAM_TIMEOUT, **kw)
        conn = cls(self.hop.host, self.hop.port, timeout=UPSTREAM_TIMEOUT, **kw)
        conn.set_tunnel(self.host, self.port, self.hop.headers)
        return conn

    def is_fused(self, lane: str, size: int = 0) -> bool:
        """True while a refusal of this conversation's rewritten form holds. It lapses after FUSE_FOR more messages
        (an old mark without a count lapses at once), so Almnc, which turned Claude Code's own compaction off, can compact."""
        if lane not in self.fused and self.state is not None:
            kept = self.state.get(f"fused:{lane}")
            if kept:
                self.fused[lane] = kept
        mark = self.fused.get(lane)
        at = mark.get("at") if isinstance(mark, dict) else None
        if mark and not (isinstance(at, int) and size < at + FUSE_FOR):
            self.fused.pop(lane, None)  # the stored mark stays until a new refusal replaces it
            return False
        return lane in self.fused

    def fuse(self, lane: str, why: str, size: int = 0):
        """Stop rewriting one conversation for FUSE_FOR messages: the upstream refused its rewritten form."""
        mark = {"why": why, "at": size}
        self.fused[lane] = mark
        if self.state is not None:
            try:
                self.state.put(f"fused:{lane}", mark)
            except Exception:  # the mark only outlasts this run; a store error must not drop this reply
                pass

    def rewrite(self, raw: bytes, ctx: Ctx):
        """Return (bytes to send, parsed original or None)."""
        try:
            orig = json.loads(raw)
        except (ValueError, RecursionError):
            return raw, None
        if not isinstance(orig, dict) or not isinstance(orig.get("messages"), list):
            return raw, None
        try:
            ctx.model = str(orig.get("model") or "")
            ctx.lane = rq.lane_key(ctx.session, ctx.agent, orig["messages"])
            ctx.thread = rq.thread(ctx, orig)
            if ctx.thread == "sub" and ctx.agent_type in ("", "custom"):
                system = orig.get("system", "")
                text = system if isinstance(system, str) else "\n".join(
                    b.get("text", "") for b in (system or []) if isinstance(b, dict) and isinstance(b.get("text"), str))
                roles = set(re.findall(r"^Almnc role: (almnc:[a-z-]{1,48})\r?$", text, re.M))
                if len(roles) == 1:
                    ctx.agent_type = roles.pop()
            ctx.frozen_lane = rq.lane_key(ctx.session, ctx.parent, orig["messages"]) if ctx.thread == "fork" else ctx.lane
            ctx.cwd = rq.working_dir(orig)
            ctx.after, ctx.orig = None, orig
            before = self.seen(ctx.lane) if ctx.lane else None  # the same gap `finish` logs as `idle`
            ctx.cold = ctx.hint_cold if ctx.hint_cold is not None else (
                before is not None and is_cold(time.time() - before, cache_marks(orig)["ttl"]))
            size = len(orig["messages"])
            layers = self.layers
            only = STARTUP_LAYERS if ctx.startup_only else COMPACTION_LAYERS if ctx.compaction_only else None
            if only:  # a host that runs its own pipeline wants only these layers (decision 0003)
                by_name = {type(layer).__name__: layer for layer in self.layers}
                layers = [by_name[name] for name in only if name in by_name]
            if not layers or self.is_fused(ctx.lane, size) or self.is_fused(ctx.frozen_lane, size):
                return raw, orig
            work = json.loads(raw)
        except Exception as exc:  # fail open before any layer runs; nothing is indexed under a half-known lane
            ctx.stats["error"] = f"{type(exc).__name__}: {exc}"[:300]
            return raw, None
        try:
            for layer in layers:
                layer.transform(work, ctx)
            if work == orig:
                return raw, orig
            sent = rq.dumps(work)
        except Exception as exc:  # fail open: a broken layer must never block a turn
            ctx.stats["error"] = f"{type(exc).__name__}: {exc}"[:300]
            return raw, orig
        ctx.after = work
        return sent, orig

    def decide(self, raw: bytes, headers, kind, started=None, recompact=False, scope=None, startup_only=False, settings=None,
               compaction_only=False, context_tokens=None, cold=None):
        """What to do with one request: (ctx, bytes to send, parsed original, refusal).

        `headers` is a mapping or (name, value) pairs; `kind` is "messages", "count_tokens" or None. Only Claude Code's
        own model requests (they carry a session id) get a ctx and are rewritten; anything else comes back untouched.
        `refusal` is None, or (status, payload) to answer with instead of sending anything upstream (the compaction
        trigger). Every failure fails open. Both `Proxy` and `worker.py` call this, so they cannot differ."""
        pairs = list(headers.items() if hasattr(headers, "items") else headers)
        marks = {k.lower(): v for k, v in pairs if k.lower().startswith("x-claude-code-")}
        ctx = Ctx(self, marks, kind, pairs) if kind and marks.get("x-claude-code-session-id") else None
        started = time.time() if started is None else started
        if ctx and recompact:
            ctx.recompact = "on"
        if ctx and scope and scope[0]:
            ctx.profile, ctx.role = str(scope[0]), str(scope[1] or "")
        if ctx and startup_only:
            ctx.startup_only = True
        if ctx and compaction_only:
            ctx.compaction_only = True
        if ctx:
            ctx.hint_tokens, ctx.hint_cold = context_tokens, cold
        if ctx and isinstance(settings, dict):  # a host's own settings for this request, over almnc's (decision 0003)
            ctx.cfg = {**ctx.cfg, **{key: {**ctx.cfg.get(key, {}), **value} for key, value in settings.items()
                                     if key in HOST_SETTINGS and isinstance(value, dict)}}
        try:
            sent, orig = self.rewrite(raw, ctx) if ctx else (raw, None)
        except Exception:  # fail open, whatever went wrong
            sent, orig = raw, None
        if ctx and ctx.profile and ctx.thread and orig and self.memory_store is not None and ctx.kind == "messages":
            try:  # never allowed to fail the request
                from . import library
                library.record_host_usage(self.memory_store, (ctx.profile, ctx.role), ctx.cwd,  # keyed as almux keys it
                                          ctx.agent_type if ctx.thread == "sub" else "", ctx.lane, orig["messages"])
            except Exception as error:
                ctx.stats["host_usage_error"] = repr(error)
        try:
            tokens = 0 if ctx.startup_only else self.too_long(ctx, orig)  # compaction does not run for a startup-only host
        except Exception:  # fail open
            tokens = 0
        if not tokens:
            return ctx, sent, orig, None
        self.log.write({"ts": round(started, 3), "kind": "messages", "session": ctx.session, "lane": ctx.lane,
                        "status": 400, "too_long": tokens, "baseline": self.baseline.get(ctx.lane)})
        self.count += 1
        limit = self.baseline[ctx.lane] + self.cfg["compaction"]["working_tokens"]
        return ctx, sent, orig, (400, {"type": "error", "error": {"type": "invalid_request_error",
                                       "message": f"prompt is too long: {tokens} tokens > {limit} maximum"}})

    def too_long(self, ctx, orig) -> int:
        """The size in tokens of a main-thread request that has grown compaction.working_tokens past its baseline, else 0."""
        cfg = self.cfg["compaction"]
        room = cfg.get("working_tokens") or 0
        if not (ctx and orig and ctx.kind == "messages" and ctx.thread == "main" and ctx.lane and cfg["enabled"] and room):
            return 0
        messages = orig["messages"]
        if compact.SUMMARY_TASK in "\n".join(b.get("text", "") for b in rq.blocks(messages[-1] if messages else None)):
            self.baseline.pop(ctx.lane, None)
            return 0
        tokens = ctx.hint_tokens if ctx.hint_tokens is not None else compact.estimate(
            orig, ctx, messages, seen=False if self.state is not None else None)
        base = self.baseline.get(ctx.lane)
        if base is None or tokens < base:
            self.baseline[ctx.lane] = tokens
            return 0
        return tokens if tokens > base + room else 0

    def seen(self, lane):
        """When the lane's previous request started, from memory or else from before the last restart."""
        return self.last_seen.get(lane) or (self.state.get(f"seen:{lane}") if self.state is not None else None)

    def track_usage(self, ctx, orig, reply, status, tee, record):
        """Per-run usage, cache breaks and the 5-hour window. Observation only: a failure is logged, never raised."""
        if self.state is None or ctx.kind != "messages":
            return
        try:
            tokens = sum(v for k, v in (reply["usage"] if reply else {}).items()
                         if k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                         and isinstance(v, int))
            if ctx.lane and ctx.thread in ("main", "sub") and reply and orig:
                calls = [b.get("name") for b in rq.blocks(next((m for m in reversed(orig["messages"][:-1])
                                                                if m.get("role") == "assistant"), None))
                         if b.get("type") == "tool_use"]
                turns = rq.human_turns(orig["messages"])
                task = " ".join(redact(rq.human_text(orig["messages"][turns[0]])).split())[:80] if turns else ""
                broke = usage.record(self.state, ctx.lane, reply["usage"], calls, task, "compaction" in ctx.stats)
                if broke and ctx.thread == "main":
                    record["cache_break"] = broke
            limit = accounts.is_limit(status, tee)
            if tokens or limit:
                usage.window(self.state, self.account_name(ctx), time.time(), tokens, limit)
        except Exception as exc:
            log_error("usage", exc, ctx, self.log)

    @staticmethod
    def account_name(ctx):
        return ctx.stats.get("login") or "main"

    def forecast_note(self, ctx, sent, folder):
        """`sent` with a usage line on the newest user message when the main thread is on pace to hit the limit."""
        if self.state is None or ctx.kind != "messages" or ctx.thread != "main":
            return sent
        try:
            line = usage.forecast(self.state, accounts.name(folder) if folder else "main", time.time())
            if not line:
                return sent
            work = json.loads(sent)
            usage.append_note(work["messages"], line)
            return rq.dumps(work)
        except Exception as exc:
            log_error("usage", exc, ctx, self.log)
            return sent

    def finish(self, ctx, orig, raw, sent, status, tee, started):
        reply = sse.parse(tee) if status == 200 and ctx.kind == "messages" and tee else None
        record = {"ts": round(started, 3), "ms": int((time.time() - started) * 1000), "kind": ctx.kind,
                  "session": ctx.session, "agent": ctx.agent[:16], "lane": ctx.lane, "class": ctx.klass,
                  "model": ctx.model, "status": status, "bytes_in": len(raw), "bytes_out": len(sent)}
        if orig:
            record["messages"] = len(orig["messages"])
        if reply:
            record["usage"] = {k: v for k, v in reply["usage"].items() if isinstance(v, int)}
            if reply.get("model"):
                record["answered"] = reply["model"]  # the model that really replied
        if orig and ctx.kind == "messages":
            try:  # observation only: from the client's own body, and never allowed to fail the request
                record["cache"] = cache_marks(orig)
                before = self.seen(ctx.lane) if ctx.lane else None
                if ctx.lane:
                    self.last_seen[ctx.lane] = started
                    if self.state is not None:
                        self.state.put(f"seen:{ctx.lane}", started)
                if before is not None:
                    record["idle"] = round(max(0.0, started - before), 1)
                if ctx.agent:  # which sub-agent this is, and (first request of its thread only) what it was asked, for `almnc report`
                    record["agent_type"] = ctx.agent_type[:40]
                    turns = rq.human_turns(orig["messages"])
                    if before is None and turns:
                        record["task"] = " ".join(redact(rq.human_text(orig["messages"][turns[0]])).split())[:80]
            except Exception:
                record.pop("cache", None)
        record.update(ctx.stats)
        self.track_usage(ctx, orig, reply, status, tee, record)
        if orig and reply and len(orig["messages"]) <= 3 and orig.get("tools"):
            record["sections"] = sections(ctx.after or orig)
            if ctx.after:
                record["sections_before"] = sections(orig)
        self.log.write(record)
        self.count += 1
        _tell(self, "outcome", ctx, orig, status)  # a few counters under a lock: no I/O
        if reply and orig:
            for layer in self.layers:
                if hasattr(layer, "observe"):
                    self._jobs.put((layer, ctx, orig, reply))

    def _work(self, jobs):
        while True:
            job = jobs.get()
            try:
                if job is None:
                    return
                layer, ctx, orig, reply = job
                if jobs is self._jobs and getattr(layer, "slow", False):
                    self._slow.put(job)  # handed on once the earlier layers' jobs for this reply are done: indexing first
                    continue
                layer.observe(ctx, orig, reply)
            except Exception as exc:  # background work never reaches the user
                self.log.write({"ts": time.time(), "kind": "error", "where": "observe", "error": f"{type(exc).__name__}: {exc}"[:300]})
            finally:
                jobs.task_done()

    def drain(self, timeout=10.0):
        """Wait for background work (indexing, summaries) to finish. Used at shutdown."""
        end = time.time() + timeout
        while (self._jobs.unfinished_tasks or self._slow.unfinished_tasks) and time.time() < end:  # a job is handed to _slow before _jobs marks it done
            time.sleep(0.02)
