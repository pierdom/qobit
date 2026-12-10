"""MenuController without the app: a fake host records what each menu choice
asks of it. The menus themselves (what the focused widget offers) are covered
in test_context_menu.py and test_menu_album.py."""

from __future__ import annotations

import asyncio

from factories import track

from qobit.qobuz.client import QobuzError
from qobit.qobuz.models import Album, Artist
from qobit.ui.menu_controller import MenuController


class Client:
    def __init__(self, track_data=None, album_data=None, fail=False):
        self.track_data, self.album_data, self.fail = track_data or {}, album_data or {}, fail

    async def get_track(self, _id):
        if self.fail:
            raise QobuzError("down")
        return self.track_data

    async def get_album(self, _id):
        if self.fail:
            raise QobuzError("down")
        return self.album_data


class Host:
    def __init__(self, client=None):
        self.calls: list[tuple] = []
        self.pushed: list = []
        self._client = client or Client()
        self._pending_resume = None
        self.now_playing = None
        self.queue_ok = True
        self.coros: list = []

    def run_worker(self, work):
        self.coros.append(work)  # run by the test: the app's loop isn't here
        return

    def open_artist(self, artist_id):
        self.calls.append(("open_artist", artist_id))

    def push_screen(self, screen, callback=None):
        self.pushed.append(screen)

    async def toggle_favorite_album(self, album):
        self.calls.append(("fav_album", album.id))

    async def toggle_follow_artist(self, artist):
        self.calls.append(("follow", artist.id))

    async def toggle_favorite(self, t):
        self.calls.append(("fav", t.id))
        return True

    def remove_from_queue(self, t):
        self.calls.append(("remove", t.id))
        return self.queue_ok

    def queue_next(self, t):
        self.calls.append(("next", t.id))
        return self.queue_ok

    def queue_last(self, t):
        self.calls.append(("last", t.id))
        return self.queue_ok

    def play_track(self, t, *, start=0.0):
        self.calls.append(("play", t.id, start))

    async def drain(self):
        while self.coros:
            await self.coros.pop(0)


def make(client=None, loaded=False):
    host = Host(client)
    flashed: list[str] = []
    radios: list[str] = []
    menu = MenuController(
        host,  # type: ignore[arg-type]
        flash=flashed.append,
        is_loaded=lambda t: loaded,
        start_radio=lambda t: radios.append(t.id),
    )
    return menu, host, flashed, radios


def _run(menu, host, *args, **kw):
    menu.choose(*args, **kw)
    asyncio.run(host.drain())


def test_queue_actions_go_to_the_queue_and_say_so():
    menu, host, flashed, _ = make()
    t = track("a", title="Song")
    for action in ("play_next", "add_queue", "remove_queue"):
        _run(menu, host, action, t)
    assert host.calls == [("next", "a"), ("last", "a"), ("remove", "a")]
    assert flashed == ["Playing next: Song", "Added to queue: Song", "Removed from queue: Song"]


def test_a_queue_action_that_changes_nothing_stays_quiet():
    menu, host, flashed, _ = make()
    host.queue_ok = False
    _run(menu, host, "add_queue", track("a"))
    assert flashed == []


def test_radio_on_another_track_starts_it_first_and_resumes_a_restored_one():
    menu, host, _, radios = make(loaded=False)
    t = track("a")
    host._pending_resume = (t, 42.0)
    _run(menu, host, "radio", t)
    assert host.calls == [("play", "a", 42.0)] and radios == ["a"]


def test_radio_on_the_playing_track_only_changes_up_next():
    menu, host, _, radios = make(loaded=True)
    _run(menu, host, "radio", track("a"))
    assert host.calls == [] and radios == ["a"]


def test_favourite_says_what_happened():
    menu, host, flashed, _ = make()
    host.library = type("L", (), {"ensure_track_ids": staticmethod(lambda: _ids())})()

    async def _ids():
        return set()

    _run(menu, host, "favorite", track("a", title="Song"))
    assert host.calls == [("fav", "a")] and flashed == ["Added to favourites: Song"]


def test_album_and_artist_toggles_need_their_subject():
    menu, host, _, _ = make()
    _run(menu, host, "favorite_album", None, None)
    _run(menu, host, "follow_artist", None, None, None)
    assert host.calls == []
    album = Album(id="al", title="T", artist="A", year=None, tracks_count=1)
    artist = Artist(id="ar", name="N")
    _run(menu, host, "favorite_album", None, album)
    _run(menu, host, "follow_artist", None, None, artist)
    assert host.calls == [("fav_album", "al"), ("follow", "ar")]


def test_go_to_artist_reads_the_artist_from_the_albums_artist_first():
    client = Client({"album": {"artist": {"id": 7}}, "performer": {"id": 9}})
    menu, host, _, _ = make(client)
    _run(menu, host, "artist", track("a"))
    assert host.calls == [("open_artist", "7")]


def test_go_to_artist_without_an_id_or_without_a_network_flashes():
    menu, host, flashed, _ = make(Client({"album": {}}))
    _run(menu, host, "artist", track("a"))
    menu2, host2, flashed2, _ = make(Client(fail=True))
    _run(menu2, host2, "artist", track("a"))
    assert flashed == ["Artist not available"] and flashed2 == ["Couldn't open artist"]
    assert host.calls == host2.calls == []


def test_a_lean_album_asks_for_its_artist():
    album = Album(id="al", title="T", artist="A", year=None, tracks_count=1)
    menu, host, _, _ = make(Client(album_data={"id": "al", "artist": {"id": 5, "name": "A"}}))
    _run(menu, host, "album_artist", None, album)
    assert host.calls == [("open_artist", "5")]


def test_go_to_album_of_an_old_track_looks_the_album_up():
    old = track("a", album_id="")
    menu, host, flashed, _ = make(Client({"album": {"id": 3, "title": "Real"}}))
    _run(menu, host, "album", old)
    assert len(host.pushed) == 1 and host.pushed[0]._album.id == "3" and flashed == []
    menu2, host2, flashed2, _ = make(Client({"album": {}}))
    _run(menu2, host2, "album", old)
    assert host2.pushed == [] and flashed2 == ["No album for this track"]


def test_an_unknown_action_or_a_cancelled_menu_does_nothing():
    menu, host, flashed, _ = make()
    _run(menu, host, None, track("a"))
    _run(menu, host, "bogus", track("a"))
    _run(menu, host, "favorite", None)
    assert host.calls == [] and flashed == []


def test_goto_without_a_track_says_so():
    menu, host, flashed, _ = make()
    menu.goto()
    assert flashed == ["Nothing is playing"] and host.pushed == []
