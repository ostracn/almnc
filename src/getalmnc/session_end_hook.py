import http.client
import json
import os
import sys
from urllib.parse import urlsplit


def main() -> int:
    try:
        session = str(json.load(sys.stdin).get("session_id") or "")
        base = urlsplit(os.environ.get("ANTHROPIC_BASE_URL") or "")
        if not session or base.hostname not in ("127.0.0.1", "localhost", "::1") or not base.port:
            return 0
        body = json.dumps({"session_id": session}).encode()
        conn = http.client.HTTPConnection(base.hostname, base.port, timeout=2)
        try:
            conn.request("POST", base.path.rstrip("/") + "/almnc/session/end", body=body,
                         headers={"Content-Type": "application/json"})
            conn.getresponse().read()
        finally:
            conn.close()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
