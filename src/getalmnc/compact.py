"""Stub aged large tool results to memory_read pointers, name the memory tools in Claude Code's summary request, and log usage."""
import hashlib
import json

from . import request as rq
from . import sse
from .memory import result_text

MIN_RATIO, MAX_RATIO = 2.0, 6.0
CHARS_PER_TOKEN = 3.0  # conservative: real text runs a little over 3 characters a token
STUB = ("[Almnc removed this tool result to keep the turn inside the context window ({n} characters). "
        "Run the tool again if you need it.]")
STUB_RAW = ("[Almnc removed this tool result ({n} characters). "
            "Read it back with the almnc memory_read tool: {{\"result\": \"{id}\"}}]")
NO_TEXT = "(this result held no text, for example only an image, so nothing was kept)"
CLEARED_TEXT = "[Old tool result content cleared]"
SUMMARY_TASK = "Your task is to create a detailed summary of the conversation"
SUMMARY_HINT = "Earlier tool results and their details can be read back with memory_read by id, or found with memory_search."
COLD_FLOOR = 1.5  # x target_tokens: a cold return is compacted from this size, since its prefix is rewritten anyway
RETRY_AFTER = 40  # messages: a refused compaction is tried again after this much growth


def _unmarked(block):
    return {k: v for k, v in block.items() if k != "cache_control"} if isinstance(block, dict) else block


def _short_hash(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]


def block_hashes(body) -> list:
    system = body.get("system") or []
    system = [{"type": "text", "text": system}] if isinstance(system, str) else system
    hashes = [_short_hash(_unmarked(b)) for b in system]
    hashes.append(_short_hash([_unmarked(t) for t in body.get("tools") or []]))
    for msg in body.get("messages") or []:
        content = msg.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        hashes += [_short_hash(_unmarked(b)) for b in blocks]
    return hashes


def _chars(body, messages) -> int:
    size = len(json.dumps(body.get("system") or "", ensure_ascii=False))
    size += sum(len(json.dumps(t)) for t in body.get("tools") or [] if isinstance(t, dict) and not t.get("defer_loading"))
    return size + sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)


def estimate(body, ctx, messages, seen=False) -> int:
    """Input tokens this request would take, from the last reply's exact count when there is one (or from `seen`)."""
    if seen is False:
        seen = ctx.state.get(f"usage:{ctx.lane}")
    ratio = CHARS_PER_TOKEN
    if seen and seen.get("chars") and seen.get("tokens") and MIN_RATIO <= seen["chars"] / seen["tokens"] <= MAX_RATIO:
        ratio = seen["chars"] / seen["tokens"]
    if seen and 0 < seen["messages"] <= len(body["messages"]):
        start = seen["messages"]
        added = sum(len(json.dumps(m, ensure_ascii=False)) for i, m in enumerate(body["messages"][start:], start)
                    if not (i == start and m.get("role") == "assistant"))  # only that request's own reply is in the count; a late count leaves later replies out
        return int(seen["tokens"] + added / ratio)
    return int(_chars(body, messages) / ratio)


def _cleared(content) -> bool:
    return content == CLEARED_TEXT


def blocked(ctx, messages) -> bool:
    """True while a refusal of this conversation's compacted form still holds. It lapses after RETRY_AFTER more messages,
    so a long conversation is never left with no compaction at all (an old mark without a count lapses at once)."""
    mark = ctx.state.get(f"nocompact:{ctx.lane}")
    if not mark:
        return False
    at = mark.get("at") if isinstance(mark, dict) else None
    return isinstance(at, int) and len(messages) < at + RETRY_AFTER


class CompactLayer:
    def __init__(self, memory):
        self.memory = memory

    def transform(self, body, ctx):
        cfg, messages = ctx.cfg["compaction"], body.get("messages") or []
        if not (cfg["enabled"] and rq.has_client_tools(body) and len(messages) > 2) or blocked(ctx, messages):
            return
        stubbed = self._age(body, ctx, cfg, messages)
        if stubbed:
            ctx.stats["compaction"] = {"stubbed": stubbed}
            if not ctx.agent:
                ctx.stats["compaction"]["hashes"] = block_hashes(body)
        self._hint(messages)

    @staticmethod
    def _wording(ctx, kept, ids, body) -> str:
        if kept.get("tpl"):
            return kept["tpl"]
        named = any(isinstance(t, dict) and str(t.get("name") or "").endswith("memory_read") for t in body.get("tools") or [])
        return STUB_RAW if not ids and ctx.cfg["memory"]["enabled"] and named else STUB

    @staticmethod
    def _hint(out) -> bool:
        last = out[-1] if out else None
        if not isinstance(last, dict) or last.get("role") != "user":
            return False
        if SUMMARY_TASK not in "\n".join(b.get("text", "") for b in rq.blocks(last)):
            return False
        out[-1] = dict(last, content=rq.blocks(last) + [{"type": "text", "text": SUMMARY_HINT}])
        return True

    def _age(self, body, ctx, cfg, out) -> int:
        over, after = float(cfg.get("stub_over_tokens") or 0) * CHARS_PER_TOKEN, int(cfg.get("stub_after_calls") or 0)
        key = f"stubs:{ctx.lane}"
        kept = ctx.state.get(key) or {}
        ids = dict(kept.get("ids") or {})
        tpl = self._wording(ctx, kept, ids, body)
        tail_key = f"stubtail:{ctx.lane}"
        seen = ctx.state.get(tail_key)
        first_new = seen if isinstance(seen, int) and not ctx.cold else len(out) if ctx.thread == "fork" and not ctx.cold else 0
        if seen != len(out):
            ctx.state.put(tail_key, len(out))
        later, calls = [0] * len(out), 0
        for i in range(len(out) - 1, -1, -1):
            later[i] = calls
            calls += sum(1 for b in rq.blocks(out[i]) if b.get("type") == "tool_use")
        changed, count = False, 0
        for i, msg in enumerate(out):
            for block in rq.blocks(msg):
                if block.get("type") != "tool_result":
                    continue
                uid = block.get("tool_use_id")
                if uid in ids:
                    block["content"] = tpl.format(n=ids[uid], id=uid)
                    count += 1
                    continue
                if i < first_new:
                    continue
                text = result_text(block)
                if not _cleared(block.get("content")) and (later[i] < after or len(text) <= over):
                    continue
                if _cleared(block.get("content")) and not self.memory.has_raw(ctx.lane, uid):
                    continue
                n = len(self.memory.raw(uid) or "") if _cleared(block.get("content")) else len(text)
                if "{id}" in tpl and ctx.cfg["memory"]["enabled"] and not self.memory.has_raw(ctx.lane, uid):
                    self.memory.save_raw(ctx.lane, uid, text or NO_TEXT, cleaned=True)
                ids[uid] = n
                block["content"] = tpl.format(n=n, id=uid)
                changed, count = True, count + 1
        if changed:
            ctx.state.put(key, dict(kept, ids=ids, tpl=tpl))
        return count

    def observe(self, ctx, orig, reply):
        if ctx.agent or not rq.has_client_tools(orig):
            return
        usage = reply.get("usage") or {}
        ctx.state.put(f"usage:{ctx.lane}", {"tokens": sse.input_tokens(usage) + int(usage.get("output_tokens") or 0),
                                             "messages": len(orig["messages"]), "chars": _chars(orig, orig["messages"])})
