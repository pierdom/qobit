"""GridCard: each card fetches its cover once, when its grid shows it; an artist
with no photo asks for the full record, whose newest release cover stands in."""

from __future__ import annotations

import asyncio

from textual.app import App

from qobit.qobuz.models import Album, Artist, Playlist
from qobit.ui.app import QobitApp
from qobit.ui.screens.cards import AlbumCard, ArtistCard, PlaylistCard
from qobit.ui.widgets import art as art_module


class _Client:
    def __init__(self):
        self.asked: list[str] = []

    async def get_artist_detail(self, artist_id):
        self.asked.append(artist_id)
        cover = {"large": "newest.jpg"}
        return {"id": artist_id, "albums": {"items": [{"id": "9", "image": cover}]}}


class _Host(App):
    get_theme_variable_defaults = QobitApp.get_theme_variable_defaults

    def __init__(self, card) -> None:
        super().__init__()
        self._card = card
        self._client = _Client()

    def compose(self):
        yield self._card


def _fetched(card, monkeypatch) -> tuple[list[str], list[str]]:
    urls: list[str] = []

    async def fetch(url):  # no image: what was asked for is enough
        urls.append(url)

    monkeypatch.setattr(art_module, "fetch_image", fetch)

    async def body():
        app = _Host(card)
        async with app.run_test() as pilot:
            card.maybe_fetch_art()
            card.maybe_fetch_art()  # the grid asks again on every scroll
            await app.workers.wait_for_complete()
            await pilot.pause()
        return app._client.asked

    asked = asyncio.run(body())
    return urls, asked


def test_a_card_fetches_its_cover_once(monkeypatch):
    album = Album(id="1", title="A", artist="B", year=None, tracks_count=1, image_url="a.jpg")
    playlist = Playlist(id="2", name="P", owner="O", tracks_count=1, image_url="p.jpg")
    assert _fetched(AlbumCard(album), monkeypatch)[0] == ["a.jpg"]
    assert _fetched(PlaylistCard(playlist), monkeypatch)[0] == ["p.jpg"]


def test_an_artist_with_no_photo_takes_the_newest_release_cover(monkeypatch):
    artist = Artist(id="7", name="No Photo")
    urls, asked = _fetched(ArtistCard(artist), monkeypatch)
    assert asked == ["7"] and urls == ["newest.jpg"]
    assert artist.image_url == "newest.jpg"  # remembered for the next card


def test_a_card_without_a_cover_fetches_nothing(monkeypatch):
    album = Album(id="1", title="A", artist="B", year=None, tracks_count=1)
    assert _fetched(AlbumCard(album), monkeypatch)[0] == []
