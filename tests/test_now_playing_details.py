"""NowPlayingDetails without the app: a fake host and client."""

from __future__ import annotations

import asyncio

from factories import track as _track

from qobit.qobuz.client import QobuzError
from qobit.ui.now_playing_details import NowPlayingDetails


class Client:
    def __init__(self, album=None, artist=None):
        self.album = (
            album if album is not None else {"id": "1", "title": "B", "artist": {"id": "9"}}
        )
        self.artist = (
            artist
            if artist is not None
            else {"id": "9", "name": "A", "biography": {"content": "bio"}}
        )
        self.asked: list[str] = []

    async def get_album(self, album_id):
        self.asked.append(f"album:{album_id}")
        if isinstance(self.album, Exception):
            raise self.album
        return self.album

    async def get_artist(self, artist_id, albums_limit=0):
        self.asked.append(f"artist:{artist_id}")
        if isinstance(self.artist, Exception):
            raise self.artist
        return self.artist


class Host:
    def __init__(self):
        self.now_playing = _track("T")
        self.now_playing_album = None
        self.now_playing_bio = ""
        self.tasks: list = []

    def run_worker(self, work, *, group, exclusive):
        self.tasks.append(work)

    async def settle(self):
        while self.tasks:
            await self.tasks.pop(0)()


def _make(client=None):
    host, client = Host(), client or Client()
    return host, client, NowPlayingDetails(host, lambda: client)


def test_the_album_then_the_bio_reach_the_host():
    async def body():
        host, client, d = _make()
        d.fetch(host.now_playing)
        await host.settle()
        assert host.now_playing_album.id == "1"
        assert host.now_playing_bio == "bio"
        assert client.asked == ["album:1", "artist:9"]

    asyncio.run(body())


def test_a_failed_album_leaves_both_blank():
    async def body():
        host, client, d = _make(Client(album=QobuzError("down")))
        d.fetch(host.now_playing)
        await host.settle()
        assert host.now_playing_album is None and host.now_playing_bio == ""
        assert client.asked == ["album:1"]

    asyncio.run(body())


def test_a_failed_bio_keeps_the_album():
    async def body():
        host, _, d = _make(Client(artist=QobuzError("down")))
        d.fetch(host.now_playing)
        await host.settle()
        assert host.now_playing_album.id == "1" and host.now_playing_bio == ""

    asyncio.run(body())


def test_an_answer_for_a_track_no_longer_playing_is_dropped():
    async def body():
        host, client, d = _make()
        first = host.now_playing
        d.fetch(first)
        host.now_playing = _track("U")  # changed while it was loading
        await host.settle()
        assert host.now_playing_album is None and client.asked == ["album:1"]

    asyncio.run(body())


def test_the_bio_is_dropped_if_the_track_changed_after_the_album():
    async def body():
        host, _, d = _make()
        first = host.now_playing
        d.fetch(first)
        await host.tasks.pop(0)()  # the album
        host.now_playing = _track("U")
        await host.settle()
        assert host.now_playing_bio == ""

    asyncio.run(body())


def test_a_track_with_no_album_asks_nothing():
    async def body():
        host, client, d = _make()
        host.now_playing = _track("T", album_id="")
        d.fetch(host.now_playing)
        await host.settle()
        assert client.asked == []

    asyncio.run(body())
