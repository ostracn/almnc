"""PostToolUse hook on Read: add the file's stored code memory (purpose, links, recent edits) to the model's context."""
import json
import os
import re
import sys

from . import codemem, config
from .project import repo_root
from .store import Store


def note_for(store, event):
    if not isinstance(event, dict) or event.get("tool_name") != "Read":
        return None
    path = (event.get("tool_input") or {}).get("file_path")
    if not isinstance(path, str) or not path:
        return None
    path = os.path.abspath(path)
    edits = codemem.history(store, path, 3)
    related = codemem.related(store, path)
    if not edits and "Uses: none" in related and "Used by: none" in related:
        return None
    note = related + "\nRecent edits:\n" + codemem.render(edits, path)
    root = repo_root(path)
    for top in codemem._rels(root) if root else ():
        prefix = re.escape(top.replace("\\", "/").rstrip("/") + "/")
        note = re.sub(r"(?<![\w/.:-])" + prefix, "", note, flags=re.IGNORECASE if os.name == "nt" else 0)
    return note


def main(store=None):
    try:
        event = json.loads(sys.stdin.read())
        store = store or Store(config.home() / "almnc.db")
        note = note_for(store, event)
        if note:
            sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": note}}))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
