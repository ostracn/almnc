TOKEN_FIELDS = ("input", "output", "cache_write", "cache_read")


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
