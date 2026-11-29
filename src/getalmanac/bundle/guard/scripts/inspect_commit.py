"""Prompt the lead for final inspection when its shell reports a new commit."""
import json
import re
import sys


def main():
    try:
        event = json.load(sys.stdin)
        command = event["tool_input"]["command"]
        output = event["tool_response"]["stdout"]
        if event.get("agent_type") or not re.search(r"\bgit\s+(?:-C\s+\S+\s+)?commit\b", command):
            return
        if not re.search(r"^\[[^\]\n]+ [0-9a-f]{7,64}\] ", output, re.MULTILINE):
            return
    except (KeyError, TypeError, ValueError):
        return
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "additionalContext": "At the final commit for this task, invoke almanac:inspect on the committed diff. "
                             "Honor an explicit inspection mode. Use review for local work and ship only when authorized. "
                             "Reuse the verdict for the same commit and mode."
    }}))


if __name__ == "__main__":
    main()
