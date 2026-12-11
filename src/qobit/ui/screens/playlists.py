"""Playlists: the user's playlists as a grid; one opens as a page."""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical

from ...qobuz.models import Playlist
from .._utils import qapp
from ..widgets.grid import LIBRARY_TILE_MIN_W, CardGrid, GridCard
from .cards import PlaylistCard, PlaylistGrid
from .library_tab import GridTab, Sort


class PlaylistsView(GridTab[Playlist]):
    KIND = "playlists"
    TITLE = "Playlists"
    EMPTY = "No playlists yet."
    SORTS = [
        Sort("Updated", lambda p: p.updated_at or p.created_at or 0, newest_first=True),
        Sort("Created", lambda p: p.created_at or 0, newest_first=True),
        Sort("Name", lambda p: p.name.lower()),
        Sort("Owner", lambda p: p.owner.lower()),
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

    def compose(self) -> ComposeResult:
        with Vertical(id="playlists-grid-view"):
            yield PlaylistGrid(id="user-playlists-grid", tile_min_width=LIBRARY_TILE_MIN_W)

    def _grid(self) -> CardGrid:
        return self.query_one("#user-playlists-grid", PlaylistGrid)

    async def _fetch(self) -> list[Playlist]:
        return await qapp(self).library.ensure_playlists()

    def _cached(self) -> list[Playlist] | None:
        return qapp(self).library.playlists

    def _card(self, item: Playlist) -> GridCard:
        return PlaylistCard(item)

    def _matches(self, item: Playlist, query: str) -> bool:
        return query in item.name.lower() or query in item.owner.lower()

    @on(PlaylistCard.Selected)
    def _on_playlist_selected(self, event: PlaylistCard.Selected) -> None:
        from .playlist_detail import PlaylistScreen

        self.app.push_screen(PlaylistScreen(event.playlist.id))
