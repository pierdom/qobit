"""Favourite Artists: the grid, and an artist page opened inline (with an
album opened from it)."""

from __future__ import annotations

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import ContentSwitcher

from ...qobuz.models import Artist
from .._utils import focus_later, qapp
from ..nav import Breadcrumb
from ..widgets.grid import LIBRARY_TILE_MIN_W, CardGrid, GridCard
from .cards import ArtistCard, ArtistGrid
from .library_tab import GridTab, Sort
from .pages import ArtistPage


class ArtistsView(GridTab[Artist]):
    KIND = "artists"
    TITLE = "Favourite Artists"
    EMPTY = "No favourite artists yet."
    SORTS = [
        Sort("Date Added", lambda a: a.favorited_at or 0, newest_first=True),
        Sort("Name", lambda a: a.name.lower()),
    ]

    DEFAULT_CSS = """
    ArtistsView {
        height: 1fr;
        layout: vertical;
    }
    ArtistsView ContentSwitcher { height: 1fr; }
    ArtistsView #artists-grid-view { height: 1fr; }
    ArtistsView ArtistGrid {
        height: 1fr;
        grid-rows: 5;
        border: round $accent 40%;
        border-title-color: $qobit-muted;
        border-title-style: bold;
        border-subtitle-color: $qobit-muted;
        border-subtitle-align: right;
        padding: 0 1 0 1;
    }
    ArtistsView ArtistGrid:focus {
        border: round $accent;
        border-title-color: $qobit-accent-text;
        border-subtitle-color: $qobit-accent-text;
    }
    ArtistsView #artist-detail-view { height: 1fr; }
    """

    detail_open = False  # an artist is shown instead of the grid

    def compose(self) -> ComposeResult:
        with ContentSwitcher(initial="artists-grid-view", id="artists-switcher"):
            with Vertical(id="artists-grid-view"):
                yield ArtistGrid(id="fav-artists-grid", tile_min_width=LIBRARY_TILE_MIN_W)
            with Vertical(id="artist-detail-view"):
                yield Breadcrumb()
                yield ArtistPage()

    def _grid(self) -> CardGrid:
        return self.query_one("#fav-artists-grid", ArtistGrid)

    async def _fetch(self) -> list[Artist]:
        return await qapp(self).library.ensure_artists()

    def _cached(self) -> list[Artist] | None:
        return qapp(self).library.artists

    def _card(self, item: Artist) -> GridCard:
        return ArtistCard(item)

    def _matches(self, item: Artist, query: str) -> bool:
        return query in item.name.lower()

    @property
    def page_artist(self) -> Artist | None:
        """The open artist (or one of their albums), for the ``i`` menu."""
        return self.query_one(ArtistPage).artist if self.detail_open else None

    def nav_levels(self) -> list[str]:
        """Levels below the tab, for the breadcrumb trail (see nav.py)."""
        return self.query_one(ArtistPage).nav_levels() if self.detail_open else []

    def nav_to(self, depth: int) -> None:
        if not self.detail_open:
            return
        if depth == 0:
            self._show_grid()
        else:
            self.query_one(ArtistPage).nav_to(depth - 1)

    def _focus(self) -> None:
        if self.detail_open:
            self.query_one(ArtistPage).focus_current()
        else:
            super()._focus()

    # ── the artist opened inline ────────────────────────────────────────────

    def _filter_allowed(self) -> bool:
        return not self.detail_open

    def can_navigate_back(self) -> bool:
        return self.detail_open or super().can_navigate_back()

    def action_navigate_back(self) -> bool:
        if self.detail_open:
            if not self.query_one(ArtistPage).navigate_back():
                self._show_grid()
            return True
        return super().action_navigate_back()

    @work
    async def show_artist(self, artist: Artist) -> None:
        self._filter_active = False  # typing ends; the query stays for the way back
        page = self.query_one(ArtistPage)
        await page.open(artist.id, artist)
        self.query_one("#artists-switcher", ContentSwitcher).current = "artist-detail-view"
        self.detail_open = True
        focus_later(self, page.focus_current)
        qapp(self).nav_changed()

    def _show_grid(self) -> None:
        self.query_one("#artists-switcher", ContentSwitcher).current = "artists-grid-view"
        self.detail_open = False
        self._grid().focus()
        qapp(self).nav_changed()

    @on(ArtistCard.Selected)
    def _on_artist_selected(self, event: ArtistCard.Selected) -> None:
        self.show_artist(event.artist)
