import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from getalmnc import launcher


class Sess:
    host = "api.anthropic.com"
    bundle = "x.pem"
    def proxy_url(self, port):
        return f"http://almnc:t@127.0.0.1:{port}"


def env_for(parent):
    return launcher.https_env(Sess(), 1234, parent=parent)


class Skip(unittest.TestCase):
    def test_http_proxy_in_env_leaves_git_alone(self):
        for k in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
            self.assertNotIn("GIT_CONFIG_COUNT", env_for({k: "http://corp:1"}), k)

    def test_users_own_git_proxy_keys_leave_git_alone(self):
        for key in ("http.proxy", "http.proxyAuthMethod", "HTTP.PROXY"):
            env = env_for({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": key, "GIT_CONFIG_VALUE_0": "x"})
            self.assertEqual(env["GIT_CONFIG_COUNT"], "1", key)
            self.assertNotIn("GIT_CONFIG_KEY_1", env, key)

    def test_git_config_parameters_with_proxy_leaves_git_alone(self):
        env = env_for({"GIT_CONFIG_PARAMETERS": "'http.proxy=http://corp:1'"})
        self.assertNotIn("GIT_CONFIG_COUNT", env)


if __name__ == "__main__":
    unittest.main()
