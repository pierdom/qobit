"""ConnectPlayContext (phase 2): the TUI's queue actions while qobit is the
active Qobuz Connect renderer become server commands with the right
queue_item_ids. The mirror is built through the real queue_changed path;
the renderer's command methods are replaced by recorders."""

from __future__ import annotations

import asyncio

import pytest
from factories import numbered as _track

import qobit.ui.app as app_module
from qobit.connect.proto import qconnect_pb2 as qp
from qobit.connect.queue import ServerQueue
from qobit.qobuz.models import Track
from qobit.ui.play_context import ConnectPlayContext


class _NoOpMediaKeys:
    def __init__(self, *a, **k):
        pass

    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setattr(app_module, "MediaKeys", _NoOpMediaKeys)
    app = app_module.QobitApp()
    c = ConnectPlayContext(app)
    app._connect = c
    c.renderer.active = True
    calls: list[tuple] = []
    for name in (
        "queue_load",
        "queue_insert",
        "queue_add",
        "queue_remove",
        "queue_reorder",
        "queue_replace_upcoming",
        "autoplay_load",
    ):
        monkeypatch.setattr(c.renderer, name, lambda *a, _n=name: calls.append((_n, *a)))

    async def fake_track(tid: int) -> Track:
        return _track(tid)

    monkeypatch.setattr(c, "_track", fake_track)
    c.calls = calls
    c.workers = []  # coroutines the context asked the app to run
    app.run_worker = lambda coro, **kw: c.workers.append(coro)
    app._flash_status = lambda msg, secs=3.0: setattr(app, "_last_flash", msg)
    return c


def _mirror(
    c: ConnectPlayContext,
    tracks: list[int],
    current: int,
    autoplay: list[int] = (),
    autoplay_mode: bool = False,
):
    """Server queue: tracks get item ids 10, 11, …; autoplay 50, 51, …"""
    q = ServerQueue()
    q.set_state(
        qp.SrvrCtrlQueueState(
            queue_version=qp.QueueVersion(major=3, minor=1),
            tracks=[
                qp.QueueTrackRef(queue_item_id=10 + i, track_id=t) for i, t in enumerate(tracks)
            ],
            autoplay_tracks=[
                qp.QueueTrackRef(queue_item_id=50 + i, track_id=t) for i, t in enumerate(autoplay)
            ],
            autoplay_mode=autoplay_mode,
        )
    )
    c.renderer.queue = q
    c.renderer.item_id = 10 + current
    asyncio.run(c.queue_changed(q, 10 + current))


def test_mirror_is_the_play_context_with_cursor_on_current(ctx):
    _mirror(ctx, [1, 2, 3, 4], current=1)
    assert [t.id for t in ctx.app._timeline] == ["1", "2", "3", "4"]
    assert ctx.app._cursor == 1 and ctx.app._ctx is ctx


def test_play_next_inserts_after_the_current_item(ctx):
    _mirror(ctx, [1, 2, 3], current=1)
    assert ctx.app.queue_next(_track(99)) is True
    assert ctx.calls == [("queue_insert", [99], 11)]


def test_add_to_queue_appends(ctx):
    _mirror(ctx, [1, 2], current=0)
    ctx.app.queue_last(_track(99))
    assert ctx.calls == [("queue_add", [99])]


def test_remove_targets_the_exact_row_even_when_the_song_is_queued_twice(ctx):
    _mirror(ctx, [1, 7, 2, 7], current=0)  # song 7 at item 11 and item 13
    second_seven = ctx.app._timeline[3]
    assert second_seven is not ctx.app._timeline[1]  # one object per row
    assert ctx.app.remove_from_queue(second_seven) is True
    assert ctx.calls == [("queue_remove", [13])]


def test_autoplay_rows_are_read_only(ctx):
    _mirror(ctx, [1, 2], current=0, autoplay=[88])
    auto_row = ctx.app._timeline[2]
    assert ctx.app.remove_from_queue(auto_row) is False
    assert ctx.calls == [] and "Autoplay" in ctx.app._last_flash


def test_move_down_reorders_after_the_next_item(ctx):
    _mirror(ctx, [1, 2, 3, 4], current=0)  # items 10 (playing), 11, 12, 13
    assert ctx.app.move_in_queue(ctx.app._timeline[1], 1) is True
    assert ctx.calls == [("queue_reorder", [11], 12)]


def test_move_up_reorders_after_the_item_two_above(ctx):
    _mirror(ctx, [1, 2, 3, 4], current=0)
    ctx.app.move_in_queue(ctx.app._timeline[3], -1)  # 13 goes after 11
    _mirror(ctx, [1, 2, 3, 4], current=0)  # the echo's rebuild
    ctx.app.move_in_queue(ctx.app._timeline[2], -1)  # 12 goes after 10, the playing one
    assert ctx.calls == [("queue_reorder", [13], 11), ("queue_reorder", [12], 10)]


def test_a_move_waits_for_the_last_one_to_reach_the_mirror(ctx, monkeypatch):
    """Computed from the old order, a second quick move would name the wrong
    anchor (down then up would send the track to the front)."""
    import qobit.ui.play_context as pc

    now = [100.0]
    monkeypatch.setattr(pc.time, "monotonic", lambda: now[0])
    _mirror(ctx, [1, 2, 3, 4], current=0)
    assert ctx.app.move_in_queue(ctx.app._timeline[2], 1) is True
    assert ctx.app.move_in_queue(ctx.app._timeline[2], -1) is False  # still the old order
    _mirror(ctx, [1, 2, 4, 3], current=0)  # the echo's rebuild (ids by position)
    assert ctx.app.move_in_queue(ctx.app._timeline[3], -1) is True
    now[0] += pc.ECHO_TIMEOUT_S  # no rebuild came: don't wait for ever
    assert ctx.app.move_in_queue(ctx.app._timeline[1], 1) is True
    assert ctx.calls == [
        ("queue_reorder", [12], 13),
        ("queue_reorder", [13], 11),
        ("queue_reorder", [11], 12),
    ]


def test_move_up_with_nothing_playing_goes_to_the_front(ctx):
    _mirror(ctx, [1, 2, 3], current=0)
    ctx.app._cursor = -1  # nothing current: the whole queue is Up Next
    ctx.app.move_in_queue(ctx.app._timeline[1], -1)
    assert ctx.calls == [("queue_reorder", [11], None)]


def test_move_never_crosses_into_autoplay_or_past_the_playing_track(ctx):
    _mirror(ctx, [1, 2, 3], current=0, autoplay=[88])
    tl = ctx.app._timeline
    assert ctx.app.move_in_queue(tl[2], 1) is False  # onto the autoplay row
    assert ctx.app.move_in_queue(tl[3], -1) is False  # the autoplay row itself
    assert ctx.app.move_in_queue(tl[1], -1) is False  # above the playing track
    assert ctx.calls == [] and "Autoplay" in ctx.app._last_flash


def test_a_shuffled_server_queue_is_not_reordered(ctx):
    """insert_after names an item in the queue's own order, which isn't the
    play order while the server shuffles."""
    _mirror(ctx, [1, 2, 3], current=0)
    ctx.renderer.queue.shuffle = True
    assert ctx.app.move_in_queue(ctx.app._timeline[1], 1) is False
    assert ctx.calls == [] and "shuffled" in ctx.app._last_flash


def test_clear_up_next_spares_autoplay_and_clear_history_takes_the_past(ctx):
    _mirror(ctx, [1, 2, 3, 4], current=1, autoplay=[88])
    ctx.app.clear_queue()
    ctx.app.clear_history()
    assert ctx.calls == [("queue_remove", [12, 13]), ("queue_remove", [10])]


def test_playing_from_the_library_loads_a_new_server_queue(ctx):
    _mirror(ctx, [1, 2], current=0)
    asyncio.run(ctx.load(_track(5), [_track(6), _track(7)], 0.0))
    assert ctx.calls == [("queue_load", [5, 6, 7], 0)]


def test_reselecting_the_current_track_resumes_instead_of_reloading(ctx, monkeypatch):
    _mirror(ctx, [1, 2], current=0)
    toggled = []

    async def fake_toggle():
        toggled.append(True)

    monkeypatch.setattr(ctx.renderer, "toggle_pause", fake_toggle)
    ctx.renderer.state = qp.PLAYING_STATE_PAUSED
    asyncio.run(ctx.load(_track(1), None, 0.0))
    assert toggled == [True] and ctx.calls == []


def test_song_radio_replaces_up_next(ctx):
    _mirror(ctx, [1, 2, 3], current=0)
    assert ctx.replace_upcoming([_track(41), _track(42)]) is True
    assert ctx.calls == [("queue_replace_upcoming", [41, 42])]


# ── autoplay (phase 3): qobit fills it, as a controlling app would ──────────


def _radio(ctx, monkeypatch, ids=(77, 78)):
    seeds: list[str] = []

    async def fetch(seed):
        seeds.append(seed.id)
        return [_track(i) for i in ids]

    monkeypatch.setattr(ctx.app, "_fetch_radio", fetch)
    return seeds


def _run_workers(ctx) -> None:
    while ctx.workers:
        asyncio.run(ctx.workers.pop(0))


def test_the_last_track_with_autoplay_on_loads_radio_suggestions_once(ctx, monkeypatch):
    seeds = _radio(ctx, monkeypatch)
    _mirror(ctx, [1, 2], current=1, autoplay_mode=True)
    _run_workers(ctx)
    assert seeds == ["2"] and ctx.calls == [("autoplay_load", [77, 78])]
    _mirror(ctx, [1, 2], current=1, autoplay_mode=True)  # another rebuild, same track
    _run_workers(ctx)
    assert len(ctx.calls) == 1


def test_no_autoplay_fill_when_it_is_off_lined_up_or_repeating(ctx, monkeypatch):
    from qobit.connect.queue import LOOP_ALL

    seeds = _radio(ctx, monkeypatch)
    _mirror(ctx, [1, 2], current=1)  # autoplay off
    _mirror(ctx, [1, 2], current=0, autoplay_mode=True)  # tracks still queued
    _mirror(ctx, [1, 2], current=1, autoplay=[88], autoplay_mode=True)  # already lined up
    ctx.renderer.loop = LOOP_ALL
    _mirror(ctx, [1, 3], current=1, autoplay_mode=True)  # repeat keeps it going
    _run_workers(ctx)
    assert seeds == [] and ctx.calls == []


def test_the_switch_and_the_shown_mode_are_the_servers(ctx, monkeypatch):
    _radio(ctx, monkeypatch)
    sent: list[bool] = []
    monkeypatch.setattr(ctx.renderer, "set_autoplay", sent.append)
    monkeypatch.setattr(ctx.app, "_flash_status", lambda msg, secs=3.0: None)
    ctx.app.radio_mode = False
    ctx.app.action_toggle_radio_mode()
    assert sent == [True] and ctx.app.radio_mode is False  # the local setting stays
    _mirror(ctx, [1, 2], current=0, autoplay=[88, 89], autoplay_mode=True)
    ctx.modes_changed()
    assert ctx.app.connect_autoplay is True and ctx.app.autoplay_count == 2
