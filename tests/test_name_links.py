"""Artist and album names that open their page on a click: the Now Playing
panel's artist and album, and the album panel's artist (plain on that
artist's own page). Runs the real QobitApp headless (``ui_app``)."""

from __future__ import annotations

import asyncio

from album_pages import ARTIST, open_album, quiet, stub_album_client, wait_until

from qobit.qobuz.models import Track
from qobit.ui.screens.now_playing import NowPlayingHero

TRACK = Track(
    id="7", title="So What", artist="Miles Davis", album="Kind of Blue", album_id="a1", duration=60
)


def _x_of(app, widget, text: str) -> tuple[int, int] | None:
    """Screen cell of ``text`` on ``widget``'s first row, as drawn."""
    y = widget.region.y
    line = app.screen._compositor.render_strips()[y].text
    x = line.find(text, widget.region.x)
    return (x + 1, y) if x >= 0 else None


async def _click_text(app, pilot, widget, text: str) -> None:
    await quiet(pilot)  # the panes move as the lyrics column appears
    await wait_until(pilot, lambda: _x_of(app, widget, text) is not None)
    await pilot.click(offset=_x_of(app, widget, text))


def test_the_now_playing_artist_and_album_open_their_pages(ui_app):
    app = ui_app
    chosen: list[tuple[str, str]] = []
    app.menu.choose = lambda kind, track, *a, **k: chosen.append((kind, track.id))

    async def run():
        async with app.run_test(size=(160, 48)) as pilot:
            app._timeline, app._cursor, app.now_playing = [TRACK], 0, TRACK
            hero = app.query_one(NowPlayingHero)
            await wait_until(pilot, lambda: hero.region.width > 0)
            await _click_text(app, pilot, hero.query_one(".hero-artist"), "Miles Davis")
            await wait_until(pilot, lambda: chosen == [("artist", "7")])
            await _click_text(app, pilot, hero.query_one(".hero-album"), "Kind of Blue")
            await wait_until(pilot, lambda: chosen == [("artist", "7"), ("album", "7")])

    asyncio.run(run())


def test_the_album_panel_artist_opens_the_artist_except_on_their_page(ui_app):
    app = ui_app
    stub_album_client(app)
    opened: list[str] = []
    app.open_artist = opened.append

    async def run():
        async with app.run_test(size=(140, 40)) as pilot:
            panel, _ = await open_album(app, pilot, "page")
            sub = panel.query_one(".detail-sub")
            await _click_text(app, pilot, sub, ARTIST["name"])
            await wait_until(pilot, lambda: opened == [ARTIST["id"]])

            app.pop_screen()
            panel, _ = await open_album(app, pilot, "artist-page")
            assert "@click" not in panel._artist_text(panel.album)  # already there
            await _click_text(app, pilot, panel.query_one(".detail-sub"), ARTIST["name"])
            await pilot.pause(0.1)
            assert opened == [ARTIST["id"]]

    asyncio.run(run())
