"""Play reporting (qobuz/reporting.py): what reaches Qobuz when a track
starts and ends. A fake client; no app, no network."""

from __future__ import annotations

import asyncio

from factories import stream

from qobit.qobuz.client import QobuzError
from qobit.qobuz.reporting import MAX_PENDING, PlayReporter


class FakeClient:
    def __init__(self) -> None:
        self.starts: list[dict] = []
        self.ends: list[list[dict]] = []
        self.fail = False
        self.taken = True

    async def user_id(self) -> int:
        return 42

    async def report_streaming_start(self, events):
        if self.fail:
            raise QobuzError("offline")
        self.starts += events

    async def report_streaming_end(self, events, version):
        assert version == "qobit-test"
        if self.fail:
            raise QobuzError("offline")
        self.ends.append(list(events))
        return self.taken


def _reporter(enabled=True):
    client = FakeClient()
    spawned: list = []
    r = PlayReporter(client, spawned.append, "qobit-test", enabled=lambda: enabled)

    def run() -> None:
        while spawned:
            asyncio.run(spawned.pop(0))

    return r, client, run


def _s(blob="b", duration=200.0, format_id=27):
    s = stream("t")
    s.blob, s.duration, s.format_id = blob, duration, format_id
    return s


def _play(r, seconds: float, start: float = 0.0) -> None:
    pos = start
    while pos < start + seconds:
        pos += 0.5
        r.tick(pos)


def test_a_start_is_announced_and_the_listened_time_reported_at_the_end():
    r, client, run = _reporter()
    r.started("123", _s())
    _play(r, 30)
    r.ended()
    run()
    assert [(e["track_id"], e["user_id"], e["format_id"]) for e in client.starts] == [(123, 42, 27)]
    (end,) = client.ends[0]
    assert end["blob"] == "b" and end["duration"] == 30 and end["start_stream"].endswith("Z")
    assert r.pending == []


def test_seeks_and_pauses_are_not_listening():
    r, client, run = _reporter()
    r.started("1", _s())
    _play(r, 10)
    r.tick(150.0)  # a seek forward
    _play(r, 5, start=150.0)
    r.tick(155.0)  # paused: the position stays
    r.tick(20.0)  # a seek back
    r.ended()
    run()
    assert client.ends[0][0]["duration"] == 15


def test_the_next_track_ends_the_last_one_and_capped_at_its_length():
    r, client, run = _reporter()
    r.started("1", _s(duration=8))
    _play(r, 20)  # more than the track: mpv's position overshoots a little
    r.started("2", _s(blob="c"))
    run()
    assert [e["duration"] for e in client.ends[0]] == [8]
    assert [e["track_id"] for e in client.starts] == [1, 2]


def test_nothing_listened_or_no_blob_reports_nothing():
    r, client, run = _reporter()
    r.started("1", _s())
    r.ended()
    r.started("2", _s(blob=""))
    _play(r, 30)
    r.ended()
    run()
    assert client.ends == [] and r.pending == []


def test_plays_wait_while_qobuz_cant_be_reached():
    r, client, run = _reporter()
    client.fail = True
    r.started("1", _s())
    _play(r, 5)
    r.ended()
    run()
    assert len(r.pending) == 1
    client.fail = False
    client.taken = False  # answered, but not "success"
    asyncio.run(r.flush())
    assert len(r.pending) == 1
    client.taken = True
    asyncio.run(r.flush())
    assert r.pending == [] and len(client.ends) == 2


def test_the_queue_is_bounded_and_reset_forgets_it():
    r, client, run = _reporter()
    client.fail = True
    for i in range(MAX_PENDING + 5):
        r.started(str(i + 1), _s())
        _play(r, 1)
    r.ended()
    run()
    assert len(r.pending) == MAX_PENDING
    r.reset()
    assert r.pending == []


def test_repeat_one_announces_the_track_once():
    r, client, run = _reporter()
    for _ in range(3):
        r.started("7", _s())
        _play(r, 2)
    r.ended()
    run()
    assert len(client.starts) == 1 and sum(len(b) for b in client.ends) == 3


def test_off_reports_nothing():
    r, client, run = _reporter(enabled=False)
    r.started("1", _s())
    _play(r, 30)
    r.ended()
    run()
    assert client.starts == [] and client.ends == [] and r.pending == []


def test_the_app_reports_what_it_plays(ui_app):
    """_begin_track starts a play (local, gapless and Connect all go through
    it), position ticks count while playing, and stopping ends it."""
    from album_pages import wait_until
    from factories import track

    app = ui_app
    client = FakeClient()

    async def run():
        async with app.run_test(size=(120, 40)) as pilot:
            app.reporter._client = client
            app.reporter._version = "qobit-test"
            # What else a track start fetches: not this test's business.
            app._fetch_now_playing_album = lambda t: None
            app._verify_signal = lambda gen, stream: None
            app._begin_track(track("5"), _s(), app._play_gen)
            for i in range(1, 21):
                app.playback_pos = i * 0.5
            app.is_paused = True
            for i in range(21, 31):  # paused: not listened, however it moves
                app.playback_pos = i * 0.5
            app.is_playing = False
            await wait_until(pilot, lambda: client.ends)
            assert client.ends[0][0]["duration"] == 10
            assert [e["track_id"] for e in client.starts] == [5]

    asyncio.run(run())
