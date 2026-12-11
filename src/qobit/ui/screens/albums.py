"""Favourite Albums: the grid, and an album opened inline under its artist."""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import ContentSwitcher

from ...qobuz.models import Album
from .._utils import focus_later, qapp
from ..nav import Breadcrumb
from ..widgets.grid import LIBRARY_TILE_MIN_W, CardGrid, GridCard
from .cards import AlbumCard, AlbumGrid
from .library_tab import GridTab, Sort
from .pages import AlbumPage


class AlbumsView(GridTab[Album]):
    KIND = "albums"
    TITLE = "Favourite Albums"
    EMPTY = "No favourite albums yet."
    SORTS = [
        Sort("Date Added", lambda a: a.favorited_at or 0, newest_first=True),
        Sort("Artist", lambda a: (a.artist or "").lower()),
        Sort("Album", lambda a: (a.title or "").lower()),
        Sort("Year", lambda a: a.year or 0),
    ]

    DEFAULT_CSS = """
    AlbumsView {
        height: 1fr;
        layout: vertical;
    }
    AlbumsView ContentSwitcher { height: 1fr; }
    AlbumsView #albums-grid-view { height: 1fr; }
    AlbumsView AlbumGrid {
        height: 1fr;
        grid-rows: 5;  /* GRID_CARD_IMG_H */
        grid-gutter: 1 2;  /* same gaps as the Artists and Playlists grids */
        border: round $accent 40%;
        border-title-color: $qobit-muted;
        border-title-style: bold;
        border-subtitle-color: $qobit-muted;
        border-subtitle-align: right;
        padding: 0 1 0 1;
    }
    AlbumsView AlbumGrid:focus {
        border: round $accent;
        border-title-color: $qobit-accent-text;
        border-subtitle-color: $qobit-accent-text;
    }
    """

    detail_open = False  # an album is shown instead of the grid

    def compose(self) -> ComposeResult:
        with ContentSwitcher(initial="albums-grid-view", id="albums-switcher"):
            with Vertical(id="albums-grid-view"):
                yield AlbumGrid(id="fav-albums-grid", tile_min_width=LIBRARY_TILE_MIN_W)
            with Vertical(id="albums-album-view"):
                yield Breadcrumb()
                yield AlbumPage()

    def _grid(self) -> CardGrid:
        return self.query_one("#fav-albums-grid", AlbumGrid)

    async def _fetch(self) -> list[Album]:
        return await qapp(self).library.ensure_albums()

    def _cached(self) -> list[Album] | None:
        return qapp(self).library.albums

    def _card(self, item: Album) -> GridCard:
        return AlbumCard(item, show_artist=True)

    def _matches(self, item: Album, query: str) -> bool:
        return query in (item.title or "").lower() or query in (item.artist or "").lower()

    def nav_levels(self) -> list[str]:
        """Levels below the tab, for the breadcrumb trail (see nav.py)."""
        if not self.detail_open:
            return []
        album = self.query_one(AlbumPage).album
        return [album.title if album else "Album"]

    def nav_to(self, depth: int) -> None:
        if depth == 0 and self.detail_open:
            self._show_grid()

    def _focus(self) -> None:
        if self.detail_open:
            self.query_one(AlbumPage).focus_tracklist()
        else:
            super()._focus()

    # ── the album opened inline ─────────────────────────────────────────────

    def _filter_allowed(self) -> bool:
        return not self.detail_open

    def can_navigate_back(self) -> bool:
        return self.detail_open or super().can_navigate_back()

    def action_navigate_back(self) -> bool:
        if self.detail_open:
            self._show_grid()
            return True
        return super().action_navigate_back()

    def show_album(self, album: Album) -> None:
        self._filter_active = False  # typing ends; the query stays for the way back
        page = self.query_one(AlbumPage)
        page.open(album)
        self.query_one("#albums-switcher", ContentSwitcher).current = "albums-album-view"
        self.detail_open = True
        # After the switch is laid out: focused at once, the call could be
        # ignored (not displayed yet) with the grid hidden, leaving nothing
        # focused on a busy machine.
        focus_later(self, page.focus_tracklist)
        qapp(self).nav_changed()

    def _show_grid(self) -> None:
        self.query_one("#albums-switcher", ContentSwitcher).current = "albums-grid-view"
        self.detail_open = False
        self._grid().focus()
        qapp(self).nav_changed()

    @on(AlbumCard.Selected)
    def _on_album_selected(self, event: AlbumCard.Selected) -> None:
        self.show_album(event.album)
