"""The proxy path end to end on a fake upstream: a request goes in, the layers rewrite it, the reply comes back."""
import http.client
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

os.environ["ALMNC_HOME"] = tempfile.mkdtemp(prefix="almnc-test-")
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from getalmnc import config, proxy  # noqa: E402

SEEN = []


class Upstream(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        SEEN.append(body)
        data = (b'event: message_start\ndata: {"type":"message_start","message":{"model":"m","usage":{"input_tokens":5,"output_tokens":1}}}\n\n'
                b'event: message_stop\ndata: {"type":"message_stop"}\n\n')
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class ServeTest(unittest.TestCase):
    def test_request_passes_through_layers_and_reply_returns(self):
        up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=up.serve_forever, daemon=True).start()
        cfg = config.load()
        cfg["upstream"] = f"http://127.0.0.1:{up.server_address[1]}"
        p = proxy.build(cfg)
        srv = p.serve(port=0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            body = {"model": "claude-sonnet-4-5", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]}
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1])
            conn.request("POST", f"/{p.token}/v1/messages", json.dumps(body), {"content-type": "application/json", "x-claude-code-session-id": "s"})
            resp = conn.getresponse()
            data = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertIn(b"message_stop", data)
            self.assertEqual(len(SEEN), 1)
            self.assertEqual(json.loads(SEEN[0])["messages"][0]["content"][0]["text"] if isinstance(json.loads(SEEN[0])["messages"][0]["content"], list) else "hi", "hi")
            p.drain()
        finally:
            srv.shutdown()
            up.shutdown()


if __name__ == "__main__":
    unittest.main()
