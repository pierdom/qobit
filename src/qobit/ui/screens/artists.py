"""Favourite Artists: the grid, and an artist page opened inline (with an
album opened from it)."""

from __future__ import annotations

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import ContentSwitcher

from ...qobuz.models import Album, Artist
from .._utils import focus_later, qapp
from ..nav import Breadcrumb
from ..widgets.grid import LIBRARY_TILE_MIN_W, CardGrid, GridCard
from .album_detail import AlbumDetailPanel, fit_artist_header
from .artist_detail import ArtistHeader, ArtistReleases, ArtistTracks
from .cards import AlbumCard, AlbumGrid, ArtistCard, ArtistGrid
from .library_tab import GridTab, Sort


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
    ArtistsView #artist-content-switcher { height: 1fr; }
    ArtistsView #artist-albums-grid {
        height: 1fr;
        grid-rows: 4;
        border: round $accent 40%;
        border-title-color: $qobit-muted;
        border-subtitle-color: $qobit-muted;
        border-title-style: bold;
        padding: 0 1 0 1;
    }
    ArtistsView #artist-albums-grid:focus {
        border: round $accent;
        border-title-color: $qobit-accent-text;
        border-subtitle-color: $qobit-accent-text;
    }
    """

    _view: str = "grid"  # "grid" | "artist" | "album"
    _current_artist: Artist | None = None

    def compose(self) -> ComposeResult:
        with ContentSwitcher(initial="artists-grid-view", id="artists-switcher"):
            with Vertical(id="artists-grid-view"):
                yield ArtistGrid(id="fav-artists-grid", tile_min_width=LIBRARY_TILE_MIN_W)
            with Vertical(id="artist-detail-view"):
                yield Breadcrumb()
                yield ArtistHeader(similar=True)
                with ContentSwitcher(
                    initial="artist-tracks-albums-view", id="artist-content-switcher"
                ):
                    with Vertical(id="artist-tracks-albums-view"):
                        yield ArtistTracks()
                        yield ArtistReleases("artist-albums-grid")
                    with Vertical(id="artist-album-detail-view"):
                        yield AlbumDetailPanel(id="album-panel")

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
        """The open artist (detail or one of their albums), for the ``i`` menu."""
        return self._current_artist if self._view != "grid" else None

    def nav_levels(self) -> list[str]:
        """Levels below the tab, for the breadcrumb trail (see nav.py)."""
        if self._view == "grid":
            return []
        levels = [self._current_artist.name if self._current_artist else "Artist"]
        if self._view == "album":
            album = self.query_one("#album-panel", AlbumDetailPanel).album
            levels.append(album.title if album else "Album")
        return levels

    def nav_to(self, depth: int) -> None:
        if depth == 0 and self._view != "grid":
            self._show_grid()
        elif depth == 1 and self._view == "album":
            self._show_artist_content()

    def _focus(self) -> None:
        if self._view == "album":
            self.query_one("#album-panel", AlbumDetailPanel).focus_tracklist()
        elif self._view == "artist":
            self.query_one("#artist-albums-grid", AlbumGrid).focus()
        else:
            super()._focus()

    # ── the artist opened inline ────────────────────────────────────────────

    def _filter_allowed(self) -> bool:
        return self._view == "grid"

    def can_navigate_back(self) -> bool:
        return self._view != "grid" or super().can_navigate_back()

    def action_navigate_back(self) -> bool:
        if self._view == "album":
            self._show_artist_content()
            return True
        if self._view == "artist":
            self._show_grid()
            return True
        return super().action_navigate_back()

    # ── navigation ───────────────────────────────────────────────────────────

    @work
    async def _open_artist(self, artist: Artist) -> None:
        self._current_artist = artist
        self._filter_active = False  # exit typing mode; query persists for return
        self.query_one(ArtistHeader).show_loading(artist.name)

        grid = self.query_one("#artist-albums-grid", AlbumGrid)
        grid._cursor = -1
        await grid.clear_cards()
        await self.query_one(ArtistReleases).set_artist(artist.id)

        inner_cs = self.query_one("#artist-content-switcher", ContentSwitcher)
        inner_cs.current = "artist-tracks-albums-view"
        self.query_one("#artists-switcher", ContentSwitcher).current = "artist-detail-view"
        self._view = "artist"
        focus_later(self, grid.focus)
        qapp(self).nav_changed()

        self._load_artist_detail(artist.id)
        self.query_one(ArtistTracks).load(artist.id)

    def _open_album(self, album: Album) -> None:
        panel = self.query_one("#album-panel", AlbumDetailPanel)
        panel.load(album)
        inner_cs = self.query_one("#artist-content-switcher", ContentSwitcher)
        inner_cs.current = "artist-album-detail-view"
        self._view = "album"
        # After the switch is laid out: focused at once, the call could be
        # ignored (not displayed yet) with the grid hidden, leaving nothing
        # focused on a busy machine.
        focus_later(self, panel.focus_tracklist)
        qapp(self).nav_changed()

    def on_album_detail_panel_resized(self, _: AlbumDetailPanel.Resized) -> None:
        # The artist's header may give its rows to an open album on a short
        # terminal; it comes back with the artist's own page.
        if self._view == "album":
            fit_artist_header(
                self.query_one(ArtistHeader), self.query_one("#album-panel", AlbumDetailPanel)
            )

    def _show_artist_content(self) -> None:
        self.query_one(ArtistHeader).display = True
        inner_cs = self.query_one("#artist-content-switcher", ContentSwitcher)
        inner_cs.current = "artist-tracks-albums-view"
        self._view = "artist"
        self.query_one("#artist-albums-grid", AlbumGrid).focus()
        qapp(self).nav_changed()

    def _show_grid(self) -> None:
        self.query_one("#artists-switcher", ContentSwitcher).current = "artists-grid-view"
        self._view = "grid"
        self.query_one("#fav-artists-grid", ArtistGrid).focus()
        qapp(self).nav_changed()

    @work(exclusive=True, group="_load_artist_detail")  # a newer request cancels a stale one
    async def _load_artist_detail(self, artist_id: str) -> None:
        app = qapp(self)
        try:
            artist = Artist.from_api(await app._client.get_artist_detail(artist_id))
        except Exception:
            return
        if not self.is_attached:
            return
        try:
            self.query_one(ArtistHeader).populate(artist)
            if artist.albums:
                grid = self.query_one("#artist-albums-grid", AlbumGrid)
                await grid.set_cards([AlbumCard(album) for album in artist.albums])
        except Exception:
            pass

    @on(ArtistCard.Selected)
    def _on_artist_selected(self, event: ArtistCard.Selected) -> None:
        self._open_artist(event.artist)

    @on(AlbumCard.Selected)
    def _on_album_selected(self, event: AlbumCard.Selected) -> None:
        self._open_album(event.album)

    @on(AlbumDetailPanel.TrackSelected)
    def _on_track_selected(self, event: AlbumDetailPanel.TrackSelected) -> None:
        app = qapp(self)
        app.play_track(event.track, queue=event.queue)
