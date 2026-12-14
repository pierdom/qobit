"""What the app does about the `i` and `g` menus: find what the focused widget
shows (a track, an album, an artist), build the menu, and carry out the choice.
The app keeps the two key bindings and the screens' own `open_artist`; the
menu screens are in `screens/context_menu.py`.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Coroutine
from typing import Any, Protocol

from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import ListView

from ..library import Library
from ..qobuz.client import QobuzClient, QobuzError
from ..qobuz.models import Album, Artist, Track


class MenuHost(Protocol):
    """What the menus read from, and ask of, the app."""

    focused: Widget | None
    library: Library
    now_playing: Track | None
    _client: QobuzClient
    _pending_resume: tuple[Track, float] | None

    def push_screen(
        self, screen: Screen[Any], callback: Callable[[Any], None] | None = None
    ) -> Any: ...
    def run_worker(self, work: Coroutine[Any, Any, Any] | Callable[[], Any]) -> Any: ...
    def open_artist(self, artist_id: str) -> None: ...
    def toggle_favorite_album(self, album: Album) -> Coroutine[Any, Any, None]: ...
    def toggle_follow_artist(self, artist: Artist) -> Coroutine[Any, Any, None]: ...
    def toggle_favorite(self, track: Track) -> Coroutine[Any, Any, bool]: ...
    def remove_from_queue(self, track: Track) -> bool: ...
    def queue_next(self, track: Track) -> bool: ...
    def queue_last(self, track: Track) -> bool: ...
    def play_track(self, track: Track, *, start: float = 0.0) -> Any: ...


def subjects(focused: Widget) -> tuple[Album | None, Artist | None]:
    """The album and the artist the ``i`` menu can act on: the selected card or
    row first, then the album panel and artist page the focus sits in."""
    from .screens.album_detail import AlbumDetailPanel
    from .screens.cards import AlbumGrid, ArtistGrid

    album: Album | None = None
    artist: Artist | None = None
    # A grid's selected card, or a Search result row.
    item = None
    if isinstance(focused, AlbumGrid | ArtistGrid):
        item = focused.selected_card()
    elif isinstance(focused, ListView):
        item = focused.highlighted_child
    if isinstance(getattr(item, "album", None), Album):
        album = item.album  # type: ignore[union-attr]
    if isinstance(getattr(item, "artist", None), Artist):
        artist = item.artist  # type: ignore[union-attr]
    for node in focused.ancestors_with_self:
        if album is None and isinstance(node, AlbumDetailPanel):
            album = node.album
        if artist is None:
            artist = getattr(node, "page_artist", None)
    return album, artist


class MenuController:
    def __init__(
        self,
        host: MenuHost,
        *,
        flash: Callable[[str], None],
        is_loaded: Callable[[Track], bool],
        start_radio: Callable[[Track], Any],
    ) -> None:
        self.host = host
        self._flash = flash
        self._is_loaded = is_loaded
        self._start_radio = start_radio

    # ── opening a menu ───────────────────────────────────────────────────────

    def _playing(self) -> Track | None:
        """The track that's playing, or the paused one restored from the last
        session."""
        host = self.host
        return host.now_playing or (host._pending_resume[0] if host._pending_resume else None)

    def goto(self) -> None:
        """``g``: go to the artist or album of the playing track."""
        from .screens.context_menu import GoToMenu

        track = self._playing()
        if track is None:
            self._flash("Nothing is playing")
            return
        self.host.push_screen(GoToMenu(track), lambda action: self.choose(action, track))

    def open_playing(self, kind: str) -> None:
        """Open the playing track's ``kind`` page ("artist" or "album"): a
        click on its name in the Now Playing panel."""
        if kind in ("artist", "album") and (track := self._playing()) is not None:
            self.choose(kind, track)

    async def track_menu(self) -> None:
        """``i``: the menu for what's highlighted in the focused widget. A track
        row gets the track actions; an album (a grid card or the album page on
        show) adds its favourite toggle; an artist (a card, or the artist page
        on show) adds follow/unfollow. Nothing to act on: no menu."""
        from .screens.context_menu import (
            ContextMenu,
            album_artist_option,
            album_option,
            artist_option,
            track_options,
        )

        host = self.host
        focused = host.focused
        if focused is None:
            return
        row = focused.highlighted_child if isinstance(focused, ListView) else None
        track: Track | None = getattr(row, "track", None)
        album, artist = subjects(focused)
        try:
            options = []
            if track is not None:
                fav = str(track.id) in await host.library.ensure_track_ids()
                options += track_options(
                    favorite=fav, in_queue=getattr(row, "role", None) == "next"
                )
            if album is not None:
                fav_albums = await host.library.ensure_albums()
                options.append(album_option(any(a.id == album.id for a in fav_albums)))
                if track is None and artist is None:  # not already on its artist's page
                    options.append(album_artist_option())
            if artist is not None:
                followed = await host.library.ensure_artists()
                options.append(artist_option(any(a.id == artist.id for a in followed)))
        except QobuzError:
            self._flash("Couldn't load favourites")
            return
        if not options or host.focused is not focused:  # focus moved while loading
            return
        if track is not None:
            title, subtitle = track.display_title, track.artist
        elif album is not None:
            title, subtitle = album.title, album.artist
        else:
            title, subtitle = artist.name, "Artist"  # type: ignore[union-attr]
        host.push_screen(
            ContextMenu(title, subtitle, options),
            lambda action: self.choose(action, track, album, artist, row),
        )

    # ── carrying out the choice ──────────────────────────────────────────────

    def choose(
        self,
        action: str | None,
        track: Track | None,
        album: Album | None = None,
        artist: Artist | None = None,
        row: object = None,
    ) -> None:
        host = self.host
        if action == "favorite_album" and album is not None:
            host.run_worker(host.toggle_favorite_album(album))
        elif action == "follow_artist" and artist is not None:
            host.run_worker(host.toggle_follow_artist(artist))
        elif action == "album_artist" and album is not None:
            host.run_worker(self._open_album_artist(album))
        elif track is None:
            return
        elif action == "favorite":
            host.run_worker(self._toggle_favorite(track, row))
        elif action == "remove_queue":
            if host.remove_from_queue(track):
                self._flash(f"Removed from queue: {track.display_title}")
        elif action == "play_next":
            if host.queue_next(track):
                self._flash(f"Playing next: {track.display_title}")
        elif action == "add_queue":
            if host.queue_last(track):
                self._flash(f"Added to queue: {track.display_title}")
        elif action == "radio":
            # The track already playing (or paused) keeps going: only Up Next
            # becomes the station, as with R. play_track would restart it; the
            # one restored at startup resumes where it was.
            if not self._is_loaded(track):
                resume = host._pending_resume
                start = resume[1] if resume and resume[0].id == track.id else 0.0
                host.play_track(track, start=start)
            self._start_radio(track)
        elif action == "artist":
            host.run_worker(self._open_artist(track))
        elif action == "album":
            host.run_worker(self._open_album(track))

    async def _toggle_favorite(self, track: Track, row: object) -> None:
        host = self.host
        was = str(track.id) in await host.library.ensure_track_ids()
        on = await host.toggle_favorite(track)
        if on == was:
            return  # failed; toggle_favorite said so
        if hasattr(row, "set_favorite"):
            row.set_favorite(on)  # the row's heart; other lists update via the caches
        verb = "Added to" if on else "Removed from"
        self._flash(f"{verb} favourites: {track.display_title}")

    async def _open_album(self, track: Track) -> None:
        from .screens.pages import AlbumScreen

        album_id, title = track.album_id, track.album
        if not album_id:
            # Tracks saved before album ids were backfilled (an older queue)
            # don't carry one: look it up.
            with contextlib.suppress(QobuzError):
                info = (await self.host._client.get_track(str(track.id))).get("album") or {}
                album_id, title = str(info.get("id") or ""), info.get("title") or title
        if not album_id:
            self._flash("No album for this track")
            return
        album = Album(
            id=album_id,
            title=title,
            artist=track.artist,
            year=None,
            tracks_count=0,
            image_url=track.image_url,
        )
        self.host.push_screen(AlbumScreen(album))

    async def _open_artist(self, track: Track) -> None:
        try:
            data = await self.host._client.get_track(str(track.id))
        except QobuzError:
            self._flash("Couldn't open artist")
            return
        album = data.get("album") or {}
        artist = album.get("artist") or data.get("performer") or {}
        artist_id = artist.get("id")
        if not artist_id:
            self._flash("Artist not available")
            return
        self.host.open_artist(str(artist_id))

    async def _open_album_artist(self, album: Album) -> None:
        """An album from a grid or a search may be lean (no artist id): the
        full record has it (cached by the client)."""
        artist_id = album.artist_id
        if not artist_id:
            try:
                artist_id = Album.from_api(await self.host._client.get_album(album.id)).artist_id
            except QobuzError:
                self._flash("Couldn't open artist")
                return
        if not artist_id:
            self._flash("Artist not available")
            return
        self.host.open_artist(artist_id)
