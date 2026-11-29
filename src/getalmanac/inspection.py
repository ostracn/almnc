"""Validate inspector dispatches and keep revision-specific evidence outside the checkout."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import config

CODE = {"behavior", "tests", "risks", "findings"}
DELIVERY = CODE | {"commits", "checks"}
FIELDS = {"review": CODE, "ship": DELIVERY, "two-pass": DELIVERY,
          "ci": {"failed_check", "log_evidence", "cause", "next_check"},
          "issue": {"reproduction", "scope", "acceptance", "gaps"}}
NAME = {"inspector", "almanac:inspector"}


def request(line):
    parts = line.split()
    if len(parts) != 6 or parts[0] != "INSPECT":
        raise ValueError("Expected INSPECT MODE OWNER/REPO#NUMBER BASE_SHA HEAD_SHA PASS_KIND.")
    _, mode, target, base, head, stage = parts
    if mode not in FIELDS or not re.fullmatch(r"[\w.-]+/[\w.-]+#[1-9]\d*", target, re.ASCII):
        raise ValueError("Invalid inspection mode or PR/issue identifier.")
    if mode == "issue":
        valid = base == head == "-"
    else:
        valid = all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (base, head))
    if not valid or stage not in (("primary", "challenge") if mode == "two-pass" else ("primary",)):
        raise ValueError("Invalid revisions or pass for this inspection mode.")
    return mode, stage


def receipt(line):
    return config.home() / "inspections" / "v2" / (hashlib.sha256(line.encode()).hexdigest() + ".json")


def saved(line):
    data = json.loads(receipt(line).read_text(encoding="utf-8"))
    if data["report"]["request"] != line or data["report"]["verdict"] != "PASS":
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
                if msg.get("role") == "assistant" and block.get("type") == "tool_use" and block.get("name") == "Read":
                    pending[block["id"]] = block.get("input", {}).get("file_path")
                if msg.get("role") == "user" and block.get("type") == "tool_result":
                    path = pending.pop(block.get("tool_use_id"), None)
                    if path and not block.get("is_error") and block.get("content"):
                        paths.add(path)
    return paths


def record(event, line, text):
    mode, stage = request(line)
    report = json.loads(text)
    if not isinstance(report, dict) or report.get("request") != line or report.get("verdict") not in ("PASS", "FAIL", "BLOCKED"):
        raise ValueError("Return JSON matching the original request with PASS, FAIL or BLOCKED.")
    evidence = report.get("evidence")
    keys = FIELDS[mode] | ({"challenge"} if stage == "challenge" else set())
    if not isinstance(evidence, dict) or any(not isinstance(evidence.get(k), str) or not evidence[k].strip() for k in keys):
        raise ValueError("Evidence must describe each field: " + ", ".join(sorted(keys)))
    if mode in ("review", "ship", "two-pass") and report["verdict"] == "PASS":
        sources = report.get("sources")
        if not isinstance(sources, list) or not sources or any(not isinstance(p, str) for p in sources) or not set(sources) <= confirmed_reads(event):
            raise ValueError("Cite exact file paths successfully opened with Read in this inspection.")
    data = {"agent": event["agent_id"], "report": report}
    if stage == "challenge":
        primary = saved(line.rsplit(" ", 1)[0] + " primary")
        if primary["agent"] == data["agent"]:
            raise ValueError("The challenge requires a different inspector.")
        data["primary"] = primary
    path = receipt(line)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(data, f)
    os.replace(f.name, path)


def result(args):
    if len(args) != 4:
        print("usage: almanac inspect-result MODE OWNER/REPO#NUMBER BASE_SHA HEAD_SHA", file=sys.stderr)
        return 2
    line = "INSPECT " + " ".join(args)
    try:
        mode, _ = request(line + " primary")
        primary = saved(line + " primary")
        reports = [primary["report"]]
        if mode == "two-pass":
            challenge = saved(line + " challenge")
            if challenge.get("primary") != primary or primary["agent"] == challenge["agent"]:
                raise ValueError("An independent challenge of the current primary report is required.")
            reports.append(challenge["report"])
        print(json.dumps(reports))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"No usable inspection: {exc}", file=sys.stderr)
        return 1


def merge(args, run=subprocess.run):
    """Ship through the checked PR identity. The lead calls this only for authorized delivery."""
    if len(args) != 2 or args[0] not in ("ship", "two-pass"):
        print("usage: almanac inspect-merge ship|two-pass OWNER/REPO#NUMBER", file=sys.stderr)
        return 2
    mode, target = args
    if not re.fullmatch(r"[\w.-]+/[\w.-]+#[1-9]\d*", target, re.ASCII):
        return 2
    repo, number = target.split("#")
    common = [number, "--repo", repo]
    try:
        pr = json.loads(run(["gh", "pr", "view", *common, "--json", "baseRefOid,headRefOid,state"],
                            capture_output=True, text=True, check=True).stdout)
        if pr["state"] != "OPEN" or result([mode, target, pr["baseRefOid"], pr["headRefOid"]]):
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


def mode_file(event):
    key = hashlib.sha256(event["session_id"].encode()).hexdigest()
    return config.home() / "inspections" / "sessions" / key


def selected_target(selection, event):
    selector = selection.get("target", "")
    if re.fullmatch(r"[\w.-]+/[\w.-]+#[1-9]\d*", selector):
        return selector.lower()
    kind = "issue" if selection["mode"] == "issue" else "pr"
    if selector.startswith("-"):
        raise ValueError("Invalid inspection target.")
    command = ["gh", kind, "view"]
    if selector:
        command.append(selector.lstrip("#"))
    fetched = subprocess.run([*command, "--json", "url"], cwd=event.get("cwd"),
                             capture_output=True, text=True, timeout=8)
    if fetched.returncode == 0:
        url = json.loads(fetched.stdout)["url"]
        match = re.fullmatch(r"https://[^/]+/([\w.-]+/[\w.-]+)/(?:pull|issues)/([1-9]\d*)/?", url)
        if match:
            return f"{match[1]}#{match[2]}".lower()
    raise ValueError("Cannot resolve the selected PR or issue. Use OWNER/REPO#NUMBER.")


def enforce_delivery(event, command):
    path = mode_file(event)
    if not path.is_file():
        return
    selection = json.loads(path.read_text(encoding="utf-8"))
    mode = selection["mode"]
    if re.search(r"(?:^|[;&|]\s*)(?:rtk\s+)?gh(?:\.exe)?\s+pr\s+merge\b", command, re.I):
        raise ValueError("Use the checked inspect-merge command for an inspected delivery.")
    launch = re.search(r"\balmanac(?:\.exe)?\s+inspect-merge\s+(\S+)\s+([^\s;&|]+)", command, re.I)
    if launch:
        target = launch[2].strip("'\"").lower()
        if mode not in ("ship", "two-pass") or launch[1] != mode or selected_target(selection, event) != target:
            raise ValueError("Shipment must match the selected inspection mode and PR.")



def hook(event):
    if event.get("hook_event_name") == "UserPromptSubmit":
        prompt = event.get("prompt", "")
        match = re.match(r"^/(?:almanac:)?inspect\s+(ship|review|two-pass|ci|issue)(?:\s|$)", prompt.strip())
        path = mode_file(event)
        if match:
            path.parent.mkdir(parents=True, exist_ok=True)
            suffix = prompt.strip()[match.end():].strip().split()
            target = suffix[0] if suffix else ""
            path.write_text(json.dumps({"mode":match[1], "target":target, "explicit":True}), encoding="utf-8")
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
            mode, stage = request(line)
            path = mode_file(event)
            selection = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            target = line.split()[2]
            if selection.get("explicit"):
                if selection["mode"] != mode:
                    raise ValueError("Use the inspection mode selected by the owner.")
                if selected_target(selection, event) != target.lower():
                    raise ValueError("Use the repository and number selected by the owner.")
            if inp.get("model"):
                raise ValueError("Use the inspector's configured model.")
            primary = saved(line.rsplit(" ", 1)[0] + " primary") if stage == "challenge" else None
            if mode in ("review", "ship", "two-pass"):
                try:
                    prior = saved(line)
                except (OSError, ValueError, KeyError, TypeError):
                    prior = None
                if prior and (stage == "primary" or prior.get("primary") == primary):
                    raise ValueError("A matching PASS already exists. Reuse its evidence.")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({**selection, "mode": mode, "target": target}), encoding="utf-8")
        return
    if event.get("agent_type") not in NAME:
        return
    if tool == "SubagentHandback":
        record(event, original(event), inp.get("message", ""))
    elif event.get("hook_event_name") == "SubagentStop":
        line = original(event)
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
