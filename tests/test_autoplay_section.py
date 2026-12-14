"""Under Qobuz Connect, autoplay tracks (the last of Up Next) sit under their
own "Autoplay" rule in the Playback list. Real QobitApp headless (ui_app)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from album_pages import wait_until

from qobit.qobuz.models import Track
from qobit.ui.screens.timeline import SectionHeader, TimelineRow

POOL = [
    Track(id=str(i), title=f"T{i}", artist="A", album="B", album_id="1", duration=60)
    for i in range(5)
]


def test_autoplay_tracks_get_their_own_rule(ui_app):
    app = ui_app

    async def run():
        async with app.run_test(size=(120, 40)) as pilot:
            app._connect = SimpleNamespace(
                active=True, autoplay_count=2, session=SimpleNamespace(stop=lambda: None)
            )
            app._timeline, app._cursor, app.now_playing = list(POOL), 0, POOL[0]
            app.queue_version += 1
            lv = app.query_one("#queue-list")

            def layout() -> list[str]:
                return [
                    c.section if isinstance(c, SectionHeader) else c.track.id
                    for c in lv.children
                    if isinstance(c, (SectionHeader, TimelineRow))
                ]

            await wait_until(
                pilot, lambda: layout() == ["0", "Up Next", "1", "2", "Autoplay", "3", "4"]
            )
            app._connect.autoplay_count = 0  # consumed or cleared
            app.queue_version += 1
            await wait_until(pilot, lambda: layout() == ["0", "Up Next", "1", "2", "3", "4"])

    asyncio.run(run())
