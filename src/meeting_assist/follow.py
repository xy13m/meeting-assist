"""Wait for new turns in a transcript that `listen` is still writing.

For agents that cannot be woken by a background process: they run
`wait-turns`, which exits as soon as there is something to answer, and run
it again with the cursor it printed. The cursor is the number of turns
already seen, so turns written between two runs are not lost.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

POLL_SECONDS = 0.3


class CursorError(Exception):
    """The cursor is past the end, so it belongs to another transcript."""


def _turn_lines(path: Path) -> list[str]:
    # The last piece is either empty or a line still being written.
    complete = path.read_text(encoding="utf-8", errors="replace").split("\n")[:-1]
    return [line for line in complete if line.strip() and json.loads(line).get("type") == "turn"]


def recent_turns(path: Path, limit: int) -> tuple[list[str], int]:
    """The last `limit` turn lines and the cursor that follows them."""
    lines = _turn_lines(path)
    return lines[-limit:], len(lines)


def wait_for_turns(
    path: Path, after: int, sleep: Callable[[float], None] = time.sleep
) -> tuple[list[str], int]:
    """Block until there are more than `after` turns; return the new ones."""
    lines = _turn_lines(path)
    if after > len(lines):
        raise CursorError(f"the transcript has only {len(lines)} turn(s)")
    size = path.stat().st_size
    while len(lines) <= after:
        sleep(POLL_SECONDS)
        if (now := path.stat().st_size) != size:
            size = now
            lines = _turn_lines(path)
    return lines[after:], len(lines)
