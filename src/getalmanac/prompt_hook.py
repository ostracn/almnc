"""UserPromptSubmit hook: ask the model to sharpen the owner's prompt before doing the task."""
import json
import sys

CONTEXT = (
    "Before doing the task, apply the almanac:prompt-optimizer skill to the owner's prompt: "
    "restate the intent, the scope and any missing context in a few lines. "
    "Then carry out the task itself; never stop at the rewrite."
)
SKIP_START = ("/", "Another Claude session sent a message")
SKIP_CONTAINS = "<task-notification>"
MIN_CHARS = 300


def context_for(event):
    prompt = event.get("prompt")
    if not isinstance(prompt, str) or event.get("agent_id"):
        return None
    if len(prompt) < MIN_CHARS or prompt.startswith(SKIP_START) or SKIP_CONTAINS in prompt:
        return None
    return CONTEXT


def main():
    try:
        context = context_for(json.loads(sys.stdin.read()))
        if context:
            sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
