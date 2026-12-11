"""The cards of albums, artists and playlists, and their grids: the Albums,
Artists and Playlists tabs, the artist page's releases, Similar artists. The
tile and the grid themselves are `widgets/grid.py`."""

from __future__ import annotations

import contextlib

from textual import events
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.content import Content
from textual.css.query import NoMatches
from textual.message import Message
from textual.widgets import Label

from ...qobuz.client import QobuzError
from ...qobuz.models import Album, Artist, Playlist
from .._now_playing import heart_suffix, plain_if_highlighted
from .._utils import markup_escape, qapp
from ..widgets.art import Art
from ..widgets.grid import GRID_CARD_IMG_H, CardGrid, GridCard

_CARD_IMG_H = 4  # album tiles inside an artist page (title + year only)


def is_hires_album(album: Album) -> bool:
    """Streamable above CD quality (more than 16 bits)."""
    return album.hires_streamable or (album.maximum_bit_depth or 0) > 16


class _YearLine(Label):
    """An album card's year line. Whether HI-RES fits beside the year
    depends on the label's width, known for sure only once it's laid out:
    rebuild on its own resize (the card's came first and saw width 0).
    Only when the width changed: Textual sends a Resize to every widget of
    a tab each time it's shown, and each rebuild cost a layout pass."""

    _width = 0

    def on_resize(self, event: events.Resize) -> None:
        if event.size.width in (0, self._width):
            return
        self._width = event.size.width
        card = next((a for a in self.ancestors if isinstance(a, AlbumCard)), None)
        if card is not None:
            card.refresh_selected(layout=True)


class AlbumCard(GridCard):
    class Selected(Message):
        def __init__(self, album: Album) -> None:
            super().__init__()
            self.album = album

    DEFAULT_CSS = """
    AlbumCard {
        height: 4;
    }
    AlbumCard.full {
        height: 5;  /* GRID_CARD_IMG_H */
    }
    AlbumCard TGPImage {
        height: 4;
    }
    AlbumCard.full TGPImage {
        height: 5;  /* GRID_CARD_IMG_H */
    }
    AlbumCard .card-title {
        height: 2;
        width: 1fr;
        text-style: bold;
        overflow: hidden hidden;
    }
    AlbumCard.full .card-title {
        height: 3;
    }
    AlbumCard .card-artist {
        display: none;
        height: 1;
        width: 1fr;
        color: $qobit-muted;
        overflow: hidden hidden;
    }
    AlbumCard.full .card-artist {
        display: block;
    }
    AlbumCard .card-year {
        height: auto;  /* 2 rows when HI-RES moves below the year (_year_line) */
        max-height: 2;
        width: 1fr;
        color: $qobit-muted;
        overflow: hidden hidden;
    }
    """

    def __init__(self, album: Album, show_artist: bool = False) -> None:
        """``show_artist``: a library tile (artist line, full height); else an
        artist page's smaller tile."""
        super().__init__(
            rows=GRID_CARD_IMG_H if show_artist else _CARD_IMG_H,
            classes="full" if show_artist else "",
        )
        self._album = album

    @property
    def album(self) -> Album:
        return self._album

    @property
    def item_id(self) -> str:
        return self._album.id

    def selected(self) -> Message:
        return AlbumCard.Selected(self._album)

    async def cover_url(self) -> str | None:
        return self._album.image_url

    def compose(self) -> ComposeResult:
        yield Art(self._album.title, rows=self._rows)
        with Vertical(classes="card-info"):
            yield Label(
                markup_escape(self._album.title), classes="card-title card-primary", markup=True
            )
            yield Label(
                markup_escape(self._album.artist or ""),
                classes="card-artist card-secondary",
                markup=True,
            )
            yield _YearLine(self._year_line(), classes="card-year card-secondary")

    def _year_line(self) -> Content:
        """``1997  ·  HI-RES``, or HI-RES on the row below when the card is
        too narrow for both (an artist page's small tiles: it wrapped after
        the ``·`` and the one-row line cut HI-RES off). Colour comes from the
        CSS (muted; the selection's text colour when selected), so no `dim`
        here: on a selected card it halved the contrast."""
        year = str(self._album.year) if self._album.year else "—"
        if not is_hires_album(self._album):
            return plain_if_highlighted(self, Content(year))
        hires = ("HI-RES", "bold $qobit-hires")
        sep = "  ·  "
        try:
            width = self.query_one(_YearLine).size.width
        except NoMatches:
            width = 0
        if width and len(year) + len(sep) + len(hires[0]) > width:
            sep = "\n"
        return plain_if_highlighted(self, Content.assemble(year, sep, hires))

    def refresh_selected(self, layout: bool = False) -> None:
        """Redraw the year line in the card's colours. Selecting changes no
        text, so no layout pass (it reflows the whole screen); a resize can
        move HI-RES to a second row and asks for one."""
        with contextlib.suppress(NoMatches):
            self.query_one(".card-year", Label).update(self._year_line(), layout=layout)


class AlbumGrid(CardGrid):
    DEFAULT_CSS = """
    AlbumGrid { grid-rows: 4; }
    """


class ArtistCard(GridCard):
    class Selected(Message):
        def __init__(self, artist: Artist) -> None:
            super().__init__()
            self.artist = artist

    DEFAULT_CSS = """
    ArtistCard .card-info {
        align: left middle;
    }
    ArtistCard .card-name {
        height: auto;
        max-height: 5;
        width: 1fr;
        text-style: bold;
        overflow: hidden hidden;
    }
    """

    def __init__(self, artist: Artist, followed: bool = False) -> None:
        """``followed``: mark with ♥ (used where not every artist is followed,
        like Similar artists)."""
        super().__init__()
        self._artist = artist
        self._followed = followed

    @property
    def artist(self) -> Artist:
        return self._artist

    @property
    def item_id(self) -> str:
        return self._artist.id

    def selected(self) -> Message:
        return ArtistCard.Selected(self._artist)

    async def cover_url(self) -> str | None:
        if self._artist.image_url is None:
            # No photo in the favourites payload: the full artist record (cached,
            # reused by the artist page) falls back to the newest release cover.
            try:
                full = await qapp(self)._client.get_artist_detail(self._artist.id)
            except QobuzError:
                return None
            self._artist.image_url = Artist.from_api(full).image_url
        return self._artist.image_url

    def set_followed(self, followed: bool) -> None:
        if followed == self._followed:
            return  # called for every tile on screen: only the changed redraw
        self._followed = followed
        with contextlib.suppress(NoMatches):
            self.query_one(".card-name", Label).update(self._label())

    def _label(self) -> Content:
        content = Content.assemble(self._artist.name, heart_suffix(self._followed))
        return plain_if_highlighted(self, content)

    def refresh_selected(self) -> None:
        with contextlib.suppress(NoMatches):
            # Same text, new colours: no layout pass (see AlbumCard's).
            self.query_one(".card-name", Label).update(self._label(), layout=False)

    def compose(self) -> ComposeResult:
        yield Art(self._artist.name, rows=self._rows)
        with Vertical(classes="card-info"):
            yield Label(self._label(), classes="card-name card-primary")


class ArtistGrid(CardGrid):
    pass


class PlaylistCard(GridCard):
    class Selected(Message):
        def __init__(self, playlist: Playlist) -> None:
            super().__init__()
            self.playlist = playlist

    DEFAULT_CSS = """
    PlaylistCard .card-name {
        height: 2;  /* name 2 + owner + meta + date = 5 rows */
        width: 1fr;
        text-style: bold;
        overflow: hidden hidden;
    }
    PlaylistCard .card-secondary {
        height: 1;
        width: 1fr;
        color: $qobit-muted;
        overflow: hidden hidden;
    }
    """

    def __init__(self, playlist: Playlist) -> None:
        super().__init__()
        self._playlist = playlist

    @property
    def playlist(self) -> Playlist:
        return self._playlist

    @property
    def item_id(self) -> str:
        return self._playlist.id

    def selected(self) -> Message:
        return PlaylistCard.Selected(self._playlist)

    async def cover_url(self) -> str | None:
        return self._playlist.image_url

    def compose(self) -> ComposeResult:
        playlist = self._playlist
        yield Art(playlist.name, rows=self._rows)
        with Vertical(classes="card-info"):
            yield Label(markup_escape(playlist.name), classes="card-name card-primary", markup=True)
            # Plain text: the CSS gives the muted colour, or the selection's
            # text colour when selected ([dim] markup halved it there).
            yield Label(f"by {playlist.owner}", classes="card-owner card-secondary", markup=False)
            meta = f"{playlist.tracks_count} tracks"
            if playlist.duration_str:
                meta += f"  ·  {playlist.duration_str}"
            yield Label(meta, classes="card-meta card-secondary", markup=False)
            yield Label(playlist.date_str, classes="card-date card-secondary", markup=False)


class PlaylistGrid(CardGrid):
    pass
