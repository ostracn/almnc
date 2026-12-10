import unittest
from unittest import mock

from getalmnc import config


class OldRoutingKeys(unittest.TestCase):
    def test_old_routing_keys_are_ignored(self):
        with mock.patch.object(config, "_file", return_value={"routing": {"mode": "all", "effort": "bad"}}):
            self.assertNotIn("routing", config.DEFAULTS)
            config.load()


if __name__ == "__main__":
    unittest.main()
