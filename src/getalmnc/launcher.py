"""Start the proxy, then run Claude Code pointed at it."""
import hmac
import http.client
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

from . import config
from . import proxy as proxy_mod


def find_claude():
    """The Claude Code executable, or None."""
    override = os.environ.get("ALMNC_CLAUDE")
    if override:
        return override
    found = shutil.which("claude")
    if found:
        return found
    home = Path.home()
    for cand in (home / ".local/bin/claude", home / ".local/bin/claude.exe", home / ".claude/local/claude"):
        if cand.exists():
            return str(cand)
    return None


def child_env(url: str, parent=None, cfg=None) -> dict:
    """Claude Code's environment. Its login is left alone: no key or token is set here."""
    env = dict(os.environ if parent is None else parent)
    env.setdefault("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "1000000")
    env.setdefault("CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS", "100000")
    env["ANTHROPIC_BASE_URL"] = url
    # A custom base URL makes Claude Code hide model features it cannot verify through
    # a gateway. This relay changes none of them, so say it is the first-party API.
    env["_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL"] = "1"
    env["ALMNC_PROXY"] = url
    # Behind a corporate proxy Claude Code would send its requests for this loopback address to that proxy.
    keep = (env.pop("no_proxy", "") + "," + env.get("NO_PROXY", "")).replace(" ", "").split(",")
    env["NO_PROXY"] = ",".join(dict.fromkeys([h for h in keep if h] + ["localhost", "127.0.0.1", "::1"]))
    return env


def with_memory_tools(args, cfg):
    """Add the memory tools' MCP server to Claude Code's arguments, unless turned off."""
    memory = cfg["memory"]["enabled"] and cfg["memory"]["tools"]
    if not memory or "--strict-mcp-config" in args:
        return args
    from . import mcp

    path = config.home() / "mcp.json"
    try:
        draft = path.with_name(f"mcp.json.{os.getpid()}.tmp")
        draft.write_text(json.dumps(mcp.client_config(cfg), indent=2), encoding="utf-8")
        os.replace(draft, path)
    except OSError:
        return args
    return [f"--mcp-config={path}", *args]


def with_profile(args, cfg):
    """Add the clean profile (the user's own setup minus the off plugins, hooks and skills) to Claude Code's arguments."""
    from . import profile

    try:
        flags, notes = profile.prepare(cfg, args)
    except Exception as exc:  # a broken profile must not stop Claude Code, but it must be said
        flags, notes = [], [f"the clean profile is off for this run: {type(exc).__name__}: {exc}"]
    for note in notes:
        print(f"Almnc: {note}", file=sys.stderr)
    return [*flags, *args]


ONE_VALUE = frozenset("""--agent --agents --append-system-prompt --autocompact --debug-file --effort --environment
--fallback-model --input-format --json-schema --max-budget-usd --model -n --name --output-format --permission-mode
--permission-prompts --plugin-dir --plugin-url --remote-control-session-name-prefix --session-id --setting-sources
--settings --system-prompt --system-prompt-snapshot""".split())
MANY_VALUES = frozenset("--add-dir --allowedTools --allowed-tools --betas --disallowedTools --disallowed-tools --file --mcp-config --tools".split())
MAYBE_VALUE = frozenset("-d --debug --cloud --from-pr -r --resume --prompt-suggestions --remote-control --teleport -w --worktree".split())
NO_VALUE = frozenset("""-p --print -c --continue --allow-dangerously-skip-permissions --ax-screen-reader --bg --background --bare --brief
--chrome --no-chrome --dangerously-skip-permissions --desktop --disable-slash-commands --exclude-dynamic-system-prompt-sections
--fork-session --forward-subagent-text -h --help --ide --include-hook-events --include-partial-messages --no-session-persistence
--replay-user-messages --restricted --safe-mode --strict-mcp-config --tmux --verbose -v --version""".split())
SUBCOMMANDS = frozenset("""accept-program agents attach auth auto-mode doctor gateway import install logs mcp plugin plugins purge
respawn rm setup-token stop kill ultrareview update upgrade""".split())


def one_prompt(args):
    """Claude Code takes only the first bare word as the prompt, so join all the bare words into one argument."""
    kept, words, i = [], [], 0
    while i < len(args):
        a = args[i]
        bare = not a.startswith("-") or a == "-"
        if a == "--":
            words += args[i + 1:]
            kept.append(a)
            break
        if bare:
            if not words and a in SUBCOMMANDS:
                return list(args)
            words.append(a)
        elif "=" in a or a in NO_VALUE:
            kept.append(a)
        else:
            kept.append(a)
            nxt = args[i + 1] if i + 1 < len(args) else None
            if a in ONE_VALUE and nxt is not None:
                kept.append(nxt)
                i += 1
            elif a in MANY_VALUES:
                while i + 1 < len(args) and not args[i + 1].startswith("-"):
                    i += 1
                    kept.append(args[i])
            elif nxt is not None and not nxt.startswith("-"):
                kept.append(nxt)
                i += 1
        i += 1
    return [*kept, " ".join(words)] if words else kept


def https_session(cfg):
    """A tls.Session when this launch should run in HTTPS-proxy mode, else None (and says why)."""
    asked = os.environ.get("ALMNC_HTTPS", "").lower()
    if asked in ("0", "false", "no", "off") or not (cfg["remote_control"] or cfg.get("code_mode") or asked in ("1", "true", "yes", "on")):
        return None
    from urllib.parse import urlsplit

    from . import tls, upstream

    hop = upstream.find(cfg, urlsplit(cfg["upstream"]).hostname or "")  # the user's own proxy, before the child's is set
    if hop and not hop.supported:
        reason = f"the {hop.scheme}:// proxy from {hop.source} is not supported"
    elif urlsplit(cfg["upstream"]).scheme != "https":
        reason = "the upstream is not https"
    else:
        try:
            return tls.Session(urlsplit(cfg["upstream"]).hostname, extra_ca=os.environ.get("NODE_EXTRA_CA_CERTS"))
        except (RuntimeError, OSError) as exc:
            reason = str(exc)
    print(f"Almnc: HTTPS-proxy mode is off for this session ({reason}); features requiring HTTPS-proxy mode are unavailable.",
          file=sys.stderr)
    return None


def https_env(session, port: int, parent=None, cfg=None) -> dict:
    """Claude Code's environment in HTTPS-proxy mode: its base URL untouched, this proxy as HTTPS_PROXY."""
    env = dict(os.environ if parent is None else parent)
    env.setdefault("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "1000000")
    env.setdefault("CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS", "100000")
    for name in ("ANTHROPIC_BASE_URL", "_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL", "https_proxy", "no_proxy"):
        env.pop(name, None)
    if cfg and cfg.get("code_mode"):
        env.setdefault("CLAUDE_CODE_EXPERIMENTAL_CODE_MODE", "1")
    env["HTTPS_PROXY"] = session.proxy_url(port)
    env["NODE_EXTRA_CA_CERTS"] = str(session.bundle)
    # Local servers (MCP, memory workers) are reached directly; nothing may bypass the proxy for the upstream.
    current = (os.environ if parent is None else parent).get("NO_PROXY") or ""
    keep = [h for h in current.replace(" ", "").split(",") if h and h != "*" and not session.host.endswith(h.lstrip("*."))]
    env["NO_PROXY"] = ",".join(dict.fromkeys(keep + ["localhost", "127.0.0.1", "::1"]))
    env["ALMNC_PROXY"] = f"http://127.0.0.1:{port}"
    _git_basic_proxy_auth(env)
    return env


def _git_basic_proxy_auth(env: dict):
    """Make git send the proxy credentials with its first CONNECT. By default git waits for a 407 challenge, so a
    proxy that answers without one (or an older one still running) leaves every push failing. Appends to any
    GIT_CONFIG_COUNT the user already set."""
    try:
        n = max(int(env.get("GIT_CONFIG_COUNT") or 0), 0)
    except ValueError:
        n = 0
    env[f"GIT_CONFIG_KEY_{n}"] = "http.proxyAuthMethod"
    env[f"GIT_CONFIG_VALUE_{n}"] = "basic"
    env["GIT_CONFIG_COUNT"] = str(n + 1)


def serve_file():
    return config.home() / "serve.json"


def publish(port: int, token: str, key: str):
    """Tell `almnc` where `almnc serve` listens, the address secret and the key that proves it. This user only."""
    # written beside it and moved into place, so a reader never finds the file half written
    draft = serve_file().with_name(f"serve.json.{os.getpid()}.tmp")
    fd = os.open(draft, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"port": port, "token": token, "key": key}, handle)
    os.replace(draft, serve_file())


def unpublish(token: str):
    """Remove serve.json, unless another `almnc serve` has written its own since."""
    try:
        if json.loads(serve_file().read_text(encoding="utf-8")).get("token") == token:
            serve_file().unlink()
    except (OSError, ValueError, AttributeError):
        pass


def shared(port: int):
    """The address of a running `almnc serve` of this version on `port`, or None.

    Something answering on the port is not enough: it must prove it holds the key in serve.json
    by answering a random challenge. The key is never sent, and unlike the token it is in no request path.
    """
    from . import __version__

    try:
        info = json.loads(serve_file().read_text(encoding="utf-8"))
        token, key = info["token"], info["key"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if info.get("port") != port or not all(isinstance(x, str) and x for x in (token, key)):
        return None
    challenge = secrets.token_hex(16)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.5)
    try:
        conn.request("GET", f"/almnc/health?challenge={challenge}")
        answer = json.loads(conn.getresponse().read(65536))
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()
    if not isinstance(answer, dict) or answer.get("almnc") != __version__ or not isinstance(answer.get("proof"), str):
        return None
    want = hmac.new(key.encode(), challenge.encode(), "sha256").hexdigest()
    return f"http://127.0.0.1:{port}/{token}" if hmac.compare_digest(answer["proof"].encode("utf-8", "replace"), want.encode()) else None


def start(cfg):
    """Start a proxy on a free loopback port. Returns (proxy, server, url)."""
    proxy = proxy_mod.build(cfg)
    server = proxy.serve()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return proxy, server, f"http://127.0.0.1:{server.server_address[1]}/{proxy.token}"


def run(args, cfg) -> int:
    exe = find_claude()
    if not exe:
        print("Almnc: Claude Code was not found. Install it (https://code.claude.com/docs/en/setup) "
              "or set ALMNC_CLAUDE to its path.", file=sys.stderr)
        return 127
    code_mode = cfg.get("code_mode", False)
    # A base URL the user already set (a company gateway) becomes the upstream.
    outer = os.environ.get("ANTHROPIC_BASE_URL")
    if outer and not os.environ.get("ALMNC_UPSTREAM"):
        cfg["upstream"] = outer
    if code_mode and (outer or cfg["upstream"].rstrip("/") != "https://api.anthropic.com"):
        print("Almnc: native Code Mode needs a direct Anthropic endpoint. Your configured upstream is preserved.", file=sys.stderr)
        return 2
    # A proxy already running (`almnc serve`) is shared: it outlives this command, so
    # background sessions started from Claude Code keep a working address.
    session = https_session(cfg) if not outer else None
    if code_mode and session is None:
        print("Almnc: Code Mode needs HTTPS-proxy mode. Check OpenSSL and ALMNC_HTTPS, or launch with code_mode off.", file=sys.stderr)
        return 2
    url = shared(cfg["port"]) if not (outer or session) else None
    proxy = server = None
    if not url:
        proxy, server, url = start(cfg)
        proxy.tls = session
    env = https_env(session, server.server_address[1], cfg=cfg) if session else child_env(url, cfg=cfg)
    args = with_memory_tools(list(args), cfg)
    args = one_prompt(with_profile(args, cfg))
    # Ctrl+C belongs to Claude Code. A handler (not SIG_IGN) so the child does not inherit it.
    previous = signal.signal(signal.SIGINT, lambda *_: None)
    try:
        return subprocess.call([exe, *args], env=env)
    finally:
        signal.signal(signal.SIGINT, previous)
        if proxy:
            proxy.keepalive.stop_all()
            proxy.drain(60)  # summary calls may still be running
            for layer in proxy.layers:
                getattr(layer, "close", lambda: None)()
            server.shutdown()
        if session:
            session.close()
