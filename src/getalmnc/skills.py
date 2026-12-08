"""Scan skills and plugins with SkillSpector before they are installed.

The scanner runs as a separate program and is never imported. Everything fetched is untrusted: it is
fetched into a quarantine folder, nothing in it is ever run, and only folders holding a SKILL.md are
copied out, without their links, and only after a SAFE scan.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import config

VERDICTS = {"SAFE": 0, "CAUTION": 1, "DO_NOT_INSTALL": 2}
ERROR = 3  # the scanner is missing, failed, or gave an answer that cannot be read
INSTALL = "uv tool install git+https://github.com/NVIDIA/skillspector.git"
SEVERITY = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
SKIP = {".git", "node_modules"}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
SCAN_SECONDS = 900  # one plugin took over 3 minutes on the owner's machine


def claude_dir() -> Path:
    """Claude Code's config folder: CLAUDE_CONFIG_DIR when set (a second account), else ~/.claude."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def scanner():
    """The scanner command as a list, or None. ALMNC_SKILLSPECTOR overrides it (a path, or a JSON list)."""
    override = os.environ.get("ALMNC_SKILLSPECTOR")
    if override:
        return json.loads(override) if override.startswith("[") else [override]
    found = shutil.which("skillspector")
    if found:
        return [found]
    for cand in (Path.home() / ".local/bin/skillspector.exe", Path.home() / ".local/bin/skillspector"):
        if cand.exists():
            return [str(cand)]
    return None


LINK_TAGS = {getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C), getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)}


def linked(path) -> bool:
    """A symlink or a Windows junction (Python 3.10 cannot tell the latter). Neither is followed or copied."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    # only link tags: OneDrive's cloud files are reparse points too, and are plain files
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) in LINK_TAGS


def result(verdict, score=None, issues=(), error=""):
    return {"verdict": verdict, "score": score, "issues": list(issues), "error": error}


def parse(code: int, out: bytes, err: bytes) -> dict:
    """The scanner's answer. The verdict comes from the report, not the exit code (0 covers SAFE and CAUTION)."""
    tail = (err or b"").decode("utf-8", "replace").strip()[-400:]
    if code == 2:
        return result("ERROR", error=tail or "the scanner failed (exit 2)")
    try:
        data = json.loads(out)
        risk = data["risk_assessment"]
        verdict, score = risk["recommendation"], int(risk["score"])
    except (ValueError, KeyError, TypeError):
        return result("ERROR", error=f"the scanner gave no readable report (exit {code}) {tail}".strip())
    if verdict not in VERDICTS:
        return result("ERROR", error=f"unknown verdict {verdict!r}")
    if data.get("execution_successful") is False:
        return result("ERROR", score, error="the scan did not finish")
    seen, issues = set(), []
    for item in data.get("issues") or []:
        loc = item.get("location") or {}
        issue = {"severity": str(item.get("severity", "?")), "category": str(item.get("category", "?")),
                 "file": str(loc.get("file", "?")), "line": loc.get("start_line")}
        key = tuple(issue.values())
        if key not in seen:
            seen.add(key)
            issues.append(issue)
    issues.sort(key=lambda i: SEVERITY.get(i["severity"].upper(), 9))
    complete = (data.get("analysis_completeness") or {}).get("is_complete", True)
    if verdict == "SAFE" and complete is False:
        return result("CAUTION", score, issues, "the scan did not cover every file")
    return result(verdict, score, issues)


def scan(path) -> dict:
    """Scan one local folder or file, static checks only (--no-llm: no file contents go to a model)."""
    cmd = scanner()
    if not cmd:
        return result("ERROR", error="missing")
    # the scanner refuses a junction, and ~/.claude/skills entries often are one
    target = os.path.realpath(path)
    digest = tree_hash(target)
    cache = load_json(_cache_path(), {})
    if digest and cache.get(digest, {}).get("verdict") in VERDICTS:
        return cache[digest]
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    try:
        proc = subprocess.run([*cmd, "scan", target, "--no-llm", "-f", "json"], capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=SCAN_SECONDS, env=env, cwd=tempfile.gettempdir())
    except FileNotFoundError:
        return result("ERROR", error="missing")
    except subprocess.TimeoutExpired:
        return result("ERROR", error=f"the scan took longer than {SCAN_SECONDS // 60} minutes")
    except OSError as exc:
        return result("ERROR", error=str(exc))
    res = parse(proc.returncode, proc.stdout, proc.stderr)
    if digest and res["verdict"] != "ERROR":  # a failed scan is never remembered
        cache[digest] = res
        save_json(_cache_path(), cache)
    return res


def _cache_path():
    return config.home() / "scan-cache.json"


def code(res) -> int:
    return VERDICTS.get(res["verdict"], ERROR)


def render(res, label, limit=None) -> str:
    if res["error"] == "missing":
        return f"{label}: not scanned, SkillSpector is not installed. Install it with:\n  {INSTALL}"
    if res["verdict"] == "ERROR":
        return f"{label}: not scanned, the scanner failed: {res['error']}"
    lines = [f"{res['verdict']}  score {res['score']}/100  {label}" + (f"  ({res['error']})" if res["error"] else "")]
    shown = res["issues"][:limit] if limit else res["issues"]
    lines += [f"  {i['severity']:<8} {i['category']}  {i['file']}" + (f":{i['line']}" if i["line"] else "") for i in shown]
    if len(shown) < len(res["issues"]):
        lines.append(f"  ... and {len(res['issues']) - len(shown)} more")
    return "\n".join(lines)


def tree_hash(path, deadline=None):
    """sha256 over sorted relative paths and file bytes, skipping .git, node_modules and links.

    None when time.monotonic() passes `deadline` before the last file, so one big folder cannot hold up a start.
    """
    root, digest = os.path.realpath(path), hashlib.sha256()
    if os.path.isfile(root):
        with open(root, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    for here, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not linked(os.path.join(here, d)))
        for name in sorted(files):
            full = os.path.join(here, name)
            if linked(full):
                continue
            if deadline is not None and time.monotonic() > deadline:
                return None
            digest.update(os.path.relpath(full, root).replace(os.sep, "/").encode("utf-8", "surrogatepass") + b"\0")
            try:
                with open(full, "rb") as handle:
                    digest.update(hashlib.sha256(handle.read()).digest())
            except OSError:
                digest.update(b"unreadable")
    return digest.hexdigest()


def _no_links(here, names):
    return [n for n in names if linked(os.path.join(here, n)) or n == ".git"]


def copy(src, dest):
    """Copy a folder without its links (a link could point anywhere on this machine) or .git."""
    shutil.copytree(src, dest, ignore=_no_links, symlinks=False)


def remove(path):
    """Delete a folder git made, whose object files are read-only on Windows."""
    def again(func, name, _exc):
        os.chmod(name, stat.S_IWRITE)
        func(name)

    if os.path.exists(path):
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=again)
        else:
            shutil.rmtree(path, onerror=again)


def quarantine() -> Path:
    path = config.home() / "quarantine" / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    path.mkdir(parents=True)
    return path


def _git(args, cwd=None, timeout=600):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1")
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=timeout)


def fetch(source: str, ref, into: Path):
    """Put a copy of `source` (an https git URL or a local folder) in `into`/tree. Returns (tree, commit or None).

    Hooks point at an empty folder, links are checked out as plain files, submodules and LFS are skipped,
    so nothing from the fetched tree runs.
    """
    tree = into / "tree"
    if ref and not SHA.match(ref):
        raise ValueError("--ref must be a full 40-character commit SHA")
    if os.path.isdir(source) and not ref:
        copy(source, tree)
        return tree, None
    if not source.startswith("https://"):
        raise ValueError("the source must be an https:// git URL or an existing local folder")
    hooks = into / "no-hooks"
    hooks.mkdir()
    safe = ["-c", f"core.hooksPath={hooks}", "-c", "core.symlinks=false", "-c", "submodule.recurse=false",
            "-c", "protocol.file.allow=never", "-c", "protocol.ext.allow=never"]
    if ref:
        steps = [["init", "-q", str(tree)], [*safe, "-C", str(tree), "fetch", "-q", "--depth", "1", "--", source, ref],
                 [*safe, "-C", str(tree), "checkout", "-q", "--detach", "FETCH_HEAD"]]
    else:
        steps = [[*safe, "clone", "-q", "--depth", "1", "--no-recurse-submodules", "--", source, str(tree)]]
    for step in steps:
        proc = _git(step)
        if proc.returncode:
            raise ValueError(f"git {step[step.index('-q') - 1]} failed: {proc.stderr.strip()[-300:]}")
    head = _git(["-C", str(tree), "rev-parse", "HEAD"]).stdout.strip()
    return tree, head or None


def load_json(path, empty):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, type(empty)) else empty
    except (OSError, ValueError):
        return empty


def save_json(path, data):
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def bundle_dir() -> Path:
    return config.home() / "bundle"


# The launch check. A scan takes 15 s for a one-file skill and minutes for a plugin, so launch only
# hashes and reads stored results; new or changed items are scanned by a background process, and
# what it finds is shown at the next start.
LAUNCH_SCANS = 5
LOCK_STALE = 3600


def _scans_path():
    return config.home() / "skill-scans.json"


def _lock_path():
    return config.home() / "skill-scan.lock"


def note_scan(path, kind, digest, res, label=""):
    """Remember a verdict for this folder at this hash, so it is not scanned again until it changes."""
    data = load_json(_scans_path(), {})
    data[os.path.realpath(path)] = {"label": label or Path(path).name, "kind": kind, "hash": digest,
                                    "verdict": res["verdict"], "score": res["score"], "issues": res["issues"][:3],
                                    "error": res["error"], "date": time.strftime("%Y-%m-%d %H:%M:%S")}
    save_json(_scans_path(), data)


def installed_items():
    """[(label, kind, real path)] for each folder under <claude config>/skills and each installed plugin."""
    root, items = claude_dir(), []
    if (root / "skills").is_dir():
        for entry in sorted((root / "skills").iterdir()):
            real = os.path.realpath(entry)
            # what Claude Code loads: <name>/SKILL.md, not hidden folders (a trash, a half-done install)
            if os.path.isfile(os.path.join(real, "SKILL.md")) and not entry.name.startswith("."):
                items.append((entry.name, "skill", real))
    mine = bundle_dir()
    for entry in sorted(mine.iterdir()) if mine.is_dir() else []:
        if (entry / ".claude-plugin" / "plugin.json").is_file():
            items.append((f"bundle/{entry.name}", "plugin", os.path.realpath(entry)))
    # the plugin list, not plugins/cache: the cache also holds old versions and half-finished downloads
    plugins = load_json(root / "plugins" / "installed_plugins.json", {}).get("plugins") or {}
    for name, installs in sorted(plugins.items()) if isinstance(plugins, dict) else []:
        for install in installs if isinstance(installs, list) else []:
            path = install.get("installPath") if isinstance(install, dict) else None
            if isinstance(path, str) and os.path.isdir(path):
                items.append((name, "plugin", os.path.realpath(path)))
    return list(dict.fromkeys(items))  # one plugin installed in two scopes points at the same folder


def triage(items, budget=None):
    """(flagged, todo, unhashed): stored non-SAFE results still current, items to scan, items left for time."""
    records, flagged, todo = load_json(_scans_path(), {}), [], []
    deadline = time.monotonic() + budget if budget else None
    for n, (label, kind, path) in enumerate(items):
        digest, record = tree_hash(path, deadline), records.get(path)
        if digest is None:  # out of time, part way through this item or before it
            return flagged, todo, items[n:]
        if isinstance(record, dict) and record.get("hash") == digest:
            if record.get("verdict") != "SAFE" and record.get("accepted") != digest:
                flagged.append((label, path, record))
        else:
            todo.append((label, kind, path, digest))
    return flagged, todo, []


def busy() -> bool:
    try:
        return time.time() - _lock_path().stat().st_mtime < LOCK_STALE
    except OSError:
        return False


def scan_items(todo, out=print) -> int:
    """Scan and record each item, one scan at a time across processes. Returns the worst exit code."""
    lock = _lock_path()
    if not busy():
        lock.unlink(missing_ok=True)
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        out("Almnc: another skill scan is running; try again when it finishes")
        return ERROR
    worst = 0
    try:
        for label, kind, path, digest in todo:
            res = scan(path)
            out(render(res, f"{label} ({kind})", limit=3))
            if res["error"] == "missing":
                return ERROR
            note_scan(path, kind, digest, res, label)
            worst = max(worst, code(res))
            os.utime(lock)  # still alive
    finally:
        lock.unlink(missing_ok=True)
    return worst


def spawn(limit: int):
    """Start `almnc skill audit --pending N` in the background, detached from this console."""
    logs = config.home() / "logs"
    logs.mkdir(exist_ok=True)
    flags = {"creationflags": 0x08000000 | 0x00000200} if os.name == "nt" else {"start_new_session": True}  # no window, own Ctrl+C group
    with open(logs / "skill-scan.log", "ab") as log:
        subprocess.Popen([sys.executable, "-m", "getalmnc", "skill", "audit", "--pending", str(limit)],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True, **flags)


def warning(flagged) -> str:
    lines = ["Almnc: WARNING: SkillSpector flagged installed skills or plugins:"]
    for label, path, record in flagged:
        if record.get("verdict") == "ERROR":
            lines.append(f"  {label} ({record.get('kind')}): not scanned, the scan failed: {record.get('error')}")
        else:
            lines.append(f"  {label} ({record.get('kind')}): {record.get('verdict')}, score {record.get('score')}/100")
        for i in record.get("issues") or []:
            lines.append(f"      {i.get('severity')} {i.get('category')}  {i.get('file')}" + (f":{i['line']}" if i.get("line") else ""))
        lines.append(f'      detail: almnc skill scan "{path}"')
    lines.append("  Almnc does not block or remove anything; that is your call.")
    return "\n".join(lines)


def launch_check(cfg, out=None, start=spawn):
    """Warn about flagged items and start a background scan of new or changed ones. Never blocks for long."""
    out = out or (lambda text: print(text, file=sys.stderr))
    if not cfg["skills"].get("scan_on_launch", True):
        return
    flagged, todo, unhashed = triage(installed_items(), budget=10)
    if flagged:
        out(warning(flagged))
    waiting = [t[0] for t in todo] + [u[0] for u in unhashed]
    if not waiting:
        return
    if not scanner():
        out(f"Almnc: skill scans are off ({len(waiting)} unscanned); turn them on with: {INSTALL}")
        return
    if busy():
        out(f"Almnc: a background skill scan is still running; {len(waiting)} item(s) wait for it.")
        return
    now = min(LAUNCH_SCANS, len(todo))
    if now:
        start(now)
    rest = list(dict.fromkeys(waiting[now:]))  # two versions of one plugin are named once
    out(f"Almnc: scanning {now} new or changed skill(s)/plugin(s) in the background; results show at the next start."
        + (f"\n  pending ({len(rest)}): {', '.join(rest[:10])}{' ...' if len(rest) > 10 else ''}; "
           "`almnc skill audit` scans them all now" if rest else ""))


def audit(pending=None, again=False, out=print) -> int:
    """Scan installed items not yet scanned at their current contents (all with `again`), then print a table."""
    items = installed_items()
    _, todo, _ = triage(items)
    if again:
        todo = [(label, kind, path, tree_hash(path)) for label, kind, path in items]
    if pending is not None:
        return scan_items(todo[:pending], out) if todo else 0
    if todo and not scanner():
        out(render(result("ERROR", error="missing"), "skills"))
        return ERROR
    if todo:
        out(f"scanning {len(todo)} item(s); a plugin can take a few minutes")
        scan_items(todo, out)
    records, worst = load_json(_scans_path(), {}), 0
    out(f"\n{'VERDICT':<24}{'SCORE':>5}  {'KIND':<6} NAME")
    for label, kind, path in items:
        record = records.get(path) or {}
        verdict = record.get("verdict", "UNSCANNED")
        worst = max(worst, VERDICTS.get(verdict, ERROR))
        if record.get("accepted") and record.get("accepted") == record.get("hash"):
            verdict = f"accepted {verdict}"
        top = (record.get("issues") or [{}])[0]
        detail = f"  {top.get('severity')} {top.get('category')} {top.get('file')}" if top else ""
        score = record.get("score")
        out(f"{verdict:<24}{'-' if score is None else score:>5}  {kind:<6} {label}{detail}")
    return worst


def _find(which):
    """(label, kind, path) of the installed item with this name or path, or None."""
    real = os.path.realpath(which) if os.path.exists(which) else None
    for item in installed_items():
        if which in (item[0], item[0].split("@")[0]) or item[2] == real:
            return item
    return None


def accept(which, out=print) -> int:
    """Record that the owner has read this item's findings at its current contents. Only the launch warning changes."""
    item = _find(which)
    if not item:
        out(f"Almnc: no installed skill or plugin called {which!r}")
        return 2
    label, kind, path = item
    data = load_json(_scans_path(), {})
    record = data.get(path)
    if not isinstance(record, dict):
        out(f"Almnc: {label} has no stored scan result; run `almnc skill audit` first")
        return 2
    if record.get("hash") != tree_hash(path):
        out(f"Almnc: {label} changed since its last scan; run `almnc skill audit` and look again")
        return 2
    out(warning([(label, path, record)]).split("\n", 1)[1].rsplit("\n", 1)[0])
    record["accepted"] = record["hash"]
    save_json(_scans_path(), data)
    out(f"accepted {label} at this exact content. Any change to its files brings the warning back.")
    return 0


def unaccept(which, out=print) -> int:
    item = _find(which)
    data = load_json(_scans_path(), {})
    record = data.get(item[2]) if item else None
    if not isinstance(record, dict) or "accepted" not in record:
        out(f"Almnc: {which!r} is not accepted")
        return 2
    del record["accepted"]
    save_json(_scans_path(), data)
    out(f"{item[0]} warns at launch again")
    return 0


