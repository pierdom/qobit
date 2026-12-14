from __future__ import annotations

import asyncio
import contextlib
from collections import defaultdict, deque
from typing import TYPE_CHECKING

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal
from textual.css.query import NoMatches
from textual.events import Resize
from textual.geometry import Size
from textual.widget import Widget
from textual.widgets import ListItem, ListView

from ...qobuz.models import Track
from .._utils import focus_later, qapp, readout, status_line
from ..widgets.lists import TrackListView
from ..widgets.lyrics import LyricsView
from .now_playing import NowPlayingHero
from .timeline import SectionHeader, TimelineRow, total_time

if TYPE_CHECKING:
    from ..app import QobitApp


# Up Next rows mounted past the playing one; the rest mount as the cursor or
# the scroll nears them (see QueueView._reconcile).
_UP_NEXT_PAGE = 60


class QueueView(Widget):
    BINDINGS = [
        Binding("c", "clear_queue", "Clear queue", show=True),
        Binding("X", "clear_history", "Clear history", show=True),
        # One footer entry for the pair.
        Binding("shift+up", "move(-1)", "Move", key_display="shift+↑↓"),
        Binding("shift+down", "move(1)", "Move down", show=False),
    ]

    # Below this width the right pane is dropped and the list goes full-width.
    _NARROW_BELOW: int = 100
    # The right pane holds the hero and the lyrics. From _SIDE_MIN_W columns
    # they sit side by side; else from _STACK_MIN_H rows, one above the other;
    # else only one shows and `l` swaps them. Measured on this view, never on
    # the terminal: the chrome around it differs per screen.
    _SIDE_MIN_W: int = 140
    _STACK_MIN_H: int = 26

    DEFAULT_CSS = """
    QueueView { height: 1fr; layout: vertical; }
    QueueView #queue-body { height: 1fr; layout: horizontal; }
    QueueView #queue-list {
        width: 3fr;
        margin-right: 1;
        border-subtitle-align: right;
    }
    /* The right pane: the hero and the lyrics (see _relayout for which show).
       One above the other by default, side by side when -side. */
    QueueView #side { width: 2fr; height: 1fr; layout: vertical; }
    /* Two columns: list 60%, right pane 40%. Three: sized in cells by
       _proportion (list 40 / hero 30 / lyrics 30, the hero growing with width). */
    QueueView.-side #queue-list { width: 4fr; }
    QueueView.-side #side { width: 6fr; layout: horizontal; }
    QueueView.-side #now-hero { width: 1fr; min-width: 38; }
    QueueView.-side #lyrics-panel { width: 1fr; }
    QueueView #lyrics-panel { width: 1fr; height: 1fr; display: none; }
    QueueView.-lyrics #lyrics-panel { display: block; }
    QueueView.-hero-off #now-hero { display: none; }
    QueueView.-side #now-hero { margin-right: 1; }
    /* Narrow terminals: the list takes the full width. */
    QueueView.-narrow #side { display: none; }
    QueueView.-narrow #queue-list { width: 1fr; margin-right: 0; }
    """

    _render_version: int = 0
    _refresh_lock: asyncio.Lock | None = None
    _empty_item: ListItem | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="queue-body"):
            yield TrackListView(id="queue-list", classes="panel")
            with Container(id="side"):
                yield NowPlayingHero(id="now-hero")
                yield LyricsView(id="lyrics-panel")

    def on_mount(self) -> None:
        self.query_one("#queue-list", ListView).border_title = readout("Queue")
        app = qapp(self)
        self.watch(app, "queue_version", self._on_queue_changed, init=True)
        self.watch(app, "lyrics_panel", lambda _: self._relayout(), init=False)
        self.watch(app, "lyrics_enabled", lambda _: self._relayout(), init=False)
        self.watch(app, "now_playing", self._on_now_playing_changed, init=False)
        self.watch(app, "is_paused", self._on_paused_changed, init=False)

    def _relayout(self, size: Size | None = None) -> None:
        """Which of the hero and the lyrics show, and how (see _SIDE_MIN_W)."""
        app = qapp(self)
        width, height = size or self.size
        narrow = width < self._NARROW_BELOW
        on = app.lyrics_enabled
        side = on and not narrow and width >= self._SIDE_MIN_W
        stack = on and not narrow and not side and height >= self._STACK_MIN_H
        swapped = on and not narrow and not side and not stack and app.lyrics_panel
        self.set_class(narrow, "-narrow")
        self.set_class(side, "-side")
        self.set_class(stack, "-stack")
        self.set_class(side or stack or swapped, "-lyrics")  # the lyrics show
        self.set_class(swapped, "-hero-off")  # ... instead of the hero
        # Where they take turns, each says which key brings the other.
        turns = on and not narrow and not side and not stack
        self.query_one("#now-hero").border_subtitle = "l  lyrics" if turns else ""
        panel = self.query_one("#lyrics-panel", LyricsView)
        panel.hint = "l  now playing" if turns else ""
        panel.refresh_subtitle()
        focused = self.app.focused
        if swapped and focused is not None and focused.id == "now-hero":
            self.query_one("#queue-list", ListView).focus()  # the hero just went
        self.call_after_refresh(self._proportion)  # the cell widths follow -side

    def lyrics_swap(self) -> bool:
        """Whether the hero and the lyrics take turns here (`l` swaps them):
        there is room for the right pane but not for both."""
        on = qapp(self).lyrics_enabled
        return on and not any(self.has_class(c) for c in ("-narrow", "-side", "-stack"))

    def on_resize(self, event: Resize) -> None:
        self._relayout(event.size)
        self.call_after_refresh(self._proportion)

    def _proportion(self) -> None:
        """Side by side, the three panes are sized in cells from the width.
        Near _SIDE_MIN_W: list 40%, hero 30%, lyrics 30%. Wider, the list
        shrinks (its rows are short) and the hero takes it, up to 30/40/30
        at 200 columns; the lyrics stay at 30% (long lines read worse)."""
        lst = self.query_one("#queue-list")
        hero = self.query_one("#now-hero")
        panel = self.query_one("#lyrics-panel")
        if not self.has_class("-side"):
            lst.styles.width = hero.styles.width = panel.styles.width = None
            return
        room = self.query_one("#queue-body").size.width - 2  # two gaps
        t = min(1.0, max(0.0, (room + 2 - self._SIDE_MIN_W) / 60))
        widths = {lst: round(room * (0.40 - 0.10 * t)), panel: round(room * 0.30)}
        widths[hero] = max(38, room - widths[lst] - widths[panel])
        for w, cells in widths.items():
            if w.styles.width is None or w.styles.width.value != cells:
                w.styles.width = cells

    def activate(self) -> None:
        """Called by QobitApp when this tab becomes active: first load, focus."""
        focus_later(self, self.query_one("#queue-list", ListView).focus)

    def _on_queue_changed(self, _: int) -> None:
        self._render_version += 1
        self._refresh_list(self._render_version)

    def _on_now_playing_changed(self, _: object) -> None:
        self._render_version += 1
        self._refresh_list(self._render_version)

    def _on_paused_changed(self, paused: bool) -> None:
        # Flip the now-playing row's ▶/⏸ icon in place (no list re-render).
        for row in self.query(TimelineRow):
            if row.role == "now":
                row.set_paused(paused)

    def _up_next_row(self) -> TimelineRow | None:
        row = self.query_one("#queue-list", ListView).highlighted_child
        return row if isinstance(row, TimelineRow) and row.role == "next" else None

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "move":
            return self._up_next_row() is not None  # only Up Next can be reordered
        return True

    @on(ListView.Highlighted, "#queue-list")
    def _on_highlighted(self, _: ListView.Highlighted) -> None:
        self.refresh_bindings()  # Move up/down come and go with the row

    def action_move(self, offset: int) -> None:
        """Move the highlighted Up Next track one place. The cursor stays on
        it: the reconcile keeps the row the cursor holds, wherever it goes."""
        if row := self._up_next_row():
            qapp(self).move_in_queue(row.track, offset)

    def action_clear_queue(self) -> None:
        app = qapp(self)
        app.clear_queue()

    def action_clear_history(self) -> None:
        app = qapp(self)
        app.clear_history()

    @work
    async def _refresh_list(self, version: int) -> None:
        # One reconcile at a time: each reads the list as the previous one left
        # it. A request overtaken by a newer one (bursts of queue_version
        # bumps) skips straight to the newest.
        if self._refresh_lock is None:
            self._refresh_lock = asyncio.Lock()
        async with self._refresh_lock:
            if version != self._render_version:
                return
            app = qapp(self)
            # The list doesn't wait for the favourites: fetching a whole
            # library kept the queue blank for seconds at startup. Rows show
            # no hearts until they arrive, then one more reconcile adds them.
            fav_ids = app.library.track_ids
            if fav_ids is None:
                self._hearts_when_loaded()
            # Gone mid-way: logout rebuilds every view (App.recompose) while
            # a reconcile, started by the favourites arriving, may be running.
            with contextlib.suppress(NoMatches):
                await self._reconcile(app, fav_ids or set())

    @work(exclusive=True, group="_hearts_when_loaded")
    async def _hearts_when_loaded(self) -> None:
        app = qapp(self)
        await app.library.ensure_track_ids()
        # Not loaded (the fetch failed): no retry loop; the next change retries.
        if app.library.track_ids is not None and self.is_attached:
            self._on_queue_changed(app.queue_version)

    async def _reconcile(self, app: QobitApp, fav_ids: set[str]) -> None:
        """Bring the list in line with the timeline without clearing it.

        Rows are matched to tracks (by track id, in order, so repeats work),
        reconfigured in place and moved only when out of order; only tracks
        that are new get mounted and only rows that left get removed. When a
        track ends, that is one row moving and three rows changing role,
        instead of the whole list being remounted (which flickered and reset
        the scroll position)."""
        lv = self.query_one("#queue-list", ListView)
        # The "now" row comes from the cursor, like history and Up Next, not
        # from app.now_playing: advance/jump move the cursor at once, but
        # now_playing changes only once the stream URL resolves. Reading it
        # in between showed the old track twice and the next one missing, then
        # moved the rows back a moment later.
        now_playing = app.current_track or app.now_playing
        history = app.history  # a fresh list each time
        # Under Qobuz Connect the last Up Next tracks may be autoplay
        # suggestions: they get their own rule.
        upcoming = app.up_next
        split = len(upcoming) - min(app.autoplay_count, len(upcoming))
        queue, autoplay = upcoming[:split], upcoming[split:]

        # Where the user was: a row other than the playing one keeps the cursor
        # (a track ending shouldn't lose your place in Up Next); on the playing
        # row, or nowhere, it follows playback.
        held = lv.highlighted_child
        follow = not isinstance(held, TimelineRow) or held.role == "now"
        first_render = not any(isinstance(c, TimelineRow) for c in lv.children)

        pool: defaultdict[str, deque[TimelineRow]] = defaultdict(deque)
        headers: dict[str, SectionHeader] = {}
        for child in lv.children:
            if isinstance(child, TimelineRow):
                pool[str(child.track.id)].append(child)
            elif isinstance(child, SectionHeader):
                headers[child.section] = child

        def row_for(t: Track) -> TimelineRow:
            rows = pool.get(str(t.id))
            row = rows.popleft() if rows else TimelineRow(t)
            row.track = t  # Connect mirrors rebuild Track objects: keep the newest
            return row

        desired: list[ListItem] = []
        ti = 0  # timeline index: history, then now, then Up Next, in order
        now_row: TimelineRow | None = None
        if history:
            header = headers.get("Recently Played") or SectionHeader("Recently Played")
            header.set_count(len(history), spaced=False, total=total_time(history))
            desired.append(header)
            for t in history:
                row = row_for(t)
                row.configure("history", timeline_index=ti, favorite=str(t.id) in fav_ids)
                desired.append(row)
                ti += 1
        if now_playing:
            now_row = row_for(now_playing)
            now_row.configure(
                "now",
                timeline_index=ti,
                favorite=str(now_playing.id) in fav_ids,
                paused=app.is_paused,
            )
            desired.append(now_row)
            ti += 1
        if queue:
            header = headers.get("Up Next") or SectionHeader("Up Next")
            header.set_count(
                len(queue), spaced=bool(history or now_playing), total=total_time(queue)
            )
            desired.append(header)
            for n, t in enumerate(queue, 1):
                row = row_for(t)
                row.configure("next", timeline_index=ti, number=n, favorite=str(t.id) in fav_ids)
                desired.append(row)
                ti += 1
        if autoplay:
            header = headers.get("Autoplay") or SectionHeader("Autoplay")
            header.set_count(
                len(autoplay),
                spaced=bool(history or now_playing or queue),
                total=total_time(autoplay),
            )
            desired.append(header)
            for n, t in enumerate(autoplay, len(queue) + 1):
                row = row_for(t)
                row.configure("next", timeline_index=ti, number=n, favorite=str(t.id) in fav_ids)
                desired.append(row)
                ti += 1
        if not desired:
            if self._empty_item is None or not self._empty_item.is_attached:
                self._empty_item = ListItem(
                    status_line("Queue is empty. Pick a track anywhere and press Enter.")
                )
            desired.append(self._empty_item)

        # Mount through the playing row and a page of Up Next; the rest waits
        # in the list's backlog (PagedListView) until the cursor or the
        # scroll gets near it. Every mounted row costs on each cursor move
        # and repaint (Textual maps them all), and a long playlist put
        # hundreds in Up Next. Never fewer than are mounted already (rows the
        # user scrolled to stay), and always through the row the cursor holds.
        limit = max(
            _UP_NEXT_PAGE + (desired.index(now_row) if now_row else 0),
            len(lv.children),
            desired.index(held) + 1 if held in desired else 0,
        )
        lv._backlog = desired[limit:]  # type: ignore[attr-defined]
        await self._apply(lv, desired[:limit])

        # Where you are in the timeline (the section rules carry counts and times).
        position = app.queue_position
        lv.border_subtitle = f"{position[0]} of {position[1]}" if now_playing and position else ""

        target = now_row if follow or held not in desired else held
        self._place_cursor(lv, target, center=first_render)

    @staticmethod
    async def _apply(lv: ListView, desired: list[ListItem]) -> None:
        """Make ``lv``'s children exactly ``desired``: walk it in order, moving
        rows already mounted, mounting runs of new ones in one call, and
        removing what's left over at the end (so nothing disappears before
        its replacement is in place)."""
        current = list(lv.children)
        mounted = {id(w) for w in current}
        k = 0
        while k < len(desired):
            w = desired[k]
            if k < len(current) and current[k] is w:
                k += 1
                continue
            if id(w) in mounted:
                lv.move_child(w, before=current[k])
                current.remove(w)
                current.insert(k, w)
                k += 1
                continue
            run = []
            j = k
            while j < len(desired) and id(desired[j]) not in mounted:
                run.append(desired[j])
                j += 1
            if k < len(current):
                await lv.mount(*run, before=current[k])
            else:
                await lv.mount(*run)
            current[k:k] = run
            mounted.update(id(w) for w in run)
            k = j
        if stale := current[len(desired) :]:
            await lv.remove_children(stale)

    def _place_cursor(self, lv: ListView, target: ListItem | None, center: bool) -> None:
        # Rows moved under a numeric index: drop any highlight left on the
        # wrong row, then point the index at the target (re-set even when the
        # number is unchanged, so the right row gets highlighted).
        for child in lv.children:
            if isinstance(child, ListItem) and child is not target:
                child.highlighted = False
        if target is None or target not in lv.children:
            return
        idx = list(lv.children).index(target)
        if lv.index == idx:
            lv.index = None
        lv.index = idx
        if center:  # first fill: put the playing track mid-list
            self.call_after_refresh(lambda: lv.scroll_to_widget(target, animate=False, center=True))

    @on(ListView.Selected, "#queue-list")
    def _on_queue_selected(self, event: ListView.Selected) -> None:
        # Every track row carries its timeline index; selecting any of them —
        # history, now-playing, or up-next — just moves the cursor there. Jumping
        # back resumes the line (the tracks in between return to Up Next);
        # jumping forward leaves the skipped-over tracks under Recently Played.
        app = qapp(self)
        index = getattr(event.item, "timeline_index", None)
        if index is not None:
            app.jump_to(index)
        focus_later(self, event.list_view.focus)
