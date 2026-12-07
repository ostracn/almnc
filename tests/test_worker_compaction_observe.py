import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc import config, proxy  # noqa: E402
from getalmnc.pipeline import Pipeline  # noqa: E402
from getalmnc.worker import Worker  # noqa: E402

TOOLS = [{"name": "Read", "description": "d", "input_schema": {"type": "object"}}]


def event(name, data):
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


REPLY = "".join([
    event("message_start", {"type": "message_start",
                            "message": {"model": "claude-sonnet-4-5", "usage": {"input_tokens": 50, "output_tokens": 1}}}),
    event("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
    event("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "done"}}),
    event("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 5}}),
])


class CompactionModeObserve(unittest.TestCase):
    def test_compaction_mode_never_files_a_conversation_without_its_project(self):
        cfg = copy.deepcopy(config.load())
        cfg["memory"]["summary_model"] = ""
        layers, memory, store = proxy.build_layers(cfg)
        pipeline = Pipeline(cfg, state=memory.state, memory_store=store, layers=layers)
        worker = Worker(pipeline)
        body = json.dumps({"model": "claude-sonnet-4-5", "max_tokens": 8,
                           "system": "Primary working directory: C:/work/compaction-observe", "tools": TOOLS,
                           "messages": [{"role": "user", "content": "please fix the login bug in compaction observe"}]})
        r = worker.handle({"call": "rewrite", "request_id": "cobs-1", "layers": "compaction",
                           "headers": {"x-claude-code-session-id": "compaction-observe"}, "body": body})
        self.assertTrue(r["ok"], r)
        lane = worker.open["cobs-1"][0].lane
        self.assertTrue(lane)
        worker.handle({"call": "observe", "request_id": "cobs-1", "status": 200, "reply_body": REPLY})
        pipeline.drain()
        projects = [row["project"] for row in store.run("select project from convo where lane = ?", (lane,))]
        self.assertNotIn("", projects)


if __name__ == "__main__":
    unittest.main()
