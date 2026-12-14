"""The Playback tab's now-playing panel: art, metadata, lamp and artist bio."""

from __future__ import annotations

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.content import Content
from textual.events import Resize
from textual.widget import Widget
from textual.widgets import Label, Static
from textual_image.widget import TGPImage

from ...qobuz.models import Track
from .._now_playing import heart_suffix
from .._utils import link, link_css, markup_escape, qapp, strip_html
from ..widgets.art import Art, load_cover, square_width
from ..widgets.transport import signal_parts

# Now Playing panel rows: border + padding, then the text under the cover
# (title, artist, album + gap, genre/label, resolution + gap, lamp) and the
# gap below the cover. The cover gets what's left, up to _ART_ROWS.
_CHROME_ROWS = 4
_TEXT_ROWS = 9
_ART_ROWS = 16
_ART_MIN_ROWS = 4


class NowPlayingHero(Widget):
    """Large now-playing focal panel: album art, rich metadata, artist bio.

    The Queue page's right pane. Self-wires to QobitApp reactives on mount (the
    same pattern as TransportBar) so it stays live wherever it's mounted. ``f``
    toggles the now-playing track's favourite state when the panel is focused.
    No progress bar — the always-on transport bar at the bottom owns playback
    position/seek; the hero fills its space with the artist biography instead."""

    can_focus = True
    BINDINGS = [
        Binding("f", "toggle_favorite", "Favourite", show=False),
        Binding("up", "scroll_up", "Scroll up", show=False),
        Binding("down", "scroll_down", "Scroll down", show=False),
        Binding("pageup", "scroll_page_up", "Page up", show=False),
        Binding("pagedown", "scroll_page_down", "Page down", show=False),
    ]

    _favorite: bool = False

    DEFAULT_CSS = """
    NowPlayingHero {
        width: 1fr;
        height: 1fr;
        /* Round like every other panel in qobit. */
        border: round $accent 40%;
        layout: vertical;
        align-horizontal: center;
        padding: 1 2;
    }
    NowPlayingHero:focus {
        border: round $accent;
        border-subtitle-color: $qobit-accent-text;
    }
    NowPlayingHero {
        border-subtitle-color: $qobit-muted;
        border-subtitle-align: right;
    }
    NowPlayingHero #hero-art-row {
        width: 1fr;
        height: 16;
        align: center middle;
        margin-bottom: 1;
        display: none;
    }
    NowPlayingHero #hero-art { width: 32; height: 16; }
    /* Whenever a track is loaded, also paused or restored after a restart. */
    NowPlayingHero.-has-track #hero-art-row { display: block; }
    /* Too short for a recognisable cover (see _fit_art): text only. */
    NowPlayingHero.-has-track.-no-art #hero-art-row { display: none; }
    NowPlayingHero .hero-title {
        width: 1fr; text-align: center; text-style: bold; color: $qobit-accent-text;
    }
    NowPlayingHero .hero-artist {
        width: 1fr; text-align: center; color: $qobit-accent-text;
    }
    NowPlayingHero .hero-album {
        width: 1fr; text-align: center; color: $qobit-accent-text; margin-top: 1;
    }
    /* $qobit-muted, not a fainter accent: $accent 45% was 2.8–3.2:1. */
    NowPlayingHero .hero-meta {
        width: 1fr; text-align: center; color: $qobit-muted;
    }
    NowPlayingHero .hero-quality {
        width: 1fr; text-align: center; color: $qobit-accent-text; margin-top: 1;
    }
    NowPlayingHero .hero-lamp { width: 1fr; text-align: center; }
    /* One line each, cut with an ellipsis: a centred line that wrapped
       ("Alternativa & Indie · Recordings" / "Catalogue") read as two items. */
    NowPlayingHero Label { text-wrap: nowrap; text-overflow: ellipsis; }
    NowPlayingHero #hero-bio {
        width: 1fr; height: 1fr; margin-top: 1; scrollbar-size-vertical: 1;
    }
    NowPlayingHero .hero-bio {
        width: 1fr; color: $qobit-muted; text-align: left;
    }
    """ + link_css(
        "NowPlayingHero .hero-artist, NowPlayingHero .hero-album",
        "$qobit-accent-text",
        "$qobit-accent-text",
    )

    def compose(self) -> ComposeResult:
        with Horizontal(id="hero-art-row"):
            yield Art(id="hero-art")
        yield Label("", classes="hero-title")
        # A click on the artist or the album opens its page.
        yield Label("", classes="hero-artist")
        yield Label("", classes="hero-album")
        yield Label("", classes="hero-meta", markup=False)
        yield Label("", classes="hero-quality", markup=False)
        yield Label("", classes="hero-lamp", markup=False)
        with VerticalScroll(id="hero-bio", can_focus=False):
            yield Static("", classes="hero-bio", markup=False)

    def on_mount(self) -> None:
        self._fit_art(self.size.height)
        app = qapp(self)
        self.watch(app, "now_playing", self._on_now_playing, init=True)
        self.watch(app, "is_playing", self._on_is_playing, init=True)
        self.watch(app, "now_playing_album", self._on_details, init=True)
        self.watch(app, "now_playing_bio", self._on_bio, init=True)
        self.watch(app, "quality_label", self._on_quality, init=True)
        self.watch(app, "signal", self._on_quality, init=False)
        self.watch(app, "volume", self._on_quality, init=False)
        # After the refresh: theme_variables lag the theme reactive (see
        # TransportBar._on_theme).
        self.watch(app, "theme", self._on_theme_changed, init=False)
        # toggle_favorite bumps queue_version: keeps the heart right when the
        # track is (un)favourited from a list or the `i` menu.
        self.watch(app, "queue_version", self._on_queue_version, init=False)

    def _on_theme_changed(self, _: str) -> None:
        self.call_after_refresh(self._on_quality)

    def _on_queue_version(self, _: int) -> None:
        self._refresh_favorite()

    def on_resize(self, event: Resize) -> None:
        self._fit_art(event.size.height)

    def _fit_art(self, height: int) -> None:
        """Size the cover to what the panel has left after its text, up to
        _ART_ROWS: at a fixed 16 rows it pushed the resolution and the lamp
        out of a short panel. Below _ART_MIN_ROWS the cover hides."""
        rows = max(0, min(_ART_ROWS, height - _CHROME_ROWS - _TEXT_ROWS))
        self.set_class(rows < _ART_MIN_ROWS, "-no-art")
        if rows < _ART_MIN_ROWS:
            return
        self.query_one("#hero-art-row").styles.height = rows
        art = self.query_one(TGPImage)
        art.styles.height = rows
        square_width(art, rows)

    # ── reactive watchers ─────────────────────────────────────────────────────

    def _on_now_playing(self, track: Track | None) -> None:
        self.set_class(bool(track), "-has-track")
        if track:
            self.query_one(Art).placeholder = track.album or ""
        if track and track.image_url:
            self._fetch_art(track.image_url)
        self._refresh_favorite()
        self._render_meta()

    def _on_is_playing(self, playing: bool) -> None:
        self.set_class(playing, "-playing")

    def _on_details(self, _: object) -> None:
        self._render_meta()

    def _on_quality(self, _: object = None) -> None:
        # The transport's readout, a line each (one line didn't fit the panel).
        lamp, quality = signal_parts(qapp(self))
        self.query_one(".hero-lamp", Label).update(lamp or "")
        self.query_one(".hero-quality", Label).update(quality or "")

    def _on_bio(self, bio: str) -> None:
        self.query_one(".hero-bio", Static).update(strip_html(bio) if bio else "")
        self.query_one("#hero-bio", VerticalScroll).scroll_home(animate=False)

    # ── metadata render ───────────────────────────────────────────────────────

    def _render_meta(self) -> None:
        app = qapp(self)
        t = app.now_playing
        if not t:
            self.query_one(".hero-title", Label).update("No media playing")
            for cls in (".hero-artist", ".hero-album", ".hero-meta", ".hero-quality", ".hero-lamp"):
                self.query_one(cls, Label).update("")
            return

        heart = heart_suffix(self._favorite)
        self.query_one(".hero-title", Label).update(Content.assemble(t.display_title, heart))
        self.query_one(".hero-artist", Label).update(link(t.artist, "app.open_playing('artist')"))

        album = app.now_playing_album
        album_parts = [link(t.album, "app.open_playing('album')")]
        if album and album.year:
            album_parts.append(markup_escape(str(album.year)))
        self.query_one(".hero-album", Label).update("  ·  ".join(p for p in album_parts if p))

        meta_parts = [b for b in (album.genre, album.label) if b] if album else []
        self.query_one(".hero-meta", Label).update("  ·  ".join(meta_parts))

    @work
    async def _refresh_favorite(self) -> None:
        app = qapp(self)
        t = app.now_playing
        if not t:
            return
        ids = await app.library.ensure_track_ids()
        if self.is_attached and app.now_playing is t:
            self._favorite = str(t.id) in ids
            self._render_meta()

    def action_scroll_up(self) -> None:
        self.query_one("#hero-bio", VerticalScroll).scroll_up(animate=False)

    def action_scroll_down(self) -> None:
        self.query_one("#hero-bio", VerticalScroll).scroll_down(animate=False)

    def action_scroll_page_up(self) -> None:
        self.query_one("#hero-bio", VerticalScroll).scroll_page_up(animate=False)

    def action_scroll_page_down(self) -> None:
        self.query_one("#hero-bio", VerticalScroll).scroll_page_down(animate=False)

    async def action_toggle_favorite(self) -> None:
        app = qapp(self)
        t = app.now_playing
        if not t:
            return
        self._favorite = await app.toggle_favorite(t)
        if self.is_attached:
            self._render_meta()

    @work(exclusive=True, group="_fetch_art")  # a newer request cancels a stale one
    async def _fetch_art(self, url: str) -> None:
        await load_cover(self, url)
