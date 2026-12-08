import re

from . import profile

FAMILIES = ("opus", "sonnet", "haiku", "fable")
ALIASES = {"mythos": "fable"}
_STATIC = FAMILIES
_NOISE = {"claude", "anthropic", "inherit", "latest", "global", "apac", "arn", "aws", "bedrock", "model", "default", "east", "west", "north", "south", "central", "inference", "profile", "foundation", "projects", "locations", "publishers", "models"}
_loaded = False


def refresh():
    global FAMILIES, _loaded
    found = list(_STATIC)
    folder = profile.user_dir() / "agents"
    try:
        items = sorted(folder.iterdir())
    except OSError:
        items = []
    for item in items:
        if item.name.startswith(".") or not item.name.endswith(".md"):
            continue
        try:
            parts = item.read_text(encoding="utf-8-sig").split("---", 2)
        except (OSError, ValueError):
            continue
        match = re.search(r"(?mi)^model:\s*[\"']?([^\s\"'#]+)", parts[1]) if len(parts) == 3 and not parts[0].strip() else None
        words = re.split(r"[^a-z]+", match.group(1).lower()) if match else []
        name = next((w for w in words if len(w) > 2 and w not in _NOISE), "")
        if name and name not in found:
            found.append(name)
    FAMILIES = tuple(found)
    _loaded = True


def family(model: str) -> str:
    if not _loaded:
        refresh()
    low = model.lower()
    return next((f for f in FAMILIES if f in low), "") or next((v for k, v in ALIASES.items() if k in low), "")
