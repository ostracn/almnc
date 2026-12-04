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
REVIEWER = {"reviewer", "almnc:reviewer"}
NO_VERDICT = "No verdict delivered: call SubagentHandback with your JSON verdict."
NO_RED = ("Run `almnc red-check {base}` first: no red record for {sha}. Do not stop: call SubagentHandback again with verdict FAIL "
          "and one finding {{path, line, issue}} whose issue is this refusal, so the lead sees it.")
NO_RED_DISPATCH = "Run `almnc red-check {base}` on HEAD first (the verifier does this): no red record for {sha}."
NO_REVIEW = ("No review-pass for {sha}. Order: the verifier finishes with a red-check PASS, then open the PR, then ask the owner (AskUserQuestion) whether to run the reviewer or the inspector. Never run a review alongside the verifier. "
             "If it passed review earlier, re-check the edits with the almnc:pr-merge-review skill; its PASS records the review-pass.")


class NoVerdict(ValueError):
    pass


class NoRedRecord(ValueError):
    pass


def log_failure(code, event, line, error):
    errorlog.log_error(code, ValueError(f"{event.get('agent_type', '')} | {line} | {error}"))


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


def require_red(event, agent, line, worktree=None):
    base, head = line.split()[-2:]
    full = full_sha(head, review_repo(head, worktree, event.get("cwd")))
    if (config.home() / "reviews" / (full + ".red")).is_file():
        return
    error = NoRedRecord(NO_RED_DISPATCH.format(base=base, sha=full[:7]))
    log_failure("INSP-NO-RED-RECORD", {"agent_type": agent}, line, error)
    error.logged = True
    raise error


def request(line):
    parts = line.split()
    if len(parts) != 4 or parts[0] != "INSPECT":
        raise ValueError("Expected INSPECT OWNER/REPO#NUMBER BASE_SHA HEAD_SHA.")
    _, target, base, head = parts
    if not re.fullmatch(TARGET, target, re.ASCII) or not all(re.fullmatch(r"[0-9a-f]{7,40}", sha) for sha in (base, head)):
        raise ValueError("Invalid PR identifier or revisions.")


def review_request(line):
    parts = line.split()
    if len(parts) != 3 or parts[0] != "REVIEW" or not all(re.fullmatch(r"[0-9a-f]{7,40}", sha) for sha in parts[1:]):
        raise ValueError("Expected REVIEW BASE_SHA HEAD_SHA.")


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


def has_review_pass(sha):
    data = review_record(sha)
    return data is not None and data["verdict"] == "PASS"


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
    if event.get("agent_type") in REVIEWER:
        prefix, validate, missing = "REVIEW ", review_request, "Reviewer dispatch lacks its REVIEW request."
    else:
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


def same_path(path):
    return os.path.normcase(os.path.abspath(path))


def grep_paths(content):
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    if not isinstance(content, str):
        return set()
    paths = set()
    for text in content.splitlines():
        if not text.strip() or text.startswith(GREP_NOISE):
            continue
        hit = GREP_LINE.match(text)
        paths.add(same_path(hit.group(1) if hit else text.strip()))
    return paths


def confirmed_reads(event):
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
                        paths.add(same_path(path))
                    elif name == "Grep":
                        found = grep_paths(block["content"])
                        paths |= found
                        if found and path and not os.path.isdir(path):
                            paths.add(same_path(path))
    return paths


def file_lesson(note, changed):
    from .store import Store

    path = config.home() / "almnc.db"
    if not path.is_file() or not changed:
        return
    store = Store(path)
    try:
        marks = ",".join("?" * len(changed))
        rows = store.run("select c.id, c.agent_type, count(*) n from codeedit e join convo c on c.id = e.convo "
                         "where c.parent != 0 and c.agent_type != '' and e.rel in (" + marks + ") group by c.id", tuple(changed))
        totals, best = {}, {}
        for row in rows:
            kind = row["agent_type"]
            totals[kind] = totals.get(kind, 0) + row["n"]
            if kind not in best or (row["n"], row["id"]) > best[kind]:
                best[kind] = (row["n"], row["id"])
        if not totals:
            return
        top = max(totals.values())
        leaders = [kind for kind in totals if totals[kind] == top]
        if len(leaders) == 1:
            store.run("update convo set review = 'reviewed', review_note = ?, lessoned = 0 "
                      "where id = ? and coalesce(review, '') != 'reviewed'", (note[:500], best[leaders[0]][1]))
    finally:
        store.close()


def check_sources(event, report):
    sources = report.get("sources")
    if not isinstance(sources, list) or not sources or any(not isinstance(p, str) for p in sources):
        raise ValueError("Cite file paths successfully opened with Read or matched by Grep in this inspection.")
    reads = confirmed_reads(event)
    missing = [p for p in sources if same_path(p) not in reads]
    if missing:
        raise ValueError("Cite file paths successfully opened with Read or matched by Grep in this inspection. Not matched: " + ", ".join(missing))


def valid_finding(finding):
    return (isinstance(finding, dict) and isinstance(finding.get("path"), str) and type(finding.get("line")) is int
            and isinstance(finding.get("issue"), str) and finding["issue"].strip() != "")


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
    reviewer = event.get("agent_type") in REVIEWER
    if reviewer:
        review_request(line)
    else:
        request(line)
    base, head = line.split()[-2], line.split()[-1]
    report = json.loads(text)
    if not isinstance(report, dict) or report.get("request") != line or report.get("verdict") not in ("PASS", "FAIL"):
        raise ValueError("Return JSON matching the original request with PASS or FAIL.")
    findings = report.get("findings")
    if not isinstance(findings, list) or not all(valid_finding(f) for f in findings) or (report["verdict"] == "FAIL" and not findings):
        raise ValueError("Each entry in findings must be {path, line, issue} with a non-empty issue; a FAIL needs at least one finding.")
    check_sources(event, report)
    repo = review_repo(head, named_worktree(event), event.get("cwd"))
    full = full_sha(head, repo)
    root = checkout_root(repo)
    if not re.fullmatch(r"[0-9a-f]{40}", full):
        searched = candidate_repos(named_worktree(event), event.get("cwd"))
        if searched:
            raise ValueError(NO_REPO.format(sha=head[:7], searched=", ".join(searched)))
        raise ValueError("Cannot resolve the head commit to a full SHA; run from the PR's checkout.")
    if report["verdict"] == "PASS":
        if not (config.home() / "reviews" / (full + ".red")).is_file():
            raise NoRedRecord(NO_RED.format(base=base, sha=full[:7]))
        changed = changed_files(base, full, repo)
        roots = [root, *worktree_roots(repo, full)] if root else []
        if not any(same_file(source, path, roots) for source in report["sources"] for path in changed):
            raise ValueError("No source read in this review matches the changed files of the PR.")
    files = sorted({repo_relative(finding["path"], root) or slashed(finding["path"]) for finding in findings})
    if not reviewer:
        data = {"agent": event["agent_id"], "report": report}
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
            from .project import describe
            from .store import Store

            store = Store(config.home() / "almnc.db")
            try:
                logimport.setup(store)
                logimport.index_report(store, "almnc:reviewer" if reviewer else "almnc:inspector", report, full,
                                       project=describe(event["cwd"])[0] if event.get("cwd") else "", node=0)
            finally:
                store.close()
        except Exception as exc:
            print(f"findings not indexed: {exc}", file=sys.stderr)
            log_failure("INSP-NOT-INDEXED", event, line, exc)
    if report["verdict"] == "FAIL":
        try:
            file_lesson("; ".join(f"{f['path']}:{f['line']} {f['issue']}" for f in findings), files)
        except Exception as exc:
            print(f"lessons not filed: {exc}", file=sys.stderr)
            log_failure("INSP-LESSON-FAILED", event, line, exc)


def delivered(event, line):
    if event.get("agent_type") in REVIEWER:
        head = line.split()[-1]
        sha = full_sha(head, review_repo(head, named_worktree(event), event.get("cwd")))
        data = review_record(sha)
        return data is not None and data.get("agent") == event["agent_id"]
    try:
        return json.loads(receipt(line).read_text(encoding="utf-8")).get("agent") == event["agent_id"]
    except (OSError, ValueError):
        return False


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


FAILED_LINE = re.compile(r"FAIL:|ERROR:|Error")


def _failed_log_lines(run, link):
    match = re.search(r"/runs/(\d+)", link or "")
    if not match:
        return []
    log = run(["gh", "run", "view", match[1], "--log-failed"], capture_output=True, text=True).stdout
    return [line.strip() for line in log.splitlines() if FAILED_LINE.search(line)]


def ci_merge(args, run=subprocess.run):
    if len(args) != 2 or not args[0].isdigit() or not re.fullmatch(r"[0-9a-f]{40}", args[1]):
        print("usage: almnc ci-merge PR_NUMBER HEAD_SHA", file=sys.stderr)
        return 2
    number, sha = args
    if not has_review_pass(sha):
        print(NO_REVIEW.format(sha=sha[:7]), file=sys.stderr)
        return 1
    try:
        def checks_now():
            return json.loads(run(["gh", "pr", "checks", number, "--json", "name,bucket,link"],
                                  capture_output=True, text=True).stdout or "[]")
        for _ in range(20):
            if checks_now():
                break
            time.sleep(15)
        run(["gh", "pr", "checks", number, "--watch"], capture_output=True, text=True)
        checks = checks_now()
        head = json.loads(run(["gh", "pr", "view", number, "--json", "headRefOid"],
                              capture_output=True, text=True, check=True).stdout)["headRefOid"]
        failing = [c for c in checks if c["bucket"] != "pass"]
        if not checks or failing:
            for check in failing or [{"name": "no checks reported", "link": ""}]:
                print(f"FAILED {check['name']}")
                for line in _failed_log_lines(run, check.get("link")):
                    print(line)
            return 1
        if head != sha:
            print(f"PR head moved to {head[:7]}; not merging {sha[:7]}.", file=sys.stderr)
            return 1
        if run(["gh", "pr", "merge", number, "--merge", "--match-head-commit", sha]).returncode:
            return 1
        print(f"#{number} merged at {sha[:7]}")
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"Cannot verify PR for shipment: {exc}", file=sys.stderr)
        return 1


FOREIGN_CODE_SUFFIXES = {".rs", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".java", ".c", ".h",
                         ".cpp", ".hpp", ".cc", ".cs", ".rb", ".swift", ".kt", ".php", ".scala"}


def red_check(args, run=subprocess.run, cwd=None):
    if len(args) != 1:
        print("usage: almnc red-check BASE_SHA", file=sys.stderr)
        return 2
    base = args[0]

    def git(*cmd):
        return run(["git", *cmd], cwd=cwd, capture_output=True, text=True)

    if git("status", "--porcelain").stdout.strip():
        print("Commit or stash all changes before red-check.", file=sys.stderr)
        return 1
    sha = git("rev-parse", "HEAD").stdout.strip()
    top = git("rev-parse", "--show-toplevel")
    diff = git("diff", "--name-only", "-z", base, "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or top.returncode or diff.returncode:
        print(f"Cannot compare {base} with HEAD.", file=sys.stderr)
        return 1
    root = Path(top.stdout.strip())
    changed = [p for p in diff.stdout.split("\0") if p]
    sources = [p for p in changed if p.endswith(".py") and not p.startswith("tests/")]
    modules = [Path(p).stem for p in changed if p.startswith("tests/test_") and p.endswith(".py")]
    record = config.home() / "reviews" / (sha + ".red")
    foreign = sorted({Path(p).suffix.lower() for p in changed if Path(p).suffix.lower() in FOREIGN_CODE_SUFFIXES})
    if foreign:
        print(f"red-check FAIL: cannot red-check {', '.join(foreign)} changes; "
              f"run that project's tests at {base} and HEAD by hand")
        return 1
    if sources and not modules:
        print("no changed test covers the changed source", file=sys.stderr)
        return 1
    if not sources:
        print("red-check PASS: no red-check run (nothing to turn red)")
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text("nothing to turn red", encoding="utf-8")
        return 0
    existed = [p for p in sources if git("cat-file", "-e", f"{base}:{p}").returncode == 0]
    try:
        if existed:
            checkout = git("checkout", base, "--", *existed)
            if checkout.returncode:
                print("Could not check out the base sources: the base sources could not be checked out "
                      f"({checkout.stderr.strip()})", file=sys.stderr)
                return 1
        for p in sources:
            if p not in existed:
                (root / p).unlink(missing_ok=True)
        result = run([sys.executable, "-m", "unittest", *modules], cwd=str(root / "tests"),
                     env=dict(os.environ, PYTHONPATH=str(root / "src"), PYTHONDONTWRITEBYTECODE="1"),
                     capture_output=True, text=True)
    finally:
        present = [p for p in sources if git("cat-file", "-e", f"HEAD:{p}").returncode == 0]
        restored = True
        if present:
            restored = git("checkout", "HEAD", "--", *present).returncode == 0
        for p in sources:
            if p not in present:
                git("rm", "-q", "-f", "--cached", "--ignore-unmatch", "--", p)
                (root / p).unlink(missing_ok=True)
        if git("status", "--porcelain").stdout.strip():
            restored = False
        if not restored:
            print("Could not restore the tree: run git status and restore the changed sources by hand.", file=sys.stderr)
    if not restored:
        return 1
    if result.returncode == 0:
        print("no test failed without the fix")
        print("red-check FAIL")
        try:
            file_lesson("A test added for the change passed without the fix, so it did not test the change. Changed tests: "
                        + ", ".join(modules), changed)
        except Exception as exc:
            print(f"lessons not filed: {exc}", file=sys.stderr)
            log_failure("INSP-LESSON-FAILED", {"agent_type": "red-check"}, " ".join(args), exc)
        return 1
    for line in result.stderr.splitlines():
        if line.startswith(("FAIL:", "ERROR:")):
            print(line)
    print("red-check PASS: tests failed without the fix")
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("red", encoding="utf-8")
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


def enforce_delivery(event, command):
    path = mode_file(event)
    if not path.is_file():
        return
    selection = json.loads(path.read_text(encoding="utf-8"))
    if re.search(r"(?:^|[;&|]\s*)(?:rtk\s+)?gh(?:\.exe)?\s+pr\s+merge\b", command, re.I):
        raise ValueError("Use `almnc ci-merge PR SHA` for an inspected delivery.")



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
    if tool in ("Bash", "PowerShell"):
        enforce_delivery(event, inp.get("command", ""))
        return
    if tool in ("Agent", "Task"):
        if inp.get("subagent_type") in REVIEWER:
            line = inp.get("prompt", "").partition("\n")[0].strip()
            review_request(line)
            require_red(event, inp["subagent_type"], line, brief_worktree(inp.get("prompt", "")))
            return
        if inp.get("subagent_type") in NAME:
            line = inp.get("prompt", "").partition("\n")[0].strip()
            request(line)
            require_red(event, inp["subagent_type"], line, brief_worktree(inp.get("prompt", "")))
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
    if event.get("agent_type") not in REVIEWER and event.get("agent_type") not in NAME:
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
    if isinstance(error, NoRedRecord):
        return "INSP-NO-RED-RECORD"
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
