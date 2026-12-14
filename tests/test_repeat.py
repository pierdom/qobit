"""Repeat (`E`): off, all (the list starts over), one (the track again at its
natural end; the next key still moves on). Local playback through
LocalPlayContext; under Qobuz Connect the server's loop mode (see
test_connect.py for the renderer side)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from album_pages import wait_until
from factories import numbered as _track

import qobit.ui.app as app_module
from qobit import config
from qobit.connect.queue import LOOP_ALL, LOOP_ONE


class _NoOpMediaKeys:
    def __init__(self, *a, **k):
        pass

    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(app_module, "MediaKeys", _NoOpMediaKeys)
    a = app_module.QobitApp()
    a.played = []

    async def do_play(track, start=0.0):
        a.played.append(track.id)

    async def no_radio(seed):
        pytest.fail("repeat comes before endless radio")

    monkeypatch.setattr(a, "_do_play", do_play)
    monkeypatch.setattr(a, "_fetch_radio", no_radio)
    monkeypatch.setattr(app_module, "set_repeat", lambda mode: None)
    return a


def _load(app, n: int, cursor: int) -> None:
    app._timeline = [_track(i) for i in range(1, n + 1)]
    app._cursor = cursor


def _advance(app, natural: bool = True) -> None:
    asyncio.run(app._local_ctx.advance(natural))


def test_off_stops_at_the_end(app):
    _load(app, 3, 2)
    assert app.next_index() is None and app.next_track() is None
    _advance(app)
    assert app.played == [] and app._cursor == 2


def test_all_starts_the_list_over_and_comes_before_endless_radio(app):
    _load(app, 3, 2)
    app.repeat, app.radio_mode = "all", True
    assert app.next_track().id == "1"
    _advance(app)
    assert app.played == ["1"] and app._cursor == 0
    assert [t.id for t in app.up_next] == ["2", "3"]  # the whole list again


def test_one_plays_the_track_again_but_the_next_key_moves_on(app):
    _load(app, 3, 1)
    app.repeat = "one"
    before = app.queue_version
    assert app.next_track().id == "2"  # what gapless queues behind it
    _advance(app)
    assert app.played == ["2"] and app._cursor == 1 and app.queue_version > before
    _advance(app, natural=False)  # the next key
    assert app.played == ["2", "3"] and app._cursor == 2
    _advance(app, natural=False)  # and at the end it wraps, like all
    assert app.played == ["2", "3", "1"] and app._cursor == 0


def test_gapless_stepping_on_by_itself_follows_the_same_rule(app, monkeypatch):
    """mpv moving on to the queued track: repeat-one keeps the cursor, all
    wraps (step_to_next, from GaplessQueue.on_transition)."""
    monkeypatch.setattr(app, "_begin_track", lambda *a: None)
    _load(app, 3, 1)
    app.repeat = "one"
    app.step_to_next(app._timeline[1], None)
    assert app._cursor == 1
    app.repeat = "all"
    app._cursor = 2
    app.step_to_next(app._timeline[0], None)
    assert app._cursor == 0


def test_the_key_cycles_and_saves(app, monkeypatch):
    saved: list[str] = []
    monkeypatch.setattr(app_module, "set_repeat", saved.append)
    monkeypatch.setattr(app, "_flash_status", lambda msg, secs=3.0: None)
    for _ in range(3):
        app.action_cycle_repeat()
    assert saved == ["all", "one", "off"] and app.repeat == "off"


def test_under_connect_the_key_sets_the_servers_mode_not_the_setting(app, monkeypatch):
    monkeypatch.setattr(app, "_flash_status", lambda msg, secs=3.0: None)
    sent: list[str] = []
    app._connect = SimpleNamespace(
        active=True, session=SimpleNamespace(stop=lambda: None), set_repeat=sent.append
    )
    app.connect_repeat = "all"  # what the server says
    app.action_cycle_repeat()
    assert sent == ["one"] and app.repeat == "off"


def test_the_saved_setting_survives_and_rejects_nonsense(monkeypatch):
    stored: dict = {}
    monkeypatch.setattr(config, "load", lambda: dict(stored))
    monkeypatch.setattr(config, "save", lambda cfg: stored.update(cfg))
    assert config.get_repeat() == "off"
    config.set_repeat("one")
    assert config.get_repeat() == "one"
    stored["repeat"] = "sideways"
    assert config.get_repeat() == "off"


def test_the_connect_context_shows_the_servers_modes(monkeypatch):
    from qobit.ui.play_context import ConnectPlayContext

    monkeypatch.setattr(app_module, "MediaKeys", _NoOpMediaKeys)
    a = app_module.QobitApp()
    ctx = ConnectPlayContext(a)
    ctx.renderer.loop = LOOP_ONE
    ctx.renderer.queue.shuffle = True
    ctx.modes_changed()
    assert a.connect_repeat == "one" and a.connect_shuffle is True
    sent: list[int] = []
    monkeypatch.setattr(ctx.renderer, "set_loop", sent.append)
    ctx.set_repeat("all")
    assert sent == [LOOP_ALL]


def test_the_transport_shows_the_mode_in_use(ui_app):
    """Local: the user's settings. Under Connect: the server's, whatever the
    local ones say."""
    app = ui_app

    async def run():
        async with app.run_test(size=(140, 30)) as pilot:
            bar = app.screen_stack[0].query_one("TransportBar")
            app.repeat = "one"
            await wait_until(pilot, lambda: "[ ↻ REPEAT ONE ]" in bar.border_title)
            app.connect_state, app.connect_repeat, app.connect_shuffle = "active", "all", True
            await wait_until(
                pilot, lambda: "[ ↻ REPEAT ]" in bar.border_title and "SHUFFLE" in bar.border_title
            )
            app.connect_repeat = "off"
            await wait_until(pilot, lambda: "REPEAT" not in bar.border_title)

    asyncio.run(run())
