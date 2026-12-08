import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from getalmnc import launcher


class Sess:
    host = "api.anthropic.com"
    bundle = "x.pem"
    def proxy_url(self, port):
        return f"http://almnc:t@127.0.0.1:{port}"


class GitProxyAuth(unittest.TestCase):
    def test_git_sends_proxy_credentials_first(self):
        env = launcher.https_env(Sess(), 1234, parent={})
        self.assertEqual((env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]), ("1", "http.proxyAuthMethod", "basic"))

    def test_keeps_the_users_own_git_config(self):
        env = launcher.https_env(Sess(), 1234, parent={"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "a.b", "GIT_CONFIG_VALUE_0": "1",
                                                      "GIT_CONFIG_KEY_1": "c.d", "GIT_CONFIG_VALUE_1": "2"})
        self.assertEqual((env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_KEY_2"], env["GIT_CONFIG_KEY_0"]), ("3", "http.proxyAuthMethod", "a.b"))

    def test_bad_count_is_ignored(self):
        env = launcher.https_env(Sess(), 1234, parent={"GIT_CONFIG_COUNT": "junk"})
        self.assertEqual(env["GIT_CONFIG_COUNT"], "1")


if __name__ == "__main__":
    unittest.main()
