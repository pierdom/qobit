from __future__ import annotations

from typing import Any

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.timer import Timer
from textual.widget import Widget

from ...qobuz.models import Playlist
from .._filter import TypeToFilter, filter_prompt
from .._utils import focus_later, qapp, readout, status_line
from ..widgets.grid import LIBRARY_TILE_MIN_W
from .cards import PlaylistCard, PlaylistGrid

_SORT_OPTIONS: list[tuple[str, str]] = [
    ("updated_at", "Updated"),
    ("created_at", "Created"),
    ("name", "Name"),
    ("owner", "Owner"),
]
_SORT_KEYS = [k for k, _ in _SORT_OPTIONS]


class PlaylistsView(TypeToFilter, Widget):
    BINDINGS = [
        Binding("s", "cycle_sort", "Sort"),
        Binding("r", "toggle_reverse", "Rev"),
        Binding("/", "start_filter", "Filter"),
    ]

    DEFAULT_CSS = """
    PlaylistsView {
        height: 1fr;
        layout: vertical;
    }
    PlaylistsView #playlists-grid-view { height: 1fr; }
    PlaylistsView PlaylistGrid {
        height: 1fr;
        grid-rows: 5;  /* GRID_CARD_IMG_H */
        border: round $accent 40%;
        border-title-color: $qobit-muted;
        border-title-style: bold;
        border-subtitle-color: $qobit-muted;
        border-subtitle-align: right;
        padding: 0 1 0 1;
    }
    PlaylistsView PlaylistGrid:focus {
        border: round $accent;
        border-title-color: $qobit-accent-text;
        border-subtitle-color: $qobit-accent-text;
    }
    """

    _loaded: bool = False
    _reselect: str | None = None  # playlist id to put the cursor back on
    _sort_key: str = "updated_at"
    _sort_reverse: bool = True
    _render_version: int = 0
    _filter_timer: Timer | None = None
    _playlists: list[Playlist]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._playlists = []

    def compose(self) -> ComposeResult:
        with Vertical(id="playlists-grid-view"):
            yield PlaylistGrid(id="user-playlists-grid", tile_min_width=LIBRARY_TILE_MIN_W)

    def on_mount(self) -> None:
        grid = self.query_one("#user-playlists-grid", PlaylistGrid)
        grid.border_title = readout("Playlists")
        self._update_subtitle()

    def activate(self) -> None:
        """Called by QobitApp when this tab becomes active: first load, focus."""
        if not self._loaded:
            self._loaded = True
            self._load()
        focus_later(self, self.query_one("#user-playlists-grid", PlaylistGrid).focus)

    # ── filter ───────────────────────────────────────────────────────────────

    def can_navigate_back(self) -> bool:
        return self._filter_active or bool(self._filter_query)

    def action_navigate_back(self) -> bool:
        if self._filter_active or self._filter_query:
            self._filter_active = False
            self._filter_query = ""
            self._update_subtitle()
            self._render_grid()
            return True
        return False

    def _schedule_filter(self) -> None:
        if self._filter_timer is not None:
            self._filter_timer.stop()
        self._filter_timer = self.set_timer(0.15, self._render_grid)

    # ── sort ─────────────────────────────────────────────────────────────────

    def action_cycle_sort(self) -> None:
        if self._filter_active:
            return
        idx = (_SORT_KEYS.index(self._sort_key) + 1) % len(_SORT_KEYS)
        self._sort_key = _SORT_KEYS[idx]
        self._sort_reverse = self._sort_key in ("updated_at", "created_at")
        self._apply_sort()

    def action_toggle_reverse(self) -> None:
        if self._filter_active:
            return
        self._sort_reverse = not self._sort_reverse
        self._apply_sort()

    def _update_subtitle(self) -> None:
        grid = self.query_one("#user-playlists-grid", PlaylistGrid)
        total = len(self._playlists)
        if self._filter_active:
            grid.border_subtitle = filter_prompt(self._filter_query)
        elif self._filter_query:
            grid.border_subtitle = f"⌕ {self._filter_query}"
        else:
            arrow = "↓" if self._sort_reverse else "↑"
            label = dict(_SORT_OPTIONS)[self._sort_key]
            grid.border_subtitle = f"{arrow} {label}  ·  {total}"

    def _apply_sort(self) -> None:
        self._update_subtitle()
        self._render_grid()

    # ── data ─────────────────────────────────────────────────────────────────

    def _sorted_playlists(self) -> list[Playlist]:
        def key(p: Playlist) -> Any:
            if self._sort_key == "updated_at":
                return p.updated_at or p.created_at or 0
            if self._sort_key == "created_at":
                return p.created_at or 0
            if self._sort_key == "name":
                return p.name.lower()
            if self._sort_key == "owner":
                return p.owner.lower()
            return 0

        return sorted(self._playlists, key=key, reverse=self._sort_reverse)

    def _filtered_playlists(self) -> list[Playlist]:
        playlists = self._sorted_playlists()
        if not self._filter_query:
            return playlists
        q = self._filter_query.lower()
        return [p for p in playlists if q in p.name.lower() or q in p.owner.lower()]

    def _render_grid(self) -> None:
        self._render_version += 1
        self._mount_cards(self._filtered_playlists(), self._render_version)

    @work
    async def _mount_cards(self, playlists: list[Playlist], version: int) -> None:
        if version != self._render_version:
            return
        grid = self.query_one("#user-playlists-grid", PlaylistGrid)
        await grid.clear_cards()
        if version != self._render_version:
            return
        if not playlists:
            msg = "No matches." if self._filter_query else "No playlists yet."
            await grid.mount(status_line(msg))
            return
        await grid.set_cards([PlaylistCard(p) for p in playlists])
        grid.select_first()
        if (keep := self._reselect) is not None:
            self._reselect = None
            await grid.select_where(lambda c: isinstance(c, PlaylistCard) and c.playlist.id == keep)

    @work
    async def _load(self) -> None:
        app = qapp(self)
        grid = self.query_one("#user-playlists-grid", PlaylistGrid)
        grid.border_subtitle = "loading…"
        try:
            self._playlists = list(await app.library.ensure_playlists())
        except Exception as e:
            grid.border_subtitle = ""
            await grid.mount(status_line(str(e), error=True))
            return
        self._update_subtitle()
        self._render_grid()

    def library_changed(self) -> None:
        """A background refresh brought different playlists: redraw, the
        cursor on the playlist it was on."""
        app = qapp(self)
        if not self._loaded or app.library.playlists is None:
            return
        card = self.query_one("#user-playlists-grid", PlaylistGrid).selected_card()
        self._reselect = card.playlist.id if isinstance(card, PlaylistCard) else None
        self._playlists = list(app.library.playlists)
        self._update_subtitle()
        self._render_grid()

    # ── navigation ───────────────────────────────────────────────────────────

    @on(PlaylistCard.Selected)
    def _on_playlist_selected(self, event: PlaylistCard.Selected) -> None:
        from .playlist_detail import PlaylistScreen

        self.app.push_screen(PlaylistScreen(event.playlist.id))
