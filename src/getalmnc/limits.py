"""Hold a login back after a usage-limit reply, until its reset.

A token is only read for one request and never stored or logged; the cooldown table is keyed by a hash of the
token and lives in memory.
"""
import datetime
import hashlib
import json
import math
import os
import re
import threading
import time

_lock = threading.Lock()
_until = {}  # sha256(token) -> when it may be tried again
COOLDOWN_MINUTES = 30  # how long a login that hit its limit with no reset time given is left alone

FALLBACK_TO = ("api.anthropic.com", 443)  # the only upstream a login's token may be sent to


def allowed(proxy) -> bool:
    """True when the proxy's upstream is exactly the Anthropic API over HTTPS."""
    return bool(proxy.secure and (proxy.host, proxy.port) == FALLBACK_TO)


def _key(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


def token(folder):
    """The access token in `<folder>/.credentials.json` if it stays valid for another minute, else None."""
    try:
        path = os.path.join(os.path.expanduser(str(folder)), ".credentials.json")
        with open(path, encoding="utf-8") as handle:
            oauth = json.load(handle)["claudeAiOauth"]
        tok = oauth["accessToken"]
        if isinstance(tok, str) and tok and float(oauth["expiresAt"]) / 1000 > time.time() + 60:
            return tok
    except Exception:
        pass
    return None


def is_limit(status, body: bytes, header=None) -> bool:
    """A 429 that says the plan's usage is spent, not a plain rate limit.

    `header(name)` reads a reply header: a unified status of `rejected` counts on its own."""
    if status != 429:
        return False
    try:
        if str(header("anthropic-ratelimit-unified-status") or "").strip().lower() == "rejected":
            return True
    except Exception:
        pass
    text = bytes(body or b"")[:2000].decode("utf-8", "replace").lower()
    return "usage_limit" in text or "usage limit" in text or ("hit your" in text and "limit" in text)


RESETS = re.compile(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\b(?:[^()]{0,20}\(([^)]{1,40})\))?", re.I)


def _clock(body: bytes, now: float):
    """The next time the clock reading in 'resets 2:30am (Zone)' occurs, or None."""
    found = RESETS.search(bytes(body or b"")[:2000].decode("utf-8", "replace"))
    if not found:
        return None
    hour, minute, ampm, zone = int(found[1]), int(found[2] or 0), found[3].lower(), found[4]
    if not 1 <= hour <= 12 or minute > 59:
        return None
    hour = hour % 12 + (12 if ampm == "p" else 0)
    tz = None
    if zone:
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(zone.strip())
        except Exception:  # no zone data or an odd name: read the clock as local time
            pass
    here = datetime.datetime.fromtimestamp(now, tz)
    due = here.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due <= here:
        due += datetime.timedelta(days=1)
    return due.timestamp()


def reset_at(header, body: bytes, now=None) -> float:
    """When this login's usage comes back. `header(name)` reads a reply header.

    Order: anthropic-ratelimit-unified-reset (unix seconds), retry-after (seconds), the
    'resets 2:30am' wording of the body, then COOLDOWN_MINUTES. Kept between 1 minute and 7 days."""
    now = time.time() if now is None else now
    at = None
    for name_, convert in (("anthropic-ratelimit-unified-reset", float), ("retry-after", lambda v: now + float(v))):
        try:
            at = convert(str(header(name_)).strip())
            if not math.isfinite(at):
                at = None
                continue
            break
        except Exception:
            pass
    if at is None:
        try:
            at = _clock(body, now)
        except Exception:
            at = None
    if at is None:
        at = now + COOLDOWN_MINUTES * 60
    return min(max(at, now + 60), now + 7 * 86400)


def mark(tok: str, until=None):
    """Remember that this login is out of usage until `until` (default: COOLDOWN_MINUTES from now)."""
    with _lock:
        _until[_key(tok)] = until or time.time() + COOLDOWN_MINUTES * 60


def cooling_until(tok: str):
    with _lock:
        until = _until.get(_key(tok), 0)
    return until if until > time.time() else None
