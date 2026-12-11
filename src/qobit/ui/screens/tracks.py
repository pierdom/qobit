"""Favourite Tracks: a list, played from the chosen track to the end."""

from __future__ import annotations

from textual import events, on, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.content import Content
from textual.widget import Widget
from textual.widgets import Label, ListItem, ListView

from ...qobuz.models import Track
from .._now_playing import (
    GUTTER_ICON,
    NowPlayingRowMixin,
    NowPlayingViewMixin,
    meta_indent,
    playing_content,
)
from .._utils import focus_later, qapp, set_own_class, status_line
from ..widgets.lists import TrackListView
from .library_tab import LibraryTab, Sort
from .search import ICON_TRACK


class FavTrackRow(NowPlayingRowMixin, ListItem):
    DEFAULT_CSS = """
    FavTrackRow { height: 2; padding: 0 0 0 1; }
    FavTrackRow Label { width: 1fr; }
    FavTrackRow .row-title { text-style: bold; }
    FavTrackRow .row-meta { color: $qobit-muted; }
    """

    def __init__(self, track: Track) -> None:
        super().__init__()
        self.track = track

    def _primary(self) -> Content:
        t = self.track
        text = f"{t.artist} — {t.display_title}"
        return playing_content(ICON_TRACK, text, self._is_playing, self._is_paused)

    def compose(self) -> ComposeResult:
        t = self.track
        yield Label(self._primary(), classes="row-title")
        yield Label(
            f"{meta_indent(GUTTER_ICON)}{t.album}  ·  {t.duration_str}",
            classes="row-meta",
            markup=False,
        )


class TracksView(NowPlayingViewMixin, LibraryTab[Track]):
    KIND = "tracks"
    TITLE = "Favourite Tracks"
    SORTS = [
        Sort("Date Added", lambda t: t.favorited_at or 0, newest_first=True),
        Sort("Artist", lambda t: t.artist.lower()),
        Sort("Title", lambda t: t.title.lower()),
        Sort("Album", lambda t: t.album.lower()),
    ]
    FILTER_DELAY = 0.18  # a filter rebuilds the list

    DEFAULT_CSS = """
    TracksView {
        height: 1fr;
        layout: vertical;
    }
    TracksView #tracks-container {
        height: 1fr;
        layout: vertical;
        border: round $accent 40%;
        border-title-color: $qobit-muted;
        border-title-style: bold;
        border-subtitle-color: $qobit-muted;
        border-subtitle-align: right;
        margin: 0;
    }
    TracksView #tracks-container.-focused {
        border: round $accent;
        border-title-color: $qobit-accent-text;
        border-subtitle-color: $qobit-accent-text;
    }
    TracksView ListView {
        height: 1fr;
        border: none;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="tracks-container"):
            yield TrackListView(id="fav-tracks")

    def on_mount(self) -> None:  # LibraryTab.on_mount runs too (Textual calls each)
        self._wire_now_playing(FavTrackRow, "#fav-tracks")

    def activate(self) -> None:
        super().activate()
        self._resume_follow()

    def on_descendant_focus(self, _: events.DescendantFocus) -> None:
        set_own_class(self._panel(), True, "-focused")

    def on_descendant_blur(self, _: events.DescendantBlur) -> None:
        set_own_class(self._panel(), False, "-focused")

    def _list(self) -> TrackListView:
        return self.query_one("#fav-tracks", TrackListView)

    def _panel(self) -> Widget:
        return self.query_one("#tracks-container", Vertical)

    def _focus(self) -> None:
        self._list().focus()

    async def _fetch(self) -> list[Track]:
        return await qapp(self).library.ensure_tracks()

    def _cached(self) -> list[Track] | None:
        return qapp(self).library.tracks

    def _matches(self, item: Track, query: str) -> bool:
        return (
            query in item.title.lower()
            or query in item.artist.lower()
            or query in item.album.lower()
        )

    def _selected_id(self) -> str | None:
        row = self._list().highlighted_child
        return row.track.id if isinstance(row, FavTrackRow) else None

    async def _show_status(self, text: str, error: bool = False) -> None:
        await self._list().append(ListItem(status_line(text, error=error)))

    def _subtitle(self) -> str:
        """With the matches counted, and where the playing track is (`p`)."""
        subtitle = super()._subtitle()
        if self._filter_active:
            return subtitle
        if self._filter_query:
            return f"{subtitle}  ·  {len(self._filtered())}"
        if (pos := self.playing_position()) is not None:
            return f"▶ {pos}  ·  {subtitle}"
        return subtitle

    def _np_changed(self) -> None:
        self._update_subtitle()

    def _redraw(self) -> None:
        self._stop_filter_timer()
        self._render_version += 1
        self._mount_rows(self._filtered(), self._render_version)

    def _apply_filter(self) -> None:
        self._redraw()

    @work
    async def _mount_rows(self, tracks: list[Track], version: int) -> None:
        if version != self._render_version:
            return
        lv = self._list()
        # Only re-grab focus if this list already had it and is on-screen —
        # otherwise a rebuild triggered by favouriting a track from another tab
        # (e.g. f on the Queue hero) would yank focus onto this off-screen list.
        # Tab-entry focus is handled by activate().
        keep_focus = self.display and self.app.focused is lv
        await lv.clear()
        if version != self._render_version:
            return
        if not tracks:
            await self._show_status(
                "No matches." if self._filter_query else "No favourite tracks yet."
            )
            return
        # Mounts the first page; the rest follows as the cursor nears it.
        rows = [FavTrackRow(t) for t in tracks]
        self._apply_now_playing(rows)
        await lv.set_rows(rows)
        self._place_initial_cursor(lv)
        if (keep := self._reselect) is not None:
            self._reselect = None
            await lv.select_where(lambda r: isinstance(r, FavTrackRow) and r.track.id == keep)
        self._update_subtitle()  # the playing track's place in this order
        if keep_focus:
            focus_later(self, lv.focus)

    def favorite_changed(self, track_id: str, is_fav: bool) -> None:
        """Keep the favourites list in sync when a track is (un)favourited from
        anywhere — e.g. pressing `f` in the Queue or an album view."""
        if not self._loaded:
            return  # the first load will read the up-to-date app cache
        self.call_after_refresh(self._update_subtitle)  # the count changes
        app = qapp(self)
        if is_fav:
            if not any(t.id == track_id for t in self._items):
                self._items = list(app.library.tracks or [])
                self._redraw()
        elif any(t.id == track_id for t in self._items):
            # Surgical removal preserves scroll/selection when unfavouriting here.
            self._items = [t for t in self._items if t.id != track_id]
            lv = self._list()
            for row in lv.rows:
                if isinstance(row, FavTrackRow) and row.track.id == track_id:
                    lv.remove_row(row)
                    break

    @on(ListView.Selected, "#fav-tracks")
    def _on_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, FavTrackRow):
            app = qapp(self)
            lv = self._list()
            rows = [r for r in lv.rows if isinstance(r, FavTrackRow)]  # incl. not yet mounted
            idx = rows.index(event.item)
            queue = [r.track for r in rows[idx + 1 :]]
            app.play_track(event.item.track, queue=queue)
            focus_later(self, lv.focus)
