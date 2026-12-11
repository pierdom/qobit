"""An album or an artist as a page. ``AlbumPage``: the album under its artist's
header. ``ArtistPage``: the header, top tracks and releases, and an album
opened from them. A library tab shows one inline (Albums, Artists); pushed over
the app, the same page is an ``AlbumScreen`` or ``ArtistScreen`` (Search, `g`,
`i`, Similar artists)."""

from __future__ import annotations

import contextlib

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import ContentSwitcher

from ...qobuz.client import QobuzError
from ...qobuz.models import Album, Artist
from .._utils import focus_later, qapp
from ..nav import QobitFooter, page_header
from ..widgets.transport import TransportBar
from .album_detail import AlbumDetailPanel, fit_artist_header
from .artist_detail import ArtistHeader, ArtistReleases, ArtistTracks
from .cards import AlbumCard, AlbumGrid


async def fetch_artist(page: Widget, artist_id: str) -> Artist | None:
    """The full artist (bio, photo, releases), or None if Qobuz can't say."""
    try:
        return Artist.from_api(await qapp(page)._client.get_artist_detail(artist_id))
    except QobuzError:
        return None


class AlbumPage(Vertical):
    """An album (``AlbumDetailPanel``) under its artist's header. The header
    gives its rows to the tracklist on a short terminal (``fit_artist_header``)."""

    DEFAULT_CSS = """
    AlbumPage { height: 1fr; }
    """

    def compose(self) -> ComposeResult:
        yield ArtistHeader()
        yield AlbumDetailPanel(id="album-panel")

    @property
    def album(self) -> Album | None:
        return self.query_one(AlbumDetailPanel).album

    def open(self, album: Album) -> None:
        self.query_one(AlbumDetailPanel).load(album)
        self.query_one(ArtistHeader).show_loading(album.artist or "Artist")
        self._load_artist(album)

    def focus_tracklist(self) -> None:
        self.query_one(AlbumDetailPanel).focus_tracklist()

    @work(exclusive=True, group="_load_artist")  # a newer album cancels a stale one
    async def _load_artist(self, album: Album) -> None:
        artist_id = album.artist_id
        if not artist_id:
            # An album built from a track ("Go to album", `g`) has no artist id
            # (Track doesn't carry one): the full album has it, and the client
            # caches it for the panel's own fetch.
            try:
                artist_id = Album.from_api(await qapp(self)._client.get_album(album.id)).artist_id
            except QobuzError:
                return
        artist = await fetch_artist(self, artist_id) if artist_id else None
        if artist is not None and self.is_attached:
            with contextlib.suppress(NoMatches):
                self.query_one(ArtistHeader).populate(artist)

    def on_album_detail_panel_resized(self, _: AlbumDetailPanel.Resized) -> None:
        fit_artist_header(self.query_one(ArtistHeader), self.query_one(AlbumDetailPanel))

    @on(AlbumDetailPanel.TrackSelected)
    def _on_track_selected(self, event: AlbumDetailPanel.TrackSelected) -> None:
        qapp(self).play_track(event.track, queue=event.queue)


class ArtistPage(Vertical):
    """An artist: the header, then top tracks and releases; an album opened from
    the releases replaces them (two levels, Escape goes back up)."""

    DEFAULT_CSS = """
    ArtistPage { height: 1fr; }
    ArtistPage #artist-switcher, ArtistPage #artist-main { height: 1fr; }
    ArtistPage #artist-albums {
        height: 1fr;
        grid-rows: 4;
        border: round $accent 40%;
        border-title-color: $qobit-muted;
        border-subtitle-color: $qobit-muted;
        border-title-style: bold;
        padding: 0 1 0 1;
    }
    ArtistPage #artist-albums:focus {
        border: round $accent;
        border-title-color: $qobit-accent-text;
        border-subtitle-color: $qobit-accent-text;
    }
    """

    _artist_id = ""
    _known: Artist | None = None  # what the opener knew (a favourite's card)
    _artist_name = "Artist"  # until the full artist is known
    _album_open = False

    def compose(self) -> ComposeResult:
        yield ArtistHeader(similar=True)
        with ContentSwitcher(initial="artist-main", id="artist-switcher"):
            with Vertical(id="artist-main"):
                yield ArtistTracks()
                yield ArtistReleases("artist-albums")
            yield AlbumDetailPanel(id="album-panel")

    @property
    def artist(self) -> Artist | None:
        """The artist shown (what the ``i`` menu's follow acts on)."""
        return self.query_one(ArtistHeader).artist or self._known

    async def open(self, artist_id: str, known: Artist | None = None) -> None:
        """Show ``artist_id``; ``known``, if given, names it while it loads."""
        self._artist_id, self._known = artist_id, known
        self._artist_name = known.name if known else "Artist"
        self.query_one(ArtistHeader).show_loading(known.name if known else "Loading…")
        self._show_main(focus=False)
        grid = self.query_one("#artist-albums", AlbumGrid)
        grid._cursor = -1
        await grid.clear_cards()
        await self.query_one(ArtistReleases).set_artist(artist_id)
        self.query_one(ArtistTracks).load(artist_id)
        self._load(artist_id)

    @work(exclusive=True, group="_load")  # a newer artist cancels a stale one
    async def _load(self, artist_id: str) -> None:
        artist = await fetch_artist(self, artist_id)
        if artist is None or not self.is_attached or artist_id != self._artist_id:
            return
        self._artist_name = artist.name
        with contextlib.suppress(NoMatches):
            self.query_one(ArtistHeader).populate(artist)
            qapp(self).nav_changed()  # the trail can name the artist now
            if artist.albums:
                grid = self.query_one("#artist-albums", AlbumGrid)
                await grid.set_cards([AlbumCard(album) for album in artist.albums])

    # ── the two levels ──────────────────────────────────────────────────────

    def nav_levels(self) -> list[str]:
        """The artist, and the album opened from it (see nav.py)."""
        if not self._album_open:
            return [self._artist_name]
        album = self.query_one(AlbumDetailPanel).album
        return [self._artist_name, album.title if album else "Album"]

    def nav_to(self, depth: int) -> None:
        if depth == 0 and self._album_open:
            self._show_main()

    def navigate_back(self) -> bool:
        """Escape: from an album back to the artist. False on the artist."""
        if not self._album_open:
            return False
        self._show_main()
        return True

    def focus_current(self) -> None:
        if self._album_open:
            self.query_one(AlbumDetailPanel).focus_tracklist()
        else:
            self.query_one("#artist-albums", AlbumGrid).focus()

    def _show_main(self, focus: bool = True) -> None:
        self.query_one(ArtistHeader).display = True  # an album may have hidden it
        self.query_one(ContentSwitcher).current = "artist-main"
        self._album_open = False
        if focus:
            focus_later(self, self.focus_current)
        qapp(self).nav_changed()

    @on(AlbumCard.Selected)
    def _on_album_selected(self, event: AlbumCard.Selected) -> None:
        event.stop()  # this page's, not the tab's
        self.query_one(AlbumDetailPanel).load(event.album)
        self.query_one(ContentSwitcher).current = "album-panel"
        self._album_open = True
        # After the switch is laid out: focused at once, the call could be
        # ignored (not displayed yet), leaving nothing focused on a busy machine.
        focus_later(self, self.focus_current)
        qapp(self).nav_changed()

    def on_album_detail_panel_resized(self, _: AlbumDetailPanel.Resized) -> None:
        # The header gives its rows to an album on a short terminal; it comes
        # back with the artist's own page.
        if self._album_open:
            fit_artist_header(self.query_one(ArtistHeader), self.query_one(AlbumDetailPanel))

    @on(AlbumDetailPanel.TrackSelected)
    def _on_track_selected(self, event: AlbumDetailPanel.TrackSelected) -> None:
        qapp(self).play_track(event.track, queue=event.queue)


class AlbumScreen(Screen):
    """An album pushed over the app (Search, `g`, `i`); Escape closes it."""

    DEFAULT_CSS = """
    AlbumScreen { layout: vertical; }
    /* Bottom margin only: the app's horizontal inset is the Screen's padding
       (see app_css.py). A left/right margin here put the panel one column
       inside the header and transport bar above and below it. */
    AlbumScreen AlbumDetailPanel { height: 1fr; margin: 0 0 1 0; }
    """

    def __init__(self, album: Album) -> None:
        super().__init__()
        self._album = album

    def nav_levels(self) -> list[str]:
        return [self._album.title]

    def nav_to(self, depth: int) -> None:
        pass  # one level

    def compose(self) -> ComposeResult:
        yield from page_header(qapp(self))
        yield AlbumPage()
        yield TransportBar()
        yield QobitFooter()

    def on_mount(self) -> None:
        self.set_class(qapp(self).transparent, "-transparent")
        page = self.query_one(AlbumPage)
        page.open(self._album)
        self.call_after_refresh(page.focus_tracklist)


class ArtistScreen(Screen):
    """An artist pushed over the app (Search, `g`, `i`, Similar)."""

    DEFAULT_CSS = """
    ArtistScreen { layout: vertical; }
    ArtistScreen TransportBar { margin: 0 0 1 0; }
    """

    def __init__(self, artist_id: str) -> None:
        super().__init__()
        self._artist_id = artist_id

    def compose(self) -> ComposeResult:
        yield from page_header(qapp(self))
        yield ArtistPage()
        yield TransportBar()
        yield QobitFooter()

    def on_mount(self) -> None:
        self.set_class(qapp(self).transparent, "-transparent")
        self.run_worker(self.query_one(ArtistPage).open(self._artist_id))

    @property
    def page_artist(self) -> Artist | None:
        return self.query_one(ArtistPage).artist

    def nav_levels(self) -> list[str]:
        return self.query_one(ArtistPage).nav_levels()

    def nav_to(self, depth: int) -> None:
        self.query_one(ArtistPage).nav_to(depth)
