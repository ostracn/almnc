import math
import time

HOUR = 3600
WINDOW = 5 * HOUR
TOKEN_FIELDS = ("input", "output", "cache_write", "cache_read")


def is_limit(status, body: bytes, header=None) -> bool:
    """A 429 that says the plan's usage is spent, not a plain rate limit. A unified status of `rejected` counts on its own."""
    if status != 429:
        return False
    try:
        if str(header("anthropic-ratelimit-unified-status") or "").strip().lower() == "rejected":
            return True
    except Exception:
        pass
    text = bytes(body or b"")[:2000].decode("utf-8", "replace").lower()
    return "usage_limit" in text or "usage limit" in text or ("hit your" in text and "limit" in text)


def p90(values):
    ordered = sorted(values)
    return ordered[math.ceil(0.9 * len(ordered)) - 1]


def record(state, lane, usage_dict, tool_names, task="", compacted=False):
    cc = usage_dict.get("cache_creation_input_tokens", 0)
    cr = usage_dict.get("cache_read_input_tokens", 0)
    rewritten = 0

    def change(run):
        nonlocal rewritten
        run = run or {"input": 0, "output": 0, "cache_write": 0, "cache_read": 0, "requests": 0,
                      "tools": {}, "breaks": [], "task": "", "prev": {}}
        prev = run["prev"]
        if prev and not compacted:
            lost = max(0, prev["cc"] + prev["cr"] - cr)
            if lost > 1024:
                rewritten = lost
                run["breaks"].append(lost)
        if run["requests"] == 0:
            run["task"] = task
        run["input"] += usage_dict.get("input_tokens", 0)
        run["output"] += usage_dict.get("output_tokens", 0)
        run["cache_write"] += cc
        run["cache_read"] += cr
        run["requests"] += 1
        for name in tool_names:
            run["tools"][name] = run["tools"].get(name, 0) + 1
        run["prev"] = {"cc": cc, "cr": cr}
        return run

    state.update(f"runusage:{lane}", change)
    return rewritten


def score(memory, convo_id):
    state = memory.state
    row = memory.store.run("select lane, agent_type, review, review_note from convo where id = ?", (convo_id,))[0]
    run = state.get(f"runusage:{row['lane']}")
    mark = f"usagescored:{convo_id}"
    if not run or state.get(mark) or row["review"] != "reviewed":
        return ""
    state.put(mark, True)
    total = sum(run[f] for f in TOKEN_FIELDS)
    hist_key = f"usagehist:{row['agent_type']}"
    prior = state.get(hist_key, [])
    state.put(hist_key, (prior + [total])[-20:])
    outlier = len(prior) >= 5 and total > 2 * p90(prior)
    if not outlier and not run["breaks"]:
        return ""

    k = lambda n: round(n / 1000)
    base = p90(prior) if prior else total
    parts = [f"Usage: {row['agent_type']} {k(total)}k tok (out {k(run['output'])}k, cw {k(run['cache_write'])}k, "
             f"cr {k(run['cache_read'])}k), {total / max(base, 1):.1f}x p90 {k(base)}k",
             f"{run['requests']} req", f"hit {round(run['cache_read'] * 100 / total)}%"]
    if run["breaks"]:
        n = len(run["breaks"])
        parts.append(f"{n} break{'s' if n > 1 else ''} {k(sum(run['breaks']))}k")
    if run["tools"]:
        ranked = sorted(run["tools"].items(), key=lambda kv: -kv[1])
        parts.append("tools " + " ".join(f"{name} x{count}" for name, count in ranked))
    note = "; ".join(parts) + "."
    if run["task"]:
        note += f" Task: {run['task']}."

    verdict = row["review_note"]
    text = verdict + "\n" + note
    if len(text) > 500:
        text = verdict + "\n" + note[:max(0, 500 - len(verdict) - 1)]
    memory.store.run("update convo set review_note = ?, lessoned = 0 where id = ?", (text, convo_id))
    return note


def window(state, account, now, tokens, hit_limit=False):
    key = f"window:{account}"
    cur = state.get(key)
    if cur and now - cur["start"] > WINDOW:
        state.update(f"windows:{account}", lambda closed: ((closed or []) + [cur])[-50:])
        cur = None
    cur = cur or {"start": now, "tokens": 0, "hit_limit": False}
    cur["tokens"] += tokens
    cur["hit_limit"] = cur["hit_limit"] or hit_limit
    state.put(key, cur)


def forecast(state, account, now):
    cur = state.get(f"window:{account}")
    closed = state.get(f"windows:{account}") or []
    if not cur or not closed:
        return ""
    hits = [w["tokens"] for w in closed if w["hit_limit"]]
    limit = p90(hits or [w["tokens"] for w in closed])
    elapsed = (now - cur["start"]) / 60
    tokens = cur["tokens"]
    burn = tokens / elapsed if elapsed > 0 else 0
    if burn <= 0 or limit <= 0 or tokens + burn * (WINDOW / 60 - elapsed) <= limit:
        return ""
    hit = now + (limit - tokens) / burn * 60
    fmt = lambda t: time.strftime("%H:%M", time.localtime(t))
    return (f"[usage] {tokens * 100 // limit}% of window; on pace to hit limit ~{fmt(hit)} "
            f"(reset {fmt(cur['start'] + WINDOW)}).")


def append_note(messages, line):
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message["content"]
            if isinstance(content, str):
                message["content"] = content + "\n\n" + line
            else:
                message["content"] = [*content, {"type": "text", "text": line}]
            return
