"""Play reporting: what the official players tell Qobuz about each play, so
plays count (for the artists' royalties and the account's history).

A track starting sends ``track/reportStreamingStart``. When it ends (the next
track, a stop, the queue running out) the time actually listened goes in a
queue that is sent with ``track/reportStreamingEndJson`` and kept until Qobuz
accepts it. Listening time comes from the position ticks: seeks don't count.
Both play contexts start tracks through the app's ``_begin_track``, so
Qobuz Connect playback is reported the same way. No Textual here
(``tests/test_reporting.py``)."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from .client import QobuzError
from .models import StreamUrl

# A position step longer than this is a seek (the poll ticks every 0.5 s).
MAX_STEP = 2.0
# Ended plays kept while Qobuz can't be reached; the oldest go first.
MAX_PENDING = 200
# Events per request (the web player sends at most this many).
BATCH = 50


class ReportClient(Protocol):
    async def user_id(self) -> int: ...
    async def report_streaming_start(self, events: list[dict]) -> None: ...
    async def report_streaming_end(self, events: list[dict], version: str) -> bool: ...


@dataclass
class _Play:
    track_id: int
    format_id: int
    blob: str = field(repr=False)
    length: float  # the track's, seconds (0: unknown)
    started: str  # ISO 8601, UTC
    context: str = field(default_factory=lambda: str(uuid.uuid4()))
    listened: float = 0.0
    last_pos: float | None = None


class PlayReporter:
    def __init__(
        self,
        client: ReportClient,
        spawn: Callable[[Coroutine[Any, Any, None]], object],
        version: str,
        enabled: Callable[[], bool] = lambda: True,
    ) -> None:
        self._client = client
        self._spawn = spawn  # runs a coroutine in the background (the app's worker)
        self._version = version
        self._enabled = enabled
        self._play: _Play | None = None
        self._last_started: int | None = None
        self.pending: list[dict] = []
        self._flushing = False

    def started(self, track_id: str, stream: StreamUrl, start: float = 0.0) -> None:
        """A track began playing at ``start`` seconds; ends the one before."""
        self.ended()
        if not self._enabled() or not str(track_id).isdigit():
            return
        tid = int(track_id)
        self._play = _Play(
            track_id=tid,
            format_id=stream.format_id,
            blob=stream.blob,
            length=stream.duration,
            started=datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            last_pos=start,
        )
        # Once per track, like the web player (repeat-one doesn't re-announce it).
        if tid != self._last_started:
            self._last_started = tid
            self._spawn(self._send_start(tid, stream.format_id))

    def tick(self, pos: float) -> None:
        """The playing position moved to ``pos``: count it if it was played."""
        play = self._play
        if play is None:
            return
        if play.last_pos is not None and 0 < pos - play.last_pos <= MAX_STEP:
            play.listened += pos - play.last_pos
        play.last_pos = pos

    def ended(self, send: bool = True) -> None:
        """The playing track stopped (any reason): queue its play and send
        it (``send=False``: the caller awaits ``flush`` itself)."""
        play, self._play = self._play, None
        if play is None:
            return
        listened = int(min(play.listened, play.length) if play.length else play.listened)
        if listened <= 0 or not play.blob:
            return  # the official players don't report these either
        self.pending.append(
            {
                "blob": play.blob,
                "track_context_uuid": play.context,
                "start_stream": play.started,
                "online": True,
                "local": False,
                "duration": listened,
            }
        )
        del self.pending[:-MAX_PENDING]
        if send:
            self._spawn(self.flush())

    async def flush(self) -> None:
        """Send the ended plays; what Qobuz doesn't take is kept for next time."""
        if self._flushing:
            return
        self._flushing = True
        try:
            while self.pending:
                batch = self.pending[:BATCH]
                try:
                    taken = await self._client.report_streaming_end(batch, self._version)
                except QobuzError:
                    return
                if not taken:
                    return
                # Only what was sent: ended() may have added more meanwhile.
                self.pending = [e for e in self.pending if e not in batch]
        finally:
            self._flushing = False

    def reset(self) -> None:
        """Logout: nothing of the old account is sent later."""
        self._play = None
        self._last_started = None
        self.pending.clear()

    async def _send_start(self, track_id: int, format_id: int) -> None:
        try:
            user = await self._client.user_id()
            await self._client.report_streaming_start(
                [
                    {
                        "track_id": track_id,
                        "date": int(time.time()),
                        "user_id": user,
                        "format_id": format_id,
                    }
                ]
            )
        except (QobuzError, KeyError, ValueError, TypeError):
            pass  # a worker that raises closes the app; a lost start is harmless
