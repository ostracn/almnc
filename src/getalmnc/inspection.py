"""Validate inspector dispatches and keep revision-specific evidence outside the checkout."""
import hashlib
import json
import os
import posixpath
import re
import subprocess
import time
import sys
import tempfile
from pathlib import Path

from . import config, report as errorlog

TARGET = r"[\w.-]+/[\w.-]+#[1-9]\d*"
NAME = {"inspector", "almnc:inspector"}
NO_VERDICT = "No verdict delivered: call SubagentHandback with your JSON verdict."


class NoVerdict(ValueError):
    pass


WORKTREE = re.compile(r"^Worktree:? +(.+?)\s*$", re.M)
NO_REPO = ("Cannot resolve the head commit {sha}: it is not in the repository searched: {searched}. "
           "Name the repository checkout in the brief with a line `Worktree <path>`.")


def brief_worktree(text):
    found = WORKTREE.search(text)
    return found[1].strip("\"'") if found else None


def named_worktree(event):
    if "agent_transcript_path" not in event and "transcript_path" not in event:
        return None
    try:
        with transcript_path(event).open(encoding="utf-8") as stream:
            for raw in stream:
                msg = json.loads(raw).get("message", {})
                if msg.get("role") != "user":
                    continue
                body = msg.get("content", "")
                blocks = [body] if isinstance(body, str) else [b.get("text", "") for b in body if isinstance(b, dict)]
                for block in blocks:
                    if brief_worktree(block):
                        return brief_worktree(block)
    except (OSError, ValueError):
        return None
    return None


def candidate_repos(worktree, cwd):
    return [path for index, path in enumerate([worktree, cwd]) if path and path not in [worktree, cwd][:index]]


def has_commit(repo, sha):
    try:
        return git_out(repo, "rev-parse", "--verify", "--quiet", sha + "^{commit}").returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def review_repo(head, worktree, cwd):
    candidates = candidate_repos(worktree, cwd)
    for repo in candidates:
        if has_commit(repo, head):
            return repo
    return cwd or worktree


def request(line):
    parts = line.split()
    if len(parts) != 4 or parts[0] != "INSPECT":
        raise ValueError("Expected INSPECT OWNER/REPO#NUMBER BASE_SHA HEAD_SHA.")
    _, target, base, head = parts
    if not re.fullmatch(TARGET, target, re.ASCII) or not all(re.fullmatch(r"[0-9a-f]{7,40}", sha) for sha in (base, head)):
        raise ValueError("Invalid PR identifier or revisions.")


def full_sha(sha, cwd=None):
    if len(sha) == 40:
        return sha
    try:
        out = subprocess.run(["git", "rev-parse", "--verify", "--quiet", sha + "^{commit}"],
                             cwd=cwd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return sha
    return out if re.fullmatch(r"[0-9a-f]{40}", out) else sha


def canonical(line):
    parts = line.split()
    if len(parts) == 4:
        parts[2:] = [full_sha(sha) for sha in parts[2:]]
    return " ".join(parts)


def receipt(line):
    return config.home() / "inspections" / "v3" / (hashlib.sha256(canonical(line).encode()).hexdigest() + ".json")


def saved(line):
    data = json.loads(receipt(line).read_text(encoding="utf-8"))
    if canonical(data["report"]["request"]) != canonical(line) or data["report"]["verdict"] != "PASS":
        raise ValueError("Inspection has no passing verdict.")
    return data


def review_record(sha):
    try:
        data = json.loads((config.home() / "reviews" / sha).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("verdict") not in ("PASS", "FAIL") or not isinstance(data.get("findings_files"), list):
        return None
    return data


REVIEW_HISTORY_LIMIT = 500


def git_out(cwd, *args):
    return subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=30)


def review_state(head, cwd=None):
    try:
        listed = git_out(cwd, "rev-list", "--topo-order", f"--max-count={REVIEW_HISTORY_LIMIT}", head)
        if listed.returncode:
            return 0
        for index, sha in enumerate(listed.stdout.split()):
            data = review_record(sha)
            if data is None:
                continue
            if index == 0:
                return 1
            span = git_out(cwd, "diff", "--name-only", sha, head)
            if span.returncode:
                return 0
            touched = {path for path in span.stdout.splitlines() if path}
            return int(touched <= set(data["findings_files"]))
        return 0
    except (OSError, subprocess.SubprocessError):
        return 0


def review_count(args, cwd=None):
    if len(args) != 1 or not re.fullmatch(r"[0-9a-f]{7,40}", args[0]):
        print("usage: almnc review-count SHA", file=sys.stderr)
        return 2
    print(review_state(full_sha(args[0], cwd), cwd=cwd))
    return 0


def changed_files(base, head, cwd=None):
    try:
        out = subprocess.run(["git", "-c", "core.quotepath=off", "diff", "--name-only", f"{base}..{head}"], cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Cannot list the changed files: {exc}") from exc
    if out.returncode:
        raise ValueError(f"Cannot list the changed files between {base} and {head} in {cwd or os.getcwd()}: {out.stderr.strip()}")
    return out.stdout.splitlines()


def transcript_path(event):
    path = Path(event.get("agent_transcript_path") or event["transcript_path"])
    if event.get("agent_id") and path.stem != "agent-" + event["agent_id"] and "agent_transcript_path" not in event:
        path = path.with_suffix("") / "subagents" / ("agent-" + event["agent_id"] + ".jsonl")
    return path


def original(event):
    prefix, validate, missing = "INSPECT ", request, "Inspector dispatch lacks its INSPECT request."
    with transcript_path(event).open(encoding="utf-8") as stream:
        for raw in stream:
            msg = json.loads(raw).get("message", {})
            if msg.get("role") == "user":
                body = msg.get("content", "")
                blocks = [body] if isinstance(body, str) else [b.get("text", "") for b in body if isinstance(b, dict)]
                for block in blocks:
                    for line in block.splitlines():
                        if line.startswith(prefix):
                            validate(line)
                            return line
                raise ValueError(missing)
    raise ValueError("Missing original inspector dispatch.")


GREP_LINE = re.compile(r"(.+?)(?::\d+:|-\d+-)")
GREP_NOISE = ("Found ", "No matches found", "No files found")


def same_path(path, repo):
    return os.path.normcase(os.path.abspath(os.path.join(repo or os.curdir, path)))


def grep_paths(content, repo):
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    if not isinstance(content, str):
        return set()
    paths = set()
    for text in content.splitlines():
        if not text.strip() or text.startswith(GREP_NOISE):
            continue
        hit = GREP_LINE.match(text)
        paths.add(same_path(hit.group(1) if hit else text.strip(), repo))
    return paths


def confirmed_reads(event, repo):
    pending = {}
    paths = set()
    with transcript_path(event).open(encoding="utf-8") as stream:
        for raw in stream:
            msg = json.loads(raw).get("message", {})
            blocks = msg.get("content")
            if not isinstance(blocks, list):
                continue
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                if msg.get("role") == "assistant" and block.get("type") == "tool_use" and block.get("name") in ("Read", "Grep"):
                    inp = block.get("input", {})
                    pending[block["id"]] = (block["name"], inp.get("file_path") if block["name"] == "Read" else inp.get("path"))
                if msg.get("role") == "user" and block.get("type") == "tool_result":
                    name, path = pending.pop(block.get("tool_use_id"), (None, None))
                    if block.get("is_error") or not block.get("content"):
                        continue
                    if name == "Read" and path:
                        paths.add(same_path(path, repo))
                    elif name == "Grep":
                        found = grep_paths(block["content"], repo)
                        paths |= found
                        if found and path and not os.path.isdir(same_path(path, repo)):
                            paths.add(same_path(path, repo))
    return paths


def log_failure(code, event, line, error):
    errorlog.log_error(code, ValueError(f"{event.get('agent_type', '')} | {line} | {error}"))


def valid_runs(runs):
    return (isinstance(runs, list) and runs and all(
        isinstance(r, dict) and isinstance(r.get("command"), str) and r["command"].strip()
        and type(r.get("exit")) is int and isinstance(r.get("output", ""), str) for r in runs))


def file_layers(event, report, full, base, repo):
    """PASS promotes the matching sub-agent attempts from the build layer into memory; FAIL adds a strike to each."""
    from . import layers
    from .memory import Memory
    from .project import describe
    from .store import Store

    path = config.home() / "almnc.db"
    if not path.is_file():
        return None
    store = Store(path)
    try:
        memory = Memory(store)
        changed = changed_files(base, full, repo) if repo else []
        return layers.verdict(memory, event.get("session_id") or "", memory.projects.resolve(describe(repo)[0]) if repo else "", full,
                              report["verdict"], report.get("findings") or [], report["runs"], changed)
    finally:
        store.close()


def check_sources(event, report, repo):
    sources = report.get("sources")
    if not isinstance(sources, list) or not sources or any(not isinstance(p, str) for p in sources):
        raise ValueError("Cite file paths successfully opened with Read or matched by Grep in this inspection.")
    reads = confirmed_reads(event, repo)
    missing = [p for p in sources if same_path(p, repo) not in reads]
    if missing:
        raise ValueError("Cite file paths successfully opened with Read or matched by Grep in this inspection. Not matched: " + ", ".join(missing))


def valid_finding(finding):
    return (isinstance(finding, dict) and isinstance(finding.get("path"), str) and type(finding.get("line")) is int
            and isinstance(finding.get("issue"), str) and finding["issue"].strip() != "")


def nonempty(value):
    return isinstance(value, str) and value.strip() != ""


def valid_test(test):
    """A FAIL finding carries the regression test that settles it: the code to add, and the command that runs it."""
    return (isinstance(test, dict) and nonempty(test.get("path")) and nonempty(test.get("content"))
            and nonempty(test.get("command")) and not re.match(r"(?:[A-Za-z]:)?[\\/]", test["path"])
            and ".." not in slashed(test["path"]).split("/"))


def check_fail(report):
    if not all(f.get("origin") in ("new", "existing") and valid_test(f.get("test")) for f in report["findings"]):
        raise ValueError("Each FAIL finding needs origin (new or existing) and test {path, content, command}: "
                         "a deterministic test, at a path inside the repository, that fails on HEAD and passes once fixed.")
    if not re.fullmatch(r"[0-9a-f]{7,40}", str(report.get("tests_commit") or "")):
        raise ValueError("A FAIL needs tests_commit: the commit, on top of the inspected head in the PR's worktree, "
                         "that adds your regression tests.")
    suite = report.get("suite")
    if not isinstance(suite, list) or not suite or not all(nonempty(c) for c in suite):
        raise ValueError("A FAIL needs suite: the commands that run the project's whole test suite.")


def posix(path):
    return os.path.normcase(str(Path(path))).replace("\\", "/")


def slashed(path):
    return posixpath.normpath(str(path).replace("\\", "/"))


def checkout_root(cwd):
    if not cwd:
        return None
    try:
        out = git_out(cwd, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.SubprocessError):
        return slashed(cwd)
    return slashed(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else slashed(cwd)


def worktree_roots(cwd, head):
    try:
        out = git_out(cwd, "worktree", "list", "--porcelain")
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode:
        return []
    roots = []
    for block in out.stdout.split("\n\n"):
        fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
        if fields.get("HEAD") == head and fields.get("worktree"):
            roots.append(slashed(fields["worktree"]))
    return roots


def repo_relative(path, root):
    p = slashed(path)
    if p.startswith("./"):
        p = p[2:]
    if not (p.startswith("/") or re.match(r"[A-Za-z]:/", p)):
        return p
    p = slashed(os.path.realpath(p))
    for base in ([root] if isinstance(root, str) else root or []):
        prefix = slashed(os.path.realpath(base)).rstrip("/") + "/"
        if os.path.normcase(p).startswith(os.path.normcase(prefix)):
            return p[len(prefix):]
    return None


def same_file(source, changed, root=None):
    relative = repo_relative(source, root)
    return relative is not None and os.path.normcase(relative) == os.path.normcase(slashed(changed))


def record(event, line, text):
    request(line)
    base, head = line.split()[-2], line.split()[-1]
    report = json.loads(text)
    if not isinstance(report, dict) or report.get("request") != line or report.get("verdict") not in ("PASS", "FAIL"):
        raise ValueError("Return JSON matching the original request with PASS or FAIL.")
    findings = report.get("findings")
    if not isinstance(findings, list) or not all(valid_finding(f) for f in findings) or (report["verdict"] == "FAIL" and not findings):
        raise ValueError("Each entry in findings must be {path, line, issue} with a non-empty issue; a FAIL needs at least one finding.")
    if report["verdict"] == "FAIL":
        check_fail(report)
    if not valid_runs(report.get("runs")):
        raise ValueError("Give runs: [{command, exit, output}] for every test and end-to-end check you ran yourself; "
                         "a verdict without a run is not accepted.")
    repo = review_repo(head, named_worktree(event), event.get("cwd"))
    check_sources(event, report, repo)
    full = full_sha(head, repo)
    root = checkout_root(repo)
    if not re.fullmatch(r"[0-9a-f]{40}", full):
        searched = candidate_repos(named_worktree(event), event.get("cwd"))
        if searched:
            raise ValueError(NO_REPO.format(sha=head[:7], searched=", ".join(searched)))
        raise ValueError("Cannot resolve the head commit to a full SHA; run from the PR's checkout.")
    if report["verdict"] == "PASS":
        changed = changed_files(base, full, repo)
        roots = [root, *worktree_roots(repo, full)] if root else []
        if not any(same_file(source, path, roots) for source in report["sources"] for path in changed):
            raise ValueError("No source read in this review matches the changed files of the PR.")
    files = sorted({repo_relative(finding["path"], root) or slashed(finding["path"]) for finding in findings})
    data = {"agent": event["agent_id"], "session": event.get("session_id") or "", "report": report}
    path = receipt(line)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(data, f)
    os.replace(f.name, path)
    folder = config.home() / "reviews"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / full).write_text(json.dumps({"count": 1, "verdict": report["verdict"], "findings_files": files,
                                               "agent": event["agent_id"]}), encoding="utf-8")
    if (config.home() / "almnc.db").is_file():
        try:
            from . import logimport
            from .project import Projects, describe
            from .store import Store

            store = Store(config.home() / "almnc.db")
            try:
                logimport.setup(store)
                logimport.index_report(store, "almnc:inspector", report, full,
                                       project=Projects(store).resolve(describe(repo)[0]) if repo else "", node=0)
            finally:
                store.close()
        except Exception as exc:
            print(f"findings not indexed: {exc}", file=sys.stderr)
            log_failure("INSP-NOT-INDEXED", event, line, exc)
    try:
        filed = file_layers(event, report, full, base, repo)
        if filed:
            print(f"Memory layers: {len(filed['attempts'])} attempt(s), {filed['promoted']} exchange(s) promoted"
                  + (f"; dropped after 3 strikes: {', '.join(filed['dropped'])}" if filed["dropped"] else "")
                  + (f"; needs the owner after 6 strikes: {', '.join(filed['handoff'])}" if filed["handoff"] else ""),
                  file=sys.stderr)
    except Exception as exc:
        print(f"verdict not filed in memory: {exc}", file=sys.stderr)
        log_failure("INSP-LAYERS-FAILED", event, line, exc)


def normalized(text):
    return text.replace("\r\n", "\n").strip()


def run_shell(command, cwd):
    try:
        done = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=1800)
    except subprocess.TimeoutExpired:
        return {"command": command, "exit": 124, "output": "timed out after 1800 s"}
    return {"command": command, "exit": done.returncode, "output": (done.stdout + done.stderr)[-2000:]}


TEST_FILE = re.compile(r"(^|/)(tests?|spec|__tests__)/|(^|/)(test_[^/]*|[^/]*_test\.[^/]+|[^/]*\.(test|spec)\.[^/]+)$", re.I)


def main_ref(cwd, new=None):
    """The main branch, unless the fix itself sits on it (then nothing of it is main's alone)."""
    for ref in ("origin/HEAD", "origin/main", "main", "master"):
        if not git_out(cwd, "rev-parse", "--verify", "--quiet", ref + "^{commit}").returncode:
            if new and not git_out(cwd, "merge-base", "--is-ancestor", new, ref).returncode:
                return None
            return ref
    return None


def blob_lines(cwd, rev, path):
    out = git_out(cwd, "show", f"{rev}:{path}")
    return None if out.returncode else {l.strip() for l in out.stdout.splitlines() if l.strip()}


def removed_test_lines(cwd, start, new):
    """Test lines present at START and gone at NEW, in test files the fix's own commits touched. A line or file that
    main itself also dropped is main's change, not the fix's; commits on any other branch merged in are the fix's."""
    main = main_ref(cwd, new)
    own = git_out(cwd, "log", "--no-merges", "--format=", "--name-only", f"{start}..{new}",
                  *([f"^{main}"] if main else [])).stdout.split()
    removed = []
    for path in sorted({p for p in own if TEST_FILE.search(p)}):
        before = blob_lines(cwd, start, path)
        if not before:
            continue
        after = blob_lines(cwd, new, path) or set()
        on_main = blob_lines(cwd, main, path) if main else None
        if on_main is None and main:
            continue
        removed += [f"{path}: {l}" for l in sorted(before - after) if on_main is None or l in on_main]
    return removed


def deleted_test_files(cwd, start, new):
    main = main_ref(cwd, new)
    gone = git_out(cwd, "diff", "--name-only", "--no-renames", "--diff-filter=D", start, new).stdout.splitlines()
    return [p for p in gone if TEST_FILE.search(p) and (not main or blob_lines(cwd, main, p) is not None)]


def verify_fix(target, base, old, new, cwd):
    """Accept a fix without a second inspection: the inspector's committed regression tests are in NEW unchanged,
    they and the whole suite pass on a clean checkout of NEW, and the fix removed no test lines."""
    line = f"INSPECT {target} {base} {old}"
    request(line)
    data = json.loads(receipt(line).read_text(encoding="utf-8"))
    report = data["report"]
    if canonical(report["request"]) != canonical(line) or report["verdict"] != "FAIL":
        raise ValueError("No failing inspection with regression tests for " + line)
    old, new = full_sha(old, cwd), full_sha(new, cwd)
    if git_out(cwd, "rev-parse", "HEAD").stdout.strip() != new:
        raise ValueError("Check out " + new[:12] + " in this directory first.")
    if git_out(cwd, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise ValueError("Commit or stash local changes: the tests must run on exactly " + new[:12] + ".")
    # The inspector commits its tests on top of the inspected head; without that commit, its tests come from the report.
    start = full_sha(report["tests_commit"], cwd) if report.get("tests_commit") else old
    if git_out(cwd, "merge-base", "--is-ancestor", start, new).returncode:
        raise ValueError(new[:12] + " does not contain " + start[:12] + " (the inspected head with the inspector's tests).")
    if receipt(f"INSPECT {target} {base} {new}").exists():
        raise ValueError(new[:12] + " already has an inspection verdict; inspect-fix never replaces one.")
    for finding in report["findings"]:
        test = finding["test"]
        path = slashed(test["path"])
        shown = git_out(cwd, "show", f"{new}:{path}")
        if shown.returncode or normalized(test["content"]) not in normalized(shown.stdout):
            raise ValueError(f"{test['path']} at {new[:12]} does not contain the inspector's test unchanged.")
    deleted = deleted_test_files(cwd, start, new)
    if deleted:
        raise ValueError("Test files were deleted after the inspection: " + ", ".join(deleted))
    removed = removed_test_lines(cwd, start, new)
    if removed:
        raise ValueError("Test lines were removed or changed after the inspection: " + "; ".join(removed[:5]))
    # Run in a fresh checkout of exactly NEW, so untracked or ignored files in the working tree cannot help.
    with tempfile.TemporaryDirectory() as scratch:
        tree = str(Path(scratch) / "tree")
        if git_out(cwd, "worktree", "add", "--detach", tree, new).returncode:
            raise ValueError("Could not check out " + new[:12] + " to run the tests.")
        try:
            runs = [run_shell(f["test"]["command"], tree) for f in report["findings"]]
            runs += [run_shell(command, tree) for command in report["suite"]]
        finally:
            git_out(cwd, "worktree", "remove", "--force", tree)
    failed = [r for r in runs if r["exit"] != 0]
    if failed:
        raise ValueError("Still failing: " + "; ".join(f"{r['command']} (exit {r['exit']}): {r['output'][-400:]}" for r in failed))
    new_line = f"INSPECT {target} {base} {new}"
    passed = {"request": new_line, "verdict": "PASS", "basis": "regression-tests", "fixes": line,
              "findings": [], "sources": [], "runs": runs}
    path = receipt(new_line)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"agent": data.get("agent"), "report": passed}), encoding="utf-8")
    folder = config.home() / "reviews"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / new).write_text(json.dumps({"count": 1, "verdict": "PASS", "findings_files": [], "agent": data.get("agent")}),
                              encoding="utf-8")
    # Like an inspector PASS, this moves the builders' work for the new head out of the build layer into memory.
    try:
        file_layers({"session_id": data.get("session") or ""}, passed, new, base, cwd)
    except Exception as exc:
        print(f"verdict not filed in memory: {exc}", file=sys.stderr)
    return passed


def fix(args, cwd=None):
    if len(args) != 4 or not re.fullmatch(TARGET, args[0], re.ASCII):
        print("usage: almnc inspect-fix OWNER/REPO#NUMBER BASE_SHA INSPECTED_HEAD NEW_HEAD", file=sys.stderr)
        return 2
    try:
        passed = verify_fix(*args, cwd=cwd or os.getcwd())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Fix not accepted: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(passed))
    return 0


def result(args):
    if len(args) != 3 or not re.fullmatch(TARGET, args[0], re.ASCII):
        print("usage: almnc inspect-result OWNER/REPO#NUMBER BASE_SHA HEAD_SHA", file=sys.stderr)
        return 2
    line = "INSPECT " + " ".join(args)
    try:
        request(line)
        print(json.dumps([saved(line)["report"]]))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"No usable inspection: {exc}", file=sys.stderr)
        return 1


def record_transcript(args):
    if len(args) != 1:
        print("usage: almnc inspect-record TRANSCRIPT", file=sys.stderr)
        return 2
    path = Path(args[0])
    event = {"agent_transcript_path": str(path), "agent_id": path.stem, "cwd": os.getcwd()}
    try:
        line = original(event)
        closing = ""
        with path.open(encoding="utf-8") as stream:
            for row in stream:
                message = json.loads(row).get("message", {})
                if message.get("role") == "assistant":
                    closing = "".join(block["text"] for block in message.get("content", []) if isinstance(block, dict) and block.get("type") == "text")
        record(event, line, closing)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Cannot record inspection: {exc}", file=sys.stderr)
        return 1
    return 0


def mode_file(event):
    key = hashlib.sha256(event["session_id"].encode()).hexdigest()
    return config.home() / "inspections" / "sessions" / key


def selected_target(selection, event):
    selector = selection.get("target", "")
    if re.fullmatch(TARGET, selector):
        return selector.lower()
    if selector.startswith("-"):
        raise ValueError("Invalid inspection target.")
    command = ["gh", "pr", "view"]
    if selector:
        command.append(selector.lstrip("#"))
    fetched = subprocess.run([*command, "--json", "url"], cwd=event.get("cwd"),
                             capture_output=True, text=True, timeout=8)
    if fetched.returncode == 0:
        url = json.loads(fetched.stdout)["url"]
        match = re.fullmatch(r"https://[^/]+/([\w.-]+/[\w.-]+)/pull/([1-9]\d*)/?", url)
        if match:
            return f"{match[1]}#{match[2]}".lower()
    raise ValueError("Cannot resolve the selected PR or issue. Use OWNER/REPO#NUMBER.")


def delivered(event, line):
    try:
        return json.loads(receipt(line).read_text(encoding="utf-8")).get("agent") == event["agent_id"]
    except (OSError, ValueError):
        return False


def hook(event):
    if event.get("hook_event_name") == "UserPromptSubmit":
        prompt = event.get("prompt", "")
        match = re.match(r"^/(?:almnc:)?inspector(?:\s|$)", prompt.strip())
        path = mode_file(event)
        if match:
            path.parent.mkdir(parents=True, exist_ok=True)
            suffix = prompt.strip()[match.end():].strip().split()
            target = suffix[0] if suffix else ""
            path.write_text(json.dumps({"target":target, "explicit":True}), encoding="utf-8")
        else:
            path.unlink(missing_ok=True)
        return
    tool = event.get("tool_name")
    inp = event.get("tool_input", {})
    if tool in ("Agent", "Task"):
        if inp.get("subagent_type") in NAME:
            line = inp.get("prompt", "").partition("\n")[0].strip()
            request(line)
            head = line.split()[-1]
            searched = candidate_repos(brief_worktree(inp.get("prompt", "")), event.get("cwd"))
            # Refuse here, not at handback: a head the hook cannot find makes every verdict unrecordable.
            if searched and not any(has_commit(repo, head) for repo in searched):
                raise ValueError(NO_REPO.format(sha=head[:7], searched=", ".join(searched)))
            path = mode_file(event)
            selection = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            target = line.split()[1]
            if selection.get("explicit"):
                if selected_target(selection, event) != target.lower():
                    raise ValueError("Use the repository and number selected by the owner.")
            if inp.get("model"):
                raise ValueError("Use the inspector's configured model.")
            try:
                saved(line)
            except (OSError, ValueError, KeyError, TypeError):
                pass
            else:
                raise ValueError("A matching PASS already exists. Reuse its evidence.")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({**selection, "target": target}), encoding="utf-8")
        return
    if event.get("agent_type") not in NAME:
        return
    if tool != "SubagentHandback" and event.get("hook_event_name") != "SubagentStop":
        return
    try:
        line = original(event)
    except ValueError as error:
        print(f"Not recorded: {error}", file=sys.stderr)
        log_failure("INSP-NOT-RECORDED", event, "", error)
        return
    try:
        finish(event, line, tool, inp)
    except ValueError as error:
        log_failure(failure_code(error, tool), event, line, error)
        error.logged = True
        raise


def failure_code(error, tool):
    if isinstance(error, NoVerdict):
        return "INSP-NO-VERDICT"
    return "INSP-HANDBACK-REFUSED" if tool == "SubagentHandback" else "INSP-INCOMPLETE"


def finish(event, line, tool, inp):
    if tool == "SubagentHandback":
        record(event, line, inp.get("message", ""))
        return
    closing = event.get("last_assistant_message", "")
    if closing.lstrip().startswith("{"):
        try:
            record(event, line, closing)
        except ValueError as error:
            if not event.get("stop_hook_active"):
                raise
            log_failure(failure_code(error, tool), event, line, error)
        return
    if delivered(event, line):
        return
    if event.get("stop_hook_active"):
        log_failure("INSP-NO-VERDICT", event, line, NO_VERDICT)
        return
    raise NoVerdict(NO_VERDICT)


def main():
    event = {}
    try:
        event = json.load(sys.stdin)
        hook(event)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        if not getattr(error, "logged", False):
            log_failure("INSP-INCOMPLETE", event, "", error)
        print(str(error) if isinstance(error, NoVerdict) else f"Inspection incomplete: {error}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
