"""Validate inspector dispatches and keep revision-specific evidence outside the checkout."""
import hashlib
import json
import os
import re
import subprocess
import time
import sys
import tempfile
from pathlib import Path

from . import config

FIELDS = {"behavior", "tests", "risks", "findings", "commits", "checks"}
TARGET = r"[\w.-]+/[\w.-]+#[1-9]\d*"
NAME = {"inspector", "almnc:inspector"}


def request(line):
    parts = line.split()
    if len(parts) != 4 or parts[0] != "INSPECT":
        raise ValueError("Expected INSPECT OWNER/REPO#NUMBER BASE_SHA HEAD_SHA.")
    _, target, base, head = parts
    if not re.fullmatch(TARGET, target, re.ASCII) or not all(re.fullmatch(r"[0-9a-f]{7,40}", sha) for sha in (base, head)):
        raise ValueError("Invalid PR identifier or revisions.")


def full_sha(sha):
    if len(sha) == 40:
        return sha
    try:
        out = subprocess.run(["git", "rev-parse", "--verify", "--quiet", sha + "^{commit}"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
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


def transcript_path(event):
    path = Path(event.get("agent_transcript_path") or event["transcript_path"])
    if event.get("agent_id") and path.stem != "agent-" + event["agent_id"] and "agent_transcript_path" not in event:
        path = path.with_suffix("") / "subagents" / ("agent-" + event["agent_id"] + ".jsonl")
    return path


def original(event):
    with transcript_path(event).open(encoding="utf-8") as stream:
        for raw in stream:
            msg = json.loads(raw).get("message", {})
            if msg.get("role") == "user":
                body = msg.get("content", "")
                blocks = [body] if isinstance(body, str) else [b.get("text", "") for b in body if isinstance(b, dict)]
                for block in blocks:
                    for line in block.splitlines():
                        if line.startswith("INSPECT "):
                            request(line)
                            return line
                raise ValueError("Inspector dispatch lacks its INSPECT request.")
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
                    pending[block["id"]] = (block["name"], block.get("input", {}).get("file_path"))
                if msg.get("role") == "user" and block.get("type") == "tool_result":
                    name, path = pending.pop(block.get("tool_use_id"), (None, None))
                    if block.get("is_error") or not block.get("content"):
                        continue
                    if name == "Read" and path:
                        paths.add(same_path(path))
                    elif name == "Grep":
                        paths |= grep_paths(block["content"])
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


def record(event, line, text):
    request(line)
    report = json.loads(text)
    if not isinstance(report, dict) or report.get("request") != line or report.get("verdict") not in ("PASS", "FAIL", "BLOCKED"):
        raise ValueError("Return JSON matching the original request with PASS, FAIL or BLOCKED.")
    evidence = report.get("evidence")
    if not isinstance(evidence, dict) or any(not isinstance(evidence.get(k), str) or not evidence[k].strip() for k in FIELDS):
        raise ValueError("Evidence must describe each field: " + ", ".join(sorted(FIELDS)))
    if report["verdict"] == "PASS":
        sources = report.get("sources")
        if not isinstance(sources, list) or not sources or any(not isinstance(p, str) for p in sources):
            raise ValueError("Cite file paths successfully opened with Read or matched by Grep in this inspection.")
        reads = confirmed_reads(event)
        missing = [p for p in sources if same_path(p) not in reads]
        if missing:
            raise ValueError("Cite file paths successfully opened with Read or matched by Grep in this inspection. Not matched: " + ", ".join(missing))
    data = {"agent": event["agent_id"], "report": report}
    path = receipt(line)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(data, f)
    os.replace(f.name, path)
    if report["verdict"] == "FAIL":
        base, head = line.split()[2:4]
        try:
            changed = subprocess.run(["git", "diff", "--name-only", base, head], cwd=event.get("cwd"),
                                     capture_output=True, text=True).stdout.split()
            file_lesson(evidence["findings"], changed)
        except Exception as exc:
            print(f"lessons not filed: {exc}", file=sys.stderr)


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


def merge(args, run=subprocess.run):
    """Merge through the checked PR identity. The lead calls this only for authorized delivery."""
    if len(args) != 1 or not re.fullmatch(TARGET, args[0], re.ASCII):
        print("usage: almnc inspect-merge OWNER/REPO#NUMBER", file=sys.stderr)
        return 2
    target = args[0]
    repo, number = target.split("#")
    common = [number, "--repo", repo]
    try:
        pr = json.loads(run(["gh", "pr", "view", *common, "--json", "baseRefOid,headRefOid,state"],
                            capture_output=True, text=True, check=True).stdout)
        if pr["state"] != "OPEN" or result([target, pr["baseRefOid"], pr["headRefOid"]]):
            return 1
        checks = json.loads(run(["gh", "pr", "checks", *common, "--json", "name,bucket"],
                                capture_output=True, text=True, check=True).stdout)
        if not checks or any(c["bucket"] != "pass" for c in checks):
            print("All reported PR checks must pass before shipment.", file=sys.stderr)
            return 1
        return run(["gh", "pr", "merge", *common, "--merge", "--match-head-commit", pr["headRefOid"]]).returncode
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"Cannot verify PR for shipment: {exc}", file=sys.stderr)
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


def review_pass(args, run=subprocess.run):
    head = run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    sha = head.stdout.strip()
    if head.returncode or not re.fullmatch(r"[0-9a-f]{40}", sha):
        print("Cannot read the current commit.", file=sys.stderr)
        return 1
    folder = config.home() / "reviews"
    if not (folder / (sha + ".red")).is_file():
        print(f"Run `almnc red-check BASE` first: no red record for {sha[:7]}.", file=sys.stderr)
        return 1
    folder.mkdir(exist_ok=True)
    (folder / sha).write_text("pass", encoding="utf-8")
    print(f"review recorded for {sha[:7]}")
    return 0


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
    diff = git("diff", "--name-only", base, "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or top.returncode or diff.returncode:
        print(f"Cannot compare {base} with HEAD.", file=sys.stderr)
        return 1
    root = Path(top.stdout.strip())
    changed = diff.stdout.split()
    sources = [p for p in changed if p.endswith(".py") and not p.startswith("tests/")]
    modules = [Path(p).stem for p in changed if p.startswith("tests/test_") and p.endswith(".py")]
    record = config.home() / "reviews" / (sha + ".red")
    if sources and not modules:
        print("no changed test covers the changed source", file=sys.stderr)
        return 1
    if not sources:
        print("nothing to turn red: no changed source file with a changed test")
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
        try:
            file_lesson("A test added for the change passed without the fix, so it did not test the change. Changed tests: "
                        + ", ".join(modules), changed)
        except Exception as exc:
            print(f"lessons not filed: {exc}", file=sys.stderr)
        return 1
    for line in result.stderr.splitlines():
        if line.startswith(("FAIL:", "ERROR:")):
            print(line)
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
        raise ValueError("Use the checked inspect-merge command for an inspected delivery.")
    launch = re.search(r"\balmnc(?:\.exe)?\s+inspect-merge\s+([^\s;&|]+)", command, re.I)
    if launch and selected_target(selection, event) != launch[1].strip("'\"").lower():
        raise ValueError("Shipment must match the selected PR.")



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
        if inp.get("subagent_type") in NAME:
            line = inp.get("prompt", "").partition("\n")[0].strip()
            request(line)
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
    except ValueError:
        return
    if tool == "SubagentHandback":
        record(event, line, inp.get("message", ""))
    else:
        # A hand-back can already have delivered the report before the closing text.
        path = receipt(line)
        if not event.get("last_assistant_message", "").lstrip().startswith("{") and path.exists() and json.loads(path.read_text(encoding="utf-8")).get("agent") == event["agent_id"]:
            return
        record(event, line, event.get("last_assistant_message", ""))


if __name__ == "__main__":
    try:
        hook(json.load(sys.stdin))
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print(f"Inspection incomplete: {error}", file=sys.stderr)
        sys.exit(2)
