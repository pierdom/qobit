"""The playing track's album (year, genre, label, hi-res) and its artist's
biography, for the Playback hero. Best-effort: a failed or missing answer
leaves the space blank, and an answer for a track that is no longer playing is
dropped. The app keeps the reactives (``now_playing_album``,
``now_playing_bio``)."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from functools import partial
from typing import Any, Protocol

from ..qobuz.client import QobuzClient, QobuzError
from ..qobuz.models import Album, Artist, Track


class DetailsHost(Protocol):
    now_playing: Track | None
    now_playing_album: Album | None
    now_playing_bio: str

    def run_worker(
        self, work: Callable[[], Coroutine[Any, Any, Any]], *, group: str, exclusive: bool
    ) -> Any: ...


class NowPlayingDetails:
    def __init__(self, host: DetailsHost, client: Callable[[], QobuzClient]) -> None:
        self._host = host
        self._client = client  # a callable: the app's client is rebuilt on login

    def fetch(self, track: Track) -> None:
        """Ask for the album, then the artist's bio. A newer call replaces it."""
        self._host.run_worker(
            partial(self._album, track), group="now_playing_album", exclusive=True
        )

    def _still(self, track: Track) -> bool:
        playing = self._host.now_playing
        return playing is not None and playing.id == track.id

    async def _album(self, track: Track) -> None:
        if not track.album_id:
            return
        try:
            data = await self._client().get_album(track.album_id)
        except QobuzError:
            return
        if not self._still(track):
            return
        album = Album.from_api(data)
        self._host.now_playing_album = album
        if album.artist_id:
            self._host.run_worker(
                partial(self._bio, track, album.artist_id),
                group="now_playing_bio",
                exclusive=True,
            )

    async def _bio(self, track: Track, artist_id: str) -> None:
        # albums_limit=1: only the bio is wanted.
        try:
            data = await self._client().get_artist(artist_id, albums_limit=1)
        except QobuzError:
            return
        if not self._still(track):
            return
        self._host.now_playing_bio = Artist.from_api(data).biography or ""
