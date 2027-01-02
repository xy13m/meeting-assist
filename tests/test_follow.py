"""Waiting for new turns in a transcript another process is writing."""

import json
from pathlib import Path

import pytest

from meeting_assist import transcript
from meeting_assist.events import FinalTurn, Translation
from meeting_assist.follow import CursorError, recent_turns, wait_for_turns
from tests.conftest import T0


def turn(order: int) -> str:
    return transcript.encode(transcript.turn_record(FinalTurn(order, "A", f"turn {order}", T0, T0)))


def other(order: int) -> str:
    return transcript.encode(transcript.translation_record(Translation(order, "譯文")))


def orders(lines: list[str]) -> list[int]:
    return [json.loads(line)["turn_order"] for line in lines]


@pytest.fixture
def path(tmp_path: Path) -> Path:
    p = tmp_path / "transcript.jsonl"
    p.write_text(transcript.encode(transcript.meta_record(T0, "zh-TW", ["en"])))
    return p


class Writer:
    """Stands in for time.sleep: appends the next chunk on each call."""

    def __init__(self, path: Path, *chunks: str) -> None:
        self.path = path
        self.chunks = list(chunks)

    def __call__(self, seconds: float) -> None:
        if not self.chunks:
            raise AssertionError("still waiting after the last write")
        with self.path.open("a", encoding="utf-8") as f:
            f.write(self.chunks.pop(0))


def append(path: Path, *chunks: str) -> None:
    Writer(path, "".join(chunks))(0)


def test_returns_every_turn_after_the_cursor_without_waiting(path):
    append(path, turn(0), other(0), turn(1), turn(2))
    lines, cursor = wait_for_turns(path, 1, sleep=Writer(path))
    assert orders(lines) == [1, 2]
    assert cursor == 3


def test_waits_until_a_turn_is_written(path):
    append(path, turn(0))
    lines, cursor = wait_for_turns(path, 1, sleep=Writer(path, "", other(0), turn(1)))
    assert orders(lines) == [1]
    assert cursor == 2


def test_a_half_written_line_is_left_for_the_next_read(path):
    line = turn(0)
    lines, cursor = wait_for_turns(path, 0, sleep=Writer(path, line[:30], line[30:]))
    assert lines == [line.rstrip("\n")]
    assert cursor == 1


def test_a_cursor_past_the_end_is_an_error_not_an_endless_wait(path):
    append(path, turn(0))
    with pytest.raises(CursorError, match="1 turn"):
        wait_for_turns(path, 5, sleep=Writer(path))


def test_recent_turns_are_the_last_ones_with_a_cursor_past_them(path):
    append(path, *(turn(i) for i in range(25)))
    lines, cursor = recent_turns(path, 20)
    assert orders(lines) == list(range(5, 25))
    assert cursor == 25


def test_recent_turns_of_a_new_meeting_are_empty(path):
    assert recent_turns(path, 20) == ([], 0)
