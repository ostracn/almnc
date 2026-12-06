"""A status for every stored exchange: what compaction needs to know to keep the right things.

    open        still needs something: the newest exchange, or one that ended on a question
    done        finished, nothing standing
    decision    the person stated a rule or a choice that should keep holding
    superseded  the person's next message said the attempt went wrong
    noise       an acknowledgement, or a command echo

The rules are plain code and run whenever an exchange is stored, again for the
conversation's last few exchanges (a later message can change an earlier one's
status). A small model may refine a status when it writes the summary (see
summarize.py): its value replaces the rule's, except that a rule-made `decision`
or `superseded` is never downgraded.
"""
import hashlib
import re
import time

from . import request as rq

STATUSES = ("open", "done", "decision", "superseded", "noise")
SHOWN = STATUSES + ("stale",)  # what a reader is shown: 'stale' is read-time only, so the model can never store it
OLD_DAYS = 14  # work this old is never listed as open: nobody is still waiting on it
OPEN_KEEP = 15  # an exchange this far behind the newest is no longer listed as open: nobody closes them by hand
STALE_CONVOS = 6  # an open exchange with more newer main-thread conversations in its project is shown as stale, never stored as one
# The one place the wording of a standing rule lives. Matched on the text the person wrote by hand, lower-cased.
DECISION = re.compile(
    r"\b(from now on|going forward|always|never|remember that|no longer|instead of|i only need|keep it at"
    r"|don[’']?t\b[^.!?\n]{0,60}\bagain|we(?:[’']re| are) not)\b")
# Words that say work ended. Memory reads them in a later `done` exchange to close an earlier one still marked open.
_DONE = r"(?:merged|fixed|verified|committed|shipped|resolved|landed|passes|passing|completed?)"
FINISHED = re.compile(rf"\b{_DONE}\b", re.I)
# A finished word that is negated ("not passing", "aren't fixed"), or a word that says work stands open, cancels the match.
UNFINISHED = re.compile(rf"\b(?:not|no|never|\w+n[’']t)\W+(?:\w+\W+){{0,2}}?{_DONE}\b"
                        r"|\b(?:unmerged|unfixed|unverified|unresolved|uncommitted|failing|failed|pending)\b", re.I)
STALE_DAYS = 3  # open work this old, in a conversation that went on to finish other work, is shown as done
COMPLETE_REPLY = re.compile(r"(?:done|completed|fixed|merged|shipped|resolved|verified)[.!]?", re.I)


def finished(text: str) -> bool:
    return bool(FINISHED.search(text)) and not UNFINISHED.search(text)


def _tools(group) -> bool:
    return any(b.get("type") == "tool_use" for m in group[1:] if m.get("role") == "assistant" for b in rq.blocks(m))


def _ends_on_question(group) -> bool:
    for msg in reversed(group[1:]):
        if msg.get("role") == "assistant":
            for block in reversed(rq.blocks(msg)):
                if block.get("type") == "text" and (block.get("text") or "").strip():
                    return block["text"].rstrip(" \t\r\n*_`\"')").endswith("?")
    return False


# Text that Claude Code puts in a user message and the person did not type.
NOT_TYPED = ("[Request interrupted", "<command-", "<local-command-", "<bash-", "Caveat: The messages below")
FAILED = re.compile(
    r"\b(still (fails?|failing|broken|wrong|not working|doesn'?t work|getting)|(didn'?t|did not) work"
    r"|that'?s (wrong|incorrect|not (right|it))|try again|same (error|problem|failure)|you broke|broke it|failed again)\b")
QUESTION = re.compile(r"^\W*(what|why|how|where|which|who|when|does|do|is|are|can|could|explain|summari[sz]e|list|show|tell me|"
                      r"describe|define|git (status|log|diff)|run|print|rename|format|convert|translate|read|look up|find|open)\b")
CONTINUE = re.compile(r"^\W*((yes|yep|ok(ay)?|sure|please|thanks?)\W+)*(yes|yep|ok(ay)?|sure|go (on|ahead)|continue|proceed|do it|sounds good|thanks?|thank you|lgtm|keep going)\W*$")
FENCED = re.compile(r"```.*?(```|$)", re.S)
PASTED = re.compile(r'(?m)^[ \t]*(File "|at |\d{4}-\d\d-\d\d|\[?(INFO|WARN|ERROR|DEBUG)).*$')


def handwritten(text: str) -> str:
    """The part of a request the person wrote by hand: no fenced blocks, no pasted traces or logs, cut short."""
    return PASTED.sub("", FENCED.sub("", text))[:600].lower().strip()


def failed(text: str) -> bool:
    """True when the person says an earlier attempt went wrong. A question that mentions a failure does not count."""
    mine = handwritten(text)
    return bool(FAILED.search(mine)) and not QUESTION.match(mine)


def person_text(msg) -> str:
    """What the person typed in a user message: like `human_text`, and without text Claude Code made up."""
    return "\n".join(p for p in rq.typed_parts(msg) if p.strip() and not p.lstrip().startswith(NOT_TYPED)).strip()


def person_turns(messages) -> list:
    return [i for i, m in enumerate(messages) if isinstance(m, dict) and person_text(m)]


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:8]



def rule(group, following=None, newest=False) -> str:
    """The status the rules give one exchange. `following` is the next human message's text, if there is one."""
    typed = person_text(group[0])
    mine = handwritten(typed)
    if DECISION.search(mine) and not QUESTION.match(mine):  # "why does it always fail?" sets no rule
        return "decision"
    if following and failed(following):
        return "superseded"
    if not typed or ((CONTINUE.match(mine) or mine == "/context") and not _tools(group)):
        return "noise"
    if newest and group[-1].get("role") == "assistant":
        blocks = [b for b in rq.blocks(group[-1]) if b.get("type") not in ("thinking", "redacted_thinking")]
        if len(blocks) == 1 and blocks[0].get("type") == "text" and COMPLETE_REPLY.fullmatch((blocks[0].get("text") or "").strip()):
            return "done"
    return "open" if newest or _ends_on_question(group) else "done"


def combine(by_rule: str, by_model: str = "") -> str:
    """The status kept: the model's refinement, unless the rules made a decision or a superseded mark.
    The model never makes a decision: those come only from the owner's typed words, through the rules."""
    if by_rule in ("decision", "superseded") or by_model not in STATUSES or by_model == "decision":
        return by_rule
    return by_model


def aged(status: str, ts: float, days: float = OLD_DAYS) -> str:
    """`open` becomes `done` for an exchange older than `days`. A transcript imported late must not read as live work."""
    return "done" if status == "open" and time.time() - ts > days * 86400 else status
