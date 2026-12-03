"""Puts the prompt-library note before the newest typed request of the main thread, frozen per lane and turn.

The note is decided once per (lane, turn, digest of the typed text), an empty one included, so every later request of the
conversation carries the same bytes.
"""
from . import library, report
from .memory import MemoryLayer
from .routing import CONTINUE, _digest, handwritten, person_text, person_turns
from .startup import _insert_before_last

MIN_REQUEST = 12


def _memory_tools(cfg) -> bool:
    memory = cfg.get("memory") or {}
    return bool(memory.get("enabled", True) and memory.get("tools", True))


class LibraryLayer:
    @staticmethod
    def _key(ctx, turn, text) -> str:
        return f"library:{ctx.lane}:{turn}:{_digest(text)}"

    def transform(self, body, ctx):
        lib = ctx.cfg.get("library") or {}
        if not (lib.get("enabled", True) and lib.get("inject", True)) or ctx.state is None or ctx.kind != "messages":
            return
        if not MemoryLayer._main_thread(body, ctx):
            return
        try:
            self._apply(body, ctx)
        except Exception as exc:  # fail open: a bad library must never block a turn
            report.log_error("library", exc, ctx)

    def _apply(self, body, ctx):
        messages, orig = body["messages"], (ctx.orig or body)["messages"]
        seen, mine = person_turns(orig), person_turns(messages)
        if not seen:
            return
        last = len(seen) - 1
        newest = person_text(orig[seen[last]])
        key = self._key(ctx, last, newest)
        text = ctx.state.get(key)
        if text is None:
            low = handwritten(newest)
            text = "" if len(low) < MIN_REQUEST or CONTINUE.match(low) else ctx.state.frozen(key, lambda: self._entry(ctx, low))
        if last and len(mine) == len(seen):
            kept = ctx.state.scan(f"library:{ctx.lane}:")
            for turn in range(last):
                old = kept.get(self._key(ctx, turn, person_text(orig[seen[turn]])))
                if old:
                    _insert_before_last(messages[mine[turn]], old)
        if text:
            _insert_before_last(messages[mine[-1]], text)
            ctx.stats.setdefault("library_note", {})["chars"] = len(text)

    @staticmethod
    def _entry(ctx, low) -> str:
        cfg = ctx.cfg.get("library") or {}
        hit = library.find(ctx.memory_store, low, ctx.project or "", cfg.get("threshold", library.THRESHOLD), library.min_tools(ctx.cfg))
        if not hit or f"[{hit[0]['node']}]" in (ctx.state.get(f"recall:{ctx.lane}") or ""):
            return ""
        entry, score = hit
        entry["uses"] = library.bump(ctx.memory_store, entry["id"])
        ctx.stats["library"] = {"id": entry["id"], "score": score}
        return library.note(entry, cfg.get("note_chars", library.NOTE_CHARS), _memory_tools(ctx.cfg))
