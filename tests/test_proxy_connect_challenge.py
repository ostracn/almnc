"""A CONNECT without the session's credentials is challenged, so clients that wait for a challenge (git) can answer it."""
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

os.environ["ALMNC_HOME"] = tempfile.mkdtemp(prefix="almnc-test-")
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from getalmnc import config, proxy  # noqa: E402


class FakeTls:
    host = "api.anthropic.com"
    context = None

    def __init__(self, ok):
        self.ok = ok

    def authorized(self, header):
        return self.ok and header == "Basic good"


def connect(port, headers=""):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(f"CONNECT github.com:443 HTTP/1.1\r\nHost: github.com:443\r\n{headers}\r\n".encode())
        return sock.recv(4096).decode("latin-1")


class ConnectChallengeTest(unittest.TestCase):
    def setUp(self):
        p = proxy.build(config.load())
        p.tls = FakeTls(True)
        self.srv = p.serve(port=0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_connect_without_credentials_is_challenged(self):
        reply = connect(self.port)
        self.assertTrue(reply.startswith("HTTP/1.0 407") or reply.startswith("HTTP/1.1 407"), reply)
        self.assertIn('Proxy-Authenticate: Basic realm="almnc"', reply)

    def test_connect_with_wrong_credentials_is_still_refused(self):
        reply = connect(self.port, "Proxy-Authorization: Basic bad\r\n")
        self.assertIn(" 407 ", reply.split("\r\n")[0])


if __name__ == "__main__":
    unittest.main()
