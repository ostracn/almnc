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
                logimport.index_report(store, "almnc:inspector", report, full,
                                       project=describe(repo)[0] if repo else "", node=0)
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
        print(f"No passing inspection for {sha[:7]}.", file=sys.stderr)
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
