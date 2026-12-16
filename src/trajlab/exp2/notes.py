"""The `notes` arm's list (ADR-0028): the closing message of every earlier attempt, word for
word, which the retry prompt holds after the arm's text and before the task.

A closing message is the last step of a trial's `agent/trajectory.json` when that step is the
agent's, its message is text that is not empty once stripped, and it has no tool calls: the last
thing the attempt told the user. It is read from Harbor's own trajectory, so the arm needs no
store and no checkpoint of any attempt. An attempt without one (it stopped on a tool call, or
left no trajectory) gets a fixed sentence in its place.

The list has one entry per attempt, 0 to k-1, in order and apart by blank lines:

    <attempt_0_closing_message>
    ...
    </attempt_0_closing_message>

A message that holds the start of such a tag is refused: the entries could no longer be told
apart. The list is never cut and an entry is never dropped.
"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from trajlab.atif.load import TrajectoryLoadError, load_trial_trajectory

NO_CLOSING_MESSAGE = "(This attempt stopped without a closing message.)"
TAG = "attempt_{}_closing_message"
DELIMITER = re.compile(r"</?attempt_")


class NotesError(ValueError):
    """A list of closing messages cannot be written as ADR-0028 defines it."""


@dataclass(frozen=True)
class Notes:
    """The list as the prompt holds it, its sha256, and the attempts without a closing message."""

    text: str
    sha256: str
    missing: tuple[int, ...]


def closing_message(trial_dir: Path) -> str | None:
    """The trial's closing message, stripped; None when its trajectory does not end with one."""
    try:
        trajectory = load_trial_trajectory(trial_dir)
    except (TrajectoryLoadError, OSError):
        return None
    if not trajectory.steps:
        return None
    last = trajectory.steps[-1]
    if last.source != "agent" or last.tool_calls or not isinstance(last.message, str):
        return None
    return last.message.strip() or None


def listed(messages: Sequence[str | None]) -> Notes:
    """The list for the attempt after `messages`, which are attempt 0's, attempt 1's, and so on;
    None is an attempt without a closing message."""
    if not messages:
        raise NotesError("a retry follows at least one attempt")
    entries = []
    for attempt_idx, message in enumerate(messages):
        if message is not None and DELIMITER.search(message):
            raise NotesError(
                f"attempt {attempt_idx}'s closing message holds the list's delimiter "
                f"({DELIMITER.pattern!r})"
            )
        tag = TAG.format(attempt_idx)
        entries.append(f"<{tag}>\n{message or NO_CLOSING_MESSAGE}\n</{tag}>")
    text = "\n\n".join(entries)
    return Notes(
        text=text,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        missing=tuple(i for i, message in enumerate(messages) if not message),
    )


def with_notes(prefix: str, notes: Notes) -> str:
    """The agent's note in the `notes` arm: the arm's prefix, a blank line, and the list."""
    return f"{prefix}\n\n{notes.text}"
