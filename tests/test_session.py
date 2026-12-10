"""qobit.session: what a restart brings back. No app."""

from __future__ import annotations

from factories import track as _t

from qobit import session, store


def test_nothing_saved_is_nothing_restored():
    assert session.load() is None


def test_the_queue_and_the_last_track_round_trip():
    timeline = [_t("a"), _t("b"), _t("c")]
    session.save_queue(timeline, 1)
    session.save_player(timeline[1], 42.5, 200.0)
    got = session.load()
    assert got is not None
    assert [t.id for t in got.timeline] == ["a", "b", "c"]
    assert got.cursor == 1 and got.track.id == "b"
    assert (got.position, got.duration) == (42.5, 200.0)


def test_a_queue_alone_comes_back_without_a_track():
    session.save_queue([_t("a"), _t("b")], 0)
    got = session.load()
    assert got is not None and got.track is None and got.cursor == 0
    assert (got.position, got.duration) == (0.0, 0.0)


def test_the_last_track_wins_when_the_two_files_disagree():
    session.save_queue([_t("a"), _t("b")], 0)  # saved before the track changed
    session.save_player(_t("z"), 7.0, 200.0)
    got = session.load()
    assert got is not None
    assert [t.id for t in got.timeline] == ["z"] and got.cursor == 0 and got.track.id == "z"


def test_a_cursor_that_points_past_the_queue_is_a_disagreement_too():
    session.save_queue([_t("a")], 0)
    store.save(session.QUEUE_FILE, {"timeline": [{"id": "a"}], "cursor": 5})
    session.save_player(_t("a"), 1.0, 200.0)
    got = session.load()
    assert got is not None and [t.id for t in got.timeline] == ["a"] and got.cursor == 0


def test_one_bad_row_empties_the_whole_queue():
    store.save(session.QUEUE_FILE, {"timeline": [{"bogus": 1}], "cursor": 0})
    assert session.load_queue() == ([], -1)
    assert session.load() is None


def test_a_cursor_out_of_range_or_of_the_wrong_type_is_dropped():
    session.save_queue([_t("a")], 0)
    data = store.load(session.QUEUE_FILE)
    for bad in (3, -2, "0", None):
        store.save(session.QUEUE_FILE, {**data, "cursor": bad})
        assert session.load_queue() == ([], -1)


def test_a_missing_duration_falls_back_to_the_tracks_length():
    session.save_queue([_t("a", duration=321)], 0)
    store.save(
        session.PLAYER_FILE,
        {"track": store.load(session.QUEUE_FILE)["timeline"][0], "position": 9},
    )
    got = session.load()
    assert got is not None and got.duration == 321.0 and got.position == 9.0


def test_no_track_writes_nothing_so_the_previous_one_survives():
    session.save_player(_t("a"), 5.0, 200.0)
    session.save_player(None, 0.0, 0.0)
    assert store.load(session.PLAYER_FILE)["track"]["id"] == "a"


def test_a_corrupt_player_file_still_restores_the_queue():
    session.save_queue([_t("a"), _t("b")], 1)
    store.save(session.PLAYER_FILE, {"track": {"bogus": 1}})
    got = session.load()
    assert got is not None and got.track is None and got.cursor == 1
