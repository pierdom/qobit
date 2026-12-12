"""Shift+Up/Down move the highlighted Up Next track in the Playback list; the
cursor stays on it. Runs the real QobitApp headless (``ui_app``)."""

from __future__ import annotations

import asyncio

from album_pages import wait_until

from qobit.qobuz.models import Track
from qobit.ui.screens.queue import QueueView

POOL = [
    Track(id=str(i), title=f"T{i}", artist="A", album="B", album_id="1", duration=60)
    for i in range(6)
]


def test_shift_arrows_move_an_up_next_track_and_the_cursor_follows(ui_app):
    app = ui_app

    def up_next_ids() -> list[str]:
        return [t.id for t in app.up_next]

    async def run():
        async with app.run_test(size=(120, 40)) as pilot:
            app._timeline, app._cursor, app.now_playing = list(POOL), 1, POOL[1]
            app.queue_version += 1
            lv = app.query_one("#queue-list")
            view = app.query_one(QueueView)
            await wait_until(pilot, lambda: len(lv.children) > 5)
            lv.focus()
            await wait_until(pilot, lambda: getattr(lv.highlighted_child, "role", "") == "now")
            # On the playing row the keys do nothing and aren't offered.
            assert not view.check_action("move", (1,))
            await pilot.press("shift+down")
            await pilot.pause()
            assert up_next_ids() == ["2", "3", "4", "5"]

            await pilot.press("down")  # onto T2 (the cursor skips the Up Next rule)
            await wait_until(pilot, lambda: lv.highlighted_child.track is POOL[2])
            assert view.check_action("move", (1,))
            # Two presses in a row move it two places (each finds the track
            # itself, not a row index the list hasn't redrawn yet).
            await pilot.press("shift+down", "shift+down")
            await wait_until(pilot, lambda: up_next_ids() == ["3", "4", "2", "5"])
            await wait_until(pilot, lambda: lv.highlighted_child.timeline_index == 4)
            assert lv.highlighted_child.track is POOL[2]
            assert sum(1 for c in lv.children if c.highlighted) == 1

            await pilot.press("shift+up")
            await wait_until(pilot, lambda: up_next_ids() == ["3", "2", "4", "5"])
            await pilot.press("shift+up", "shift+up")  # the second can't pass the playing track
            await wait_until(pilot, lambda: up_next_ids() == ["2", "3", "4", "5"])
            await pilot.pause(0.1)
            assert up_next_ids() == ["2", "3", "4", "5"] and app._cursor == 1
            await wait_until(pilot, lambda: lv.highlighted_child.timeline_index == 2)
            assert lv.highlighted_child.track is POOL[2]

    asyncio.run(run())
