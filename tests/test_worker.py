"""`almnc worker` over real stdio: the same body in gives the same bytes out as the proxy path (golden, recorded
before the split), and the protocol answers every kind of line."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import golden_rewrite  # noqa: E402  (sets ALMNC_HOME for this process; the child gets its own below)


class WorkerTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.mkdtemp(prefix="almnc-worker-")
        Path(home, "config.json").write_text('{"startup": {"strip_spawn_rule": true}}', encoding="utf-8")
        env = dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="cp1252", ALMNC_HOME=home, PYTHONPATH=str(HERE.parent / "src"))
        self.proc = subprocess.Popen([sys.executable, "-m", "getalmnc", "worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=env, text=True, encoding="utf-8")
        self.n = 0

    def tearDown(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=30)

    def call(self, **msg):
        self.n += 1
        self.proc.stdin.write(json.dumps({"id": self.n, **msg}) + "\n")
        self.proc.stdin.flush()
        reply = json.loads(self.proc.stdout.readline())
        self.assertEqual(reply["id"], self.n)
        return reply

    def test_hello(self):
        r = self.call(call="hello", host_version="0.1.0")
        self.assertTrue(r["ok"])
        self.assertEqual((r["name"], r["protocol"]), ("almnc", 2))
        self.assertEqual(r["capabilities"], ["rewrite", "observe", "startup_only", "hints", "layers"])

    def test_same_body_in_same_body_out_as_the_proxy_path(self):
        want = json.loads(golden_rewrite.GOLDEN.read_text(encoding="utf-8"))
        for name, body in golden_rewrite.bodies():
            raw = json.dumps(body)
            r = self.call(call="rewrite", request_id=name, headers={"x-claude-code-session-id": "sess-1"}, body=raw, login="work")
            self.assertTrue(r["ok"], r)
            self.assertEqual(hashlib.sha256(r["body"].encode()).hexdigest(), want[name]["sha256"], name)
            done = self.call(call="observe", request_id=name, status=200, login="work",
                             reply_body='event: message_stop\ndata: {"type":"message_stop"}\n\n')
            self.assertEqual(done, {"id": self.n, "ok": True, "hints": {}})

    def test_non_claude_request_is_returned_untouched(self):
        raw = json.dumps({"model": "x", "messages": [{"role": "user", "content": "hi"}]})
        r = self.call(call="rewrite", request_id="a", headers={}, body=raw)
        self.assertEqual(r["body"], raw)

    def test_raw_utf8_survives_whatever_the_locale(self):
        raw = json.dumps({"model": "x", "messages": [{"role": "user", "content": "café 你好 😀"}]}, ensure_ascii=False)
        self.n += 1
        self.proc.stdin.write(json.dumps({"id": self.n, "call": "rewrite", "request_id": "u", "headers": {}, "body": raw},
                                         ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        self.assertEqual(json.loads(self.proc.stdout.readline())["body"], raw)

    def test_bad_lines_do_not_stop_the_worker(self):
        self.proc.stdin.write("not json\n[1]\n")
        self.proc.stdin.flush()
        self.assertFalse(json.loads(self.proc.stdout.readline())["ok"])
        self.assertFalse(json.loads(self.proc.stdout.readline())["ok"])
        self.assertFalse(self.call(call="nope")["ok"])
        self.assertTrue(self.call(call="hello")["ok"])
        self.assertEqual(self.call(call="observe", request_id="never-seen")["hints"], {})


class RefusalTest(unittest.TestCase):
    def test_too_long_becomes_a_reply_instead(self):
        from getalmnc import config, proxy
        from getalmnc.pipeline import Pipeline
        from getalmnc.worker import Worker
        cfg = config.load()
        cfg["compaction"]["working_tokens"] = 100
        layers, memory, store = proxy.build_layers(cfg)
        worker = Worker(Pipeline(cfg, state=memory.state, memory_store=store, layers=layers))
        tools = [{"name": "Read", "description": "d", "input_schema": {"type": "object"}}]

        def send(text, n):
            body = {"model": "claude-sonnet-4-5", "tools": tools, "max_tokens": 8, "messages": [{"role": "user", "content": "task"}]
                    + [{"role": "assistant" if i % 2 else "user", "content": text + str(i)} for i in range(n)]}
            return worker.handle({"call": "rewrite", "request_id": f"r{n}", "headers": {"x-claude-code-session-id": "s"},
                                  "body": json.dumps(body)})
        self.assertIn("body", send("a", 1))  # sets the baseline
        r = send("long words " * 400, 5)
        self.assertEqual(r["reply"]["status"], 400)
        self.assertIn("prompt is too long", json.loads(r["reply"]["body"])["error"]["message"])


if __name__ == "__main__":
    unittest.main()
