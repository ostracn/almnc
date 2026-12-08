"""Inspector regression tests: git in Claude Code's HTTPS-proxy environment sends the session credentials with its
first CONNECT to almnc, and keeps its own auth negotiation with any other proxy the user's git is set to use."""
import base64
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

os.environ["ALMNC_HOME"] = tempfile.mkdtemp(prefix="almnc-test-")
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from getalmnc import config, launcher, proxy  # noqa: E402

GOOD = "Basic " + base64.b64encode(b"almnc:tok").decode()


class Sess:
    host = "api.anthropic.com"
    bundle = "x.pem"
    context = None

    def __init__(self, seen=None):
        self.seen = seen if seen is not None else []

    def authorized(self, header):
        self.seen.append(header)
        return header == GOOD

    def proxy_url(self, port):
        return f"http://almnc:tok@127.0.0.1:{port}"


def git_parent(gitconfig):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GIT_", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"))}
    env.update({"GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"})
    return env


def serve(sock, handle):
    def loop():
        while True:
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            with conn:
                handle(conn)
    threading.Thread(target=loop, daemon=True).start()


def read_head(conn):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:
            break
        data += chunk
    return data.decode("latin-1")


class GitProxyAuthScope(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="almnc-git-"))
        self.gitconfig = self.dir / "gitconfig"
        self.gitconfig.write_text("")

    def test_git_sends_the_session_credentials_on_its_first_connect_to_almnc(self):
        target = socket.create_server(("127.0.0.1", 0))
        serve(target, lambda conn: None)
        seen = []
        p = proxy.build(config.load())
        p.env = {}
        p.tls = Sess(seen)
        srv = p.serve(port=0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            env = launcher.https_env(Sess(), srv.server_address[1], parent=git_parent(self.gitconfig))
            env["NO_PROXY"] = ""
            subprocess.run(["git", "ls-remote", f"https://127.0.0.1:{target.getsockname()[1]}/x.git"],
                           env=env, capture_output=True, timeout=60)
        finally:
            srv.shutdown()
            srv.server_close()
            target.close()
        self.assertTrue(seen, "git never sent a CONNECT to almnc")
        self.assertEqual(seen[0], GOOD, f"git's first CONNECT to almnc carried {seen[0]!r}")

    def corp_proxy_auth(self, configure):
        corp = socket.create_server(("127.0.0.1", 0))
        seen = []

        def challenge(conn):
            head = read_head(conn)
            auth = [line.partition(":")[2].strip() for line in head.split("\r\n") if line.lower().startswith("proxy-authorization:")]
            seen.append(auth[0] if auth else None)
            conn.sendall(b"HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Negotiate\r\n"
                         b"Proxy-Authenticate: NTLM\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

        serve(corp, challenge)
        corp_url = f"http://alice:s3cret@127.0.0.1:{corp.getsockname()[1]}"
        try:
            parent, remote = configure(git_parent(self.gitconfig), corp_url)
            env = launcher.https_env(Sess(), 1, parent=parent)
            subprocess.run(["git", "ls-remote", remote], env=env, capture_output=True, timeout=60)
        finally:
            corp.close()
        self.assertTrue(seen, "git never reached the user's own proxy")
        return seen

    def assert_no_cleartext_password(self, seen):
        leaked = [s for s in seen if s and s.lower().startswith("basic ")]
        self.assertEqual(leaked, [], "git sent the user's proxy password in Basic to their own proxy, which offered only "
                                     "Negotiate and NTLM: " + repr([base64.b64decode(s.split()[1]).decode() for s in leaked]))

    def test_git_proxy_from_the_users_git_config_keeps_its_auth_negotiation(self):
        def configure(parent, corp_url):
            self.gitconfig.write_text(f"[http]\n\tproxy = {corp_url}\n")
            return parent, "https://example.invalid/x.git"
        self.assert_no_cleartext_password(self.corp_proxy_auth(configure))

    def test_git_proxy_from_http_proxy_keeps_its_auth_negotiation(self):
        def configure(parent, corp_url):
            parent["http_proxy"] = corp_url
            return parent, "http://example.invalid/x.git"
        self.assert_no_cleartext_password(self.corp_proxy_auth(configure))


if __name__ == "__main__":
    unittest.main()
