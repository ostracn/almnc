import shutil
import sys
from datetime import datetime
from pathlib import Path


def move_legacy(home: Path) -> None:
    old = home.parent / ".almanac"
    if not old.is_dir() or home.exists():
        return
    backup = home.parent / f".almanac.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    shutil.copytree(old, backup)
    old.rename(home)
    print(f"Almnc: moved {old} to {home}; a copy of the old folder is at {backup}", file=sys.stderr)
