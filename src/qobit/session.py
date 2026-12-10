"""What qobit remembers between runs: the last track and position, and the
queue (timeline + cursor). No Textual: the app calls these, tests call them
directly. The files are `store` JSON in DATA_DIR and belong to the account
(`account_data.ACCOUNT_FILES`)."""

from __future__ import annotations

import contextlib
import dataclasses
from dataclasses import dataclass

from . import store
from .qobuz.models import Track

PLAYER_FILE = "player_state.json"
# The whole play context (timeline + cursor), so the Playback tab shows the same
# queue after a restart. Separate from the player file: that one is rewritten
# every few seconds for the position; this one only when the queue changes.
QUEUE_FILE = "queue_state.json"


@dataclass(frozen=True)
class Session:
    """What a restart brings back. ``track`` is None when only a queue was saved."""

    timeline: list[Track]
    cursor: int
    track: Track | None = None
    position: float = 0.0
    duration: float = 0.0


def save_player(track: Track | None, position: float, duration: float) -> None:
    """The last track and where it was. Nothing is written without a track, so a
    cleared player keeps the previous session's last track."""
    if track is None:
        return
    with contextlib.suppress(Exception):
        store.save(
            PLAYER_FILE,
            {
                "track": dataclasses.asdict(track),
                "position": float(position),
                "duration": float(duration),
            },
        )


def save_queue(timeline: list[Track], cursor: int) -> None:
    with contextlib.suppress(Exception):
        store.save(
            QUEUE_FILE,
            {"timeline": [dataclasses.asdict(t) for t in timeline], "cursor": cursor},
        )


def load_queue() -> tuple[list[Track], int]:
    """The saved timeline and cursor, or ``([], -1)`` if anything is off: one bad
    row means the indexes can't be trusted."""
    data = store.load(QUEUE_FILE)
    raw = data.get("timeline")
    cursor = data.get("cursor", -1)
    if not isinstance(raw, list) or not isinstance(cursor, int):
        return [], -1
    tracks: list[Track] = []
    for item in raw:
        try:
            tracks.append(Track(**item))
        except (TypeError, ValueError):
            return [], -1
    if not -1 <= cursor < len(tracks):
        return [], -1
    return tracks, cursor


def load() -> Session | None:
    """The last session, or None if there is nothing to show."""
    data = store.load(PLAYER_FILE)
    raw = data.get("track")
    track: Track | None = None
    if isinstance(raw, dict):
        try:
            track = Track(**raw)
        except (TypeError, ValueError):
            track = None
    timeline, cursor = load_queue()
    if track is not None and not (0 <= cursor < len(timeline) and timeline[cursor].id == track.id):
        # The two files disagree (e.g. killed between saves): trust the
        # last-played track over a stale queue rather than mismatch them.
        timeline, cursor = [track], 0
    if not timeline:
        return None
    if track is None:
        return Session(timeline, cursor)
    return Session(
        timeline,
        cursor,
        track,
        float(data.get("position") or 0.0),
        float(data.get("duration") or track.duration or 0.0),
    )
