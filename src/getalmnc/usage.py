import math

TOKEN_FIELDS = ("input", "output", "cache_write", "cache_read")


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
