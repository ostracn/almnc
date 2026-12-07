"""Inspector regression tests: after a 407 on CONNECT, a client that answers the challenge on the same connection
(libcurl, so git) gets its tunnel, or the 407 says Connection: close so the client opens a new one."""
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

    def authorized(self, header):
        return header == "Basic good"


def read_reply(sock):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            return data.decode("latin-1")
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    length = 0
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            length = int(value.strip())
    while len(body) < length:
        chunk = sock.recv(4096)
        if not chunk:
            break
        body += chunk
    return head.decode("latin-1")


class ConnectRetryOnSameConnectionTest(unittest.TestCase):
    def setUp(self):
        self.target = socket.create_server(("127.0.0.1", 0))
        p = proxy.build(config.load())
        p.env = {}
        p.tls = FakeTls()
        self.srv = p.serve(port=0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.target.close()

    def test_challenged_client_can_answer_on_the_same_connection(self):
        dest = f"127.0.0.1:{self.target.getsockname()[1]}"
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(f"CONNECT {dest} HTTP/1.1\r\nHost: {dest}\r\nProxy-Connection: Keep-Alive\r\n\r\n".encode())
            head = read_reply(sock)
            self.assertIn(" 407 ", head.split("\r\n")[0], head)
            if any(line.lower().replace(" ", "") == "connection:close" for line in head.split("\r\n")[1:]):
                return
            retry = (f"CONNECT {dest} HTTP/1.1\r\nHost: {dest}\r\nProxy-Authorization: Basic good\r\n"
                     "Proxy-Connection: Keep-Alive\r\n\r\n")
            try:
                sock.sendall(retry.encode())
                second = read_reply(sock)
            except OSError as exc:
                second = f"<{type(exc).__name__}>"
            self.assertIn(" 200 ", second.split("\r\n")[0],
                          "the 407 kept the connection open (no Connection: close) but the retry on it got: " + repr(second))


if __name__ == "__main__":
    unittest.main()
