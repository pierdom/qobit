"""Play contexts — who is allowed to change ``QobitApp``'s timeline.

``QobitApp._timeline`` + ``_cursor`` is the one play context every widget
reads (Playback tab, NowPlayingHero, TransportBar). *Writing* it goes through a
context object, so a second owner can exist without touching the readers:

- ``LocalPlayContext`` — qobit owns the queue (the behaviour that predates
  Connect, moved here verbatim from app.py).
- ``ConnectPlayContext`` — while qobit is the **active Qobuz Connect
  renderer**, the server owns the queue: the timeline is a mirror rebuilt from
  server queue events, and playback is driven by ``connect.ConnectRenderer``.
  Local queue *edits* become ``CTRL_SRVR_QUEUE_*`` commands (phase 2): they
  return at once, and the timeline changes when the server echoes them — the
  same path an edit from the phone takes. Every timeline mutator must exist on
  both contexts.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import random
import time
from typing import TYPE_CHECKING

from ..connect import device_info
from ..connect.queue import LOOP_ALL, LOOP_OFF, LOOP_ONE, ServerQueue
from ..connect.renderer import ECHO_TIMEOUT_S, PLAYING, ConnectRenderer
from ..connect.session import ConnectSession
from ..qobuz.client import QobuzError
from ..qobuz.models import Track
from ..qobuz.sanitize import clean

if TYPE_CHECKING:
    from .app import QobitApp

# qobit's repeat setting ↔ the Connect loop mode.
_LOOP_OF = {"off": LOOP_OFF, "all": LOOP_ALL, "one": LOOP_ONE}
_REPEAT_OF = {v: k for k, v in _LOOP_OF.items()}


# _play_stream results for a track qobit won't play: a preview-only one
# ("sample") or one Qobuz refuses outright ("unavailable"). Both play
# contexts flash why and skip it.
UNPLAYABLE = ("sample", "unavailable")


def unplayable_notice(track: Track, result: str) -> str:
    """The flash for an UNPLAYABLE result."""
    if result == "sample":
        return f"Not streamable (preview only): {track.display_title}"
    return f"Not available on Qobuz: {track.display_title}"


def ahead_index(app: QobitApp, track: Track) -> int | None:
    """Where ``track`` sits in Up Next: the exact instance first (the same
    track can be queued twice), else the first with its id."""
    ahead = range(app._cursor + 1, len(app._timeline))
    idx = next((i for i in ahead if app._timeline[i] is track), None)
    if idx is None:
        idx = next((i for i in ahead if app._timeline[i].id == track.id), None)
    return idx


class LocalPlayContext:
    """qobit owns the timeline. Logic unchanged from the pre-Connect app.py."""

    def __init__(self, app: QobitApp) -> None:
        self.app = app

    async def load(self, track: Track, queue: list[Track] | None, start: float) -> None:
        app = self.app
        # Resume-in-place: a bare replay of the current track (e.g. session
        # restore) shouldn't spawn a duplicate context entry.
        if queue is None and app._cursor >= 0 and app._timeline[app._cursor].id == track.id:
            await app._do_play(track, start=start)
            return
        # Launch a new context: keep the past (history + the interrupted track),
        # then splice in the new track and its queue. The old Up Next is dropped
        # — this is a deliberate new selection, not a skip within the queue.
        past = app._timeline[: app._cursor + 1] if app._cursor >= 0 else []
        upcoming = list(queue or [])
        if app.shuffle:
            random.shuffle(upcoming)  # the chosen track still plays first
        app._timeline = [*past, track, *upcoming]
        app._cursor = len(past)
        app._trim_history()
        app.queue_version += 1
        await app._do_play(track, start=start)

    async def jump_to(self, index: int) -> None:
        app = self.app
        if not 0 <= index < len(app._timeline):
            return
        app._cursor = index
        app.queue_version += 1
        await app._do_play(app._timeline[index])

    async def advance(self, natural: bool = True) -> None:
        """The next track: at the natural end of one (``natural``), or a skip
        (next key), where repeat-one moves on too."""
        app = self.app
        nxt = app.next_index(natural)
        if nxt is not None and nxt <= app._cursor:
            # Repeat: the same track again, or back to the top of the list.
            app._cursor = nxt
            app.queue_version += 1
            await app._do_play(app._timeline[nxt])
            return
        at_end = nxt is None
        if at_end and app.radio_mode and app.now_playing is not None:
            # Timeline ran out under endless radio: refill from suggestions
            # seeded by the just-finished track (still now_playing here).
            suggestions = await app._fetch_radio(app.now_playing)
            if suggestions:
                app._timeline.extend(suggestions)
                at_end = False
        if at_end:
            return
        app._cursor += 1
        app._trim_history()
        app.queue_version += 1
        await app._do_play(app._timeline[app._cursor])

    def clear_queue(self) -> bool:
        app = self.app
        if app.up_next:
            del app._timeline[app._cursor + 1 :]
            app.queue_version += 1
        return True

    def clear_history(self) -> bool:
        app = self.app
        if app.history:
            del app._timeline[: app._cursor]
            app._cursor = 0
            app.queue_version += 1
        return True

    def queue_next(self, track: Track) -> bool:
        app = self.app
        app._timeline.insert(app._cursor + 1, track)
        app.queue_version += 1
        return True

    def shuffle_upcoming(self) -> None:
        """Put Up Next in random order (shuffle turned on)."""
        app = self.app
        if len(app.up_next) > 1:
            upcoming = app.up_next
            random.shuffle(upcoming)
            app._timeline[app._cursor + 1 :] = upcoming
            app.queue_version += 1

    def queue_last(self, track: Track) -> bool:
        app = self.app
        if app.shuffle:  # a random place in Up Next, not its end
            app._timeline.insert(random.randint(app._cursor + 1, len(app._timeline)), track)
        else:
            app._timeline.append(track)
        app.queue_version += 1
        return True

    def remove(self, track: Track) -> bool:
        """Drop a track from Up Next."""
        app = self.app
        idx = ahead_index(app, track)
        if idx is None:
            return False
        del app._timeline[idx]
        app.queue_version += 1
        return True

    def move(self, track: Track, offset: int) -> bool:
        """Swap an Up Next track with its neighbour (``offset`` -1 or 1),
        staying in Up Next."""
        app = self.app
        i = ahead_index(app, track)
        if i is None or not app._cursor < i + offset < len(app._timeline):
            return False
        tl = app._timeline
        tl[i], tl[i + offset] = tl[i + offset], tl[i]
        app.queue_version += 1
        return True

    def reset(self) -> None:
        """Empty the timeline: history, current track, Up Next (logout). Local
        only, with no Connect twin: logout leaves Connect first, and the
        server's queue is the account's, not this machine's."""
        app = self.app
        app._timeline = []
        app._cursor = -1
        app.queue_version += 1

    def replace_upcoming(self, tracks: list[Track]) -> bool:
        """Swap Up Next for ``tracks`` (song radio), keeping the current track."""
        app = self.app
        if app._cursor >= 0:
            del app._timeline[app._cursor + 1 :]
            app._timeline.extend(tracks)
        else:
            app._timeline = list(tracks)
            app._cursor = -1
        app.queue_version += 1
        return True


_AUTOPLAY_READONLY = "Autoplay suggestions can't be edited from qobit yet"


class ConnectPlayContext:
    """qobit is (or may become) the active Connect renderer.

    Implements the PlayContext methods (used while active) *and* the
    renderer's ``PlayerPort`` (how the renderer drives the real player).
    """

    def __init__(self, app: QobitApp) -> None:
        self.app = app
        self.session = ConnectSession(
            mint=app._client.create_connect_token,
            device=device_info(),
            on_message=self._on_message,
            on_status=self._on_status,
        )
        self.renderer = ConnectRenderer(self, self.session.send)
        # Aligned 1:1 with app._timeline while active: queue_item_id per row,
        # and whether the row is a server autoplay suggestion (read-only).
        self._item_ids: list[int] = []
        self._autoplay_rows: list[bool] = []
        self._tracks: dict[int, Track] = {}
        self._fetch_sem = asyncio.Semaphore(8)
        self._mirror_gen = 0
        # When a move was sent and the mirror hasn't been rebuilt since: the
        # next move waits for it, or it would be computed from the old order.
        self._move_sent: float | None = None
        # The (queue, item) autoplay was last filled for: once per track.
        self._filled_for: tuple[int, int] | None = None

    @property
    def active(self) -> bool:
        return self.renderer.active

    async def _on_message(self, m) -> None:
        await self.renderer.handle(m)

    def _on_status(self, status: str) -> None:
        if status == "offline" and self.renderer.active:
            # Socket gone while we were active: the server will re-register us
            # inactive. Fall back to local playback with the mirror kept.
            self.renderer.active = False
            self.active_changed(False)
        self.app.connect_state = "active" if self.renderer.active else status

    # ── PlayContext (used while active): edits → server commands ─────────────
    #
    # Each returns at once; the timeline updates when the server echoes the
    # change. Index math uses the mirror (app._timeline/_cursor == server play
    # order), mapped to queue_item_ids through _item_ids.

    def _ids(self, tracks: list[Track]) -> list[int]:
        """The ids to send, and the tracks remembered: the server's echo names
        them by id only, and the mirror rebuild then finds them here instead
        of asking Qobuz for each again (that took seconds on a long list, with
        the old track still shown as playing)."""
        for t in tracks:
            if str(t.id).isdigit():
                self._tracks.setdefault(int(t.id), t)
        return [int(t.id) for t in tracks]

    def _upcoming(self, include_autoplay: bool = False) -> list[int]:
        cur = self.app._cursor
        return [
            iid
            for i, (iid, auto) in enumerate(zip(self._item_ids, self._autoplay_rows, strict=True))
            if i > cur and (include_autoplay or not auto)
        ]

    async def load(self, track: Track, queue: list[Track] | None, start: float) -> None:
        app = self.app
        cur = app._cursor
        if queue is None and 0 <= cur < len(app._timeline) and app._timeline[cur].id == track.id:
            # Re-selecting the current track (e.g. resume): just play it.
            if self.renderer.state != PLAYING:
                await self.renderer.toggle_pause()
            return
        # A new selection replaces the server queue (as in the official apps);
        # the LOADED echo starts it on this renderer.
        self.renderer.queue_load(self._ids([track, *(queue or [])]), 0)

    async def jump_to(self, index: int) -> None:
        if 0 <= index < len(self._item_ids):
            await self.renderer.jump(self._item_ids[index])

    async def advance(self, natural: bool = True) -> None:
        await self.renderer.track_ended(natural)

    def set_shuffle(self, on: bool) -> None:
        self.renderer.set_shuffle(on)

    def set_repeat(self, mode: str) -> None:
        self.renderer.set_loop(_LOOP_OF[mode])

    def set_autoplay(self, on: bool) -> None:
        self.renderer.set_autoplay(on)

    def modes_changed(self) -> None:
        """The server's shuffle, repeat or autoplay changed: the transport
        shows them."""
        queue = self.renderer.queue
        self.app.connect_shuffle = queue.shuffle
        self.app.connect_repeat = _REPEAT_OF.get(self.renderer.loop, "off")
        self.app.connect_autoplay = queue.autoplay_mode
        self._maybe_fill_autoplay()

    @property
    def autoplay_count(self) -> int:
        """How many of the Up Next rows are autoplay tracks (always the last)."""
        return sum(self._autoplay_rows[self.app._cursor + 1 :])

    def _maybe_fill_autoplay(self) -> None:
        """The last queued track is playing with autoplay on and nothing
        lined up after it: load qobit's own radio suggestions as the
        autoplay tracks, as an app controlling playback would (the server
        picks none itself). Once per track; repeat keeps the queue going."""
        app, r = self.app, self.renderer
        cur = app._cursor
        if (
            not r.active
            or not r.queue.autoplay_mode
            or r.loop != LOOP_OFF
            or cur < 0
            or cur + 1 < len(app._timeline)
        ):
            return
        key = (r.queue.version.major, r.item_id)
        if key == self._filled_for:
            return
        self._filled_for = key
        seed = app._timeline[cur]
        app.run_worker(self._fill_autoplay(seed), group="connect_autoplay", exclusive=True)

    async def _fill_autoplay(self, seed: Track) -> None:
        try:
            suggestions = await self.app._fetch_radio(seed)
        except QobuzError:
            return  # a worker that raises closes the app
        if suggestions and self.renderer.active:
            self.renderer.autoplay_load(self._ids(suggestions))

    def clear_queue(self) -> bool:
        ids = self._upcoming()
        self.renderer.queue_remove(ids)
        return bool(ids)

    def clear_history(self) -> bool:
        ids = self._item_ids[: max(self.app._cursor, 0)]
        self.renderer.queue_remove(ids)
        return bool(ids)

    def queue_next(self, track: Track) -> bool:
        current = self.renderer.item_id
        self.renderer.queue_insert(self._ids([track]), current if current >= 0 else None)
        return True

    def queue_last(self, track: Track) -> bool:
        self.renderer.queue_add(self._ids([track]))
        return True

    def remove(self, track: Track) -> bool:
        """Remove an Up Next row. Mirror rows are distinct objects (see
        queue_changed), so identity finds the exact row even for duplicates."""
        app = self.app
        idx = ahead_index(app, track)
        if idx is None or idx >= len(self._item_ids):
            return False
        if self._autoplay_rows[idx]:
            app._flash_status(_AUTOPLAY_READONLY)
            return False
        self.renderer.queue_remove([self._item_ids[idx]])
        return True

    def move(self, track: Track, offset: int) -> bool:
        """Move an Up Next row one place: the server reorders, the echo
        rebuilds the mirror. ``insert_after`` names an item in the queue's own
        order, which is the play order only while the server isn't shuffling."""
        app = self.app
        sent = self._move_sent
        if sent is not None and time.monotonic() - sent < ECHO_TIMEOUT_S:
            return False  # the last move hasn't reached the mirror yet
        i = ahead_index(app, track)
        if i is None or not app._cursor < i + offset < len(self._item_ids):
            return False
        j = i + offset
        if self._autoplay_rows[i] or self._autoplay_rows[j]:
            app._flash_status(_AUTOPLAY_READONLY)
            return False
        if self.renderer.queue.shuffle:
            app._flash_status("A shuffled Connect queue can't be reordered from qobit")
            return False
        after = j if offset > 0 else j - 1  # the row it will follow
        anchor = self._item_ids[after] if after >= 0 else None
        self.renderer.queue_reorder([self._item_ids[i]], anchor)
        self._move_sent = time.monotonic()
        return True

    def replace_upcoming(self, tracks: list[Track]) -> bool:
        """Song radio (R): swap Up Next for ``tracks``, current track untouched."""
        self.renderer.queue_replace_upcoming(self._ids(tracks))
        return True

    # ── PlayerPort (driven by ConnectRenderer) ────────────────────────────────

    async def load_track(self, track_id: int, start_s: float, play: bool) -> bool:
        """Make ``track_id`` current. Returns False when it can't be played
        (unavailable, preview-only) so the renderer skips it."""
        app = self.app
        track = await self._track(track_id)
        if track is None:
            app._flash_status("Qobuz Connect: track unavailable")
            return False
        if not play:
            # Prepared, not started: shown paused at start_s; audio starts on PLAY.
            if app._player.running:
                app._player.stop()
            app.now_playing = track
            app.playback_pos = start_s
            app.playback_dur = float(track.duration or 0)
            app.is_playing = False
            app.is_paused = True
            return True
        result = await app._play_stream(track, start_s)
        if result == "ok" and not app.playback_dur:
            # mpv's duration only arrives with the next poll; the apps' progress
            # bars need it in the very first report.
            app.playback_dur = float(track.duration or 0)
        if result == "ok" and app._last_stream is not None:
            st = app._last_stream
            self.renderer.report_quality(st.format_id, round(st.sampling_rate), st.bit_depth or 16)
        if result in UNPLAYABLE:
            app._flash_status(unplayable_notice(track, result))
        # "stale": a newer load took over; not unplayable, so the renderer
        # mustn't skip past it.
        return result in ("ok", "stale")

    async def _hydrate(self, track_ids: list[int]) -> None:
        """Fetch the tracks not known yet in batches (a queue started from an
        app can hold hundreds); what a batch misses, ``_track`` asks alone."""
        missing = list(dict.fromkeys(i for i in track_ids if i not in self._tracks))
        if not missing:
            return
        try:
            found = await self.app._client.get_tracks(missing)
        except QobuzError:
            return
        for data in found:
            with contextlib.suppress(KeyError, TypeError, ValueError):
                track = Track.from_api(data)
                self._tracks.setdefault(int(track.id), track)

    async def _track(self, track_id: int) -> Track | None:
        if track_id in self._tracks:
            return self._tracks[track_id]
        async with self._fetch_sem:
            if track_id in self._tracks:
                return self._tracks[track_id]
            try:
                data = await self.app._client.get_track(str(track_id))
            except QobuzError:
                return None
            track = Track.from_api(data)
            self._tracks[track_id] = track
            return track

    def set_paused(self, paused: bool) -> None:
        self.app._player.set_paused(paused)
        self.app.is_paused = paused

    def seek(self, pos_s: float) -> None:
        self.app._player.seek_to(pos_s)

    def stop(self) -> None:
        self.app._player.stop()

    def is_running(self) -> bool:
        return self.app._player.running

    def position_s(self) -> float:
        return float(self.app.playback_pos)

    def duration_s(self) -> float:
        return float(self.app.playback_dur)

    async def queue_changed(self, queue: ServerQueue, current_item_id: int) -> None:
        """Rebuild the mirror (app._timeline/_cursor) from the server queue.
        Hydrates track ids to Tracks first so the Playback tab never shows half a
        queue; a newer rebuild started meanwhile wins (generation guard)."""
        self._mirror_gen += 1
        gen = self._mirror_gen
        order = queue.play_order()
        await self._hydrate([it.track_id for it in order])
        tracks = await asyncio.gather(*(self._track(it.track_id) for it in order))
        if gen != self._mirror_gen or not self.renderer.active:
            return
        rows = [(it, t) for it, t in zip(order, tracks, strict=True) if t is not None]
        self._item_ids = [it.item_id for it, _ in rows]
        self._autoplay_rows = [it.autoplay for it, _ in rows]
        app = self.app
        # One object per *row*: the hydration cache shares a Track per track id,
        # and "remove this row" matches by identity (the same song can be queued
        # twice).
        app._timeline = [dataclasses.replace(t) for _, t in rows]
        app._cursor = (
            self._item_ids.index(current_item_id) if current_item_id in self._item_ids else -1
        )
        self._move_sent = None
        app.queue_version += 1
        self._maybe_fill_autoplay()

    def queue_error(self, message: str) -> None:
        self.app._flash_status(f"Qobuz Connect refused the queue change: {clean(message)}")

    def active_changed(self, active: bool) -> None:
        app = self.app
        app.connect_state = "active" if active else "ready"
        if active:
            app.gapless_queue.drop()  # the server's queue, not what mpv had queued
            app._pending_resume = None
            app._flash_status("Playing via Qobuz Connect")
            return
        # Handed off (or disconnected): keep the mirrored timeline as the new
        # local one, paused where it was, so space resumes locally.
        if app.now_playing is not None:
            app._pending_resume = (app.now_playing, float(app.playback_pos))
            app.is_playing = False
            app.is_paused = True
        self._item_ids = []
        self._autoplay_rows = []
        app._flash_status("Qobuz Connect: playback moved to another device")
