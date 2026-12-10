"""The Playback timeline's rows: a section rule (Recently Played, Up Next) and
one track (history, now playing or Up Next)."""

from __future__ import annotations

import contextlib
from typing import Literal

from rich.text import Text
from textual.app import ComposeResult
from textual.content import Content
from textual.css.query import NoMatches
from textual.events import Resize
from textual.widgets import Label, ListItem

from ...qobuz.models import Track
from .._now_playing import (
    GUTTER_NUM,
    gutter,
    heart_suffix,
    meta_indent,
    plain_if_highlighted,
    playing_content,
    playing_icon,
    track_live,
)

# One gutter for the whole timeline (↺ history, ▶ now, numbered Up Next), so
# every row's text starts in the same column.
_GUTTER = GUTTER_NUM


def _meta(t: Track) -> str:
    return f"{meta_indent(_GUTTER)}{t.album}"


def total_time(tracks: list[Track]) -> str:
    """Playing time of ``tracks`` (m:ss, h:mm:ss from an hour), "" if unknown."""
    secs = sum(t.duration for t in tracks)
    h, rest = divmod(secs, 3600)
    m, sec = divmod(rest, 60)
    return "" if not secs else f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


class SectionHeader(ListItem):
    """A non-selectable, full-width divider labelling a queue section.

    The rule spans the list width (recomputed on resize) with the title on the
    left and an optional count on the right: ``── Up Next ──────── 35 ──``.
    ``set_count`` updates it in place (the list is reconciled, not rebuilt)."""

    DEFAULT_CSS = """
    /* No background: the rule is the divider. A $surface band showed only in
       the 1-col padding at each end under a transparent background (the
       Label goes ansi_default there), and lists sit on their panel anyway. */
    SectionHeader { height: 1; padding: 0 1; background: transparent; }
    SectionHeader.-spaced { margin-top: 1; }
    SectionHeader Label { width: 1fr; color: $qobit-accent-text; text-style: bold; }
    """

    # Arbitrary placeholder width for the single frame between compose() (no
    # layout info yet) and the on_resize that always follows once this row is
    # actually laid out — never shown long enough to need to be exact.
    _INITIAL_WIDTH_GUESS = 56

    def __init__(self, title: str, count: int | None = None, spaced: bool = False) -> None:
        super().__init__(disabled=True)
        self.section = title
        self._count = count
        self.total_time = ""
        self._width = self._INITIAL_WIDTH_GUESS
        self.set_class(spaced, "-spaced")

    def compose(self) -> ComposeResult:
        yield Label(self._line(self._width))

    def on_resize(self, event: Resize) -> None:
        # event.size is the border-box width; subtract our own horizontal padding
        # to get the Label's actual content width.
        pad = self.styles.padding.left + self.styles.padding.right
        self._width = event.size.width - pad
        self.query_one(Label).update(self._line(self._width))

    def set_count(self, count: int, spaced: bool, total: str = "") -> None:
        self.set_class(spaced, "-spaced")
        if (count, total) == (self._count, self.total_time):
            return
        self._count, self.total_time = count, total
        with contextlib.suppress(NoMatches):
            self.query_one(Label).update(self._line(self._width))

    def _line(self, width: int) -> Text:
        # Uppercase rule: the timeline reads as a console readout.
        left = f"── {self.section.upper()} "
        if self._count is None:
            right = "──"
        else:
            right = f" {self._count}{'  ·  ' + self.total_time if self.total_time else ''} ──"
        # `width` is the Label's content width; -1 leaves slack for the list's
        # scrollbar gutter so the rule never wraps onto a second line.
        fill = max(2, width - len(left) - len(right) - 1)
        return Text(left + "─" * fill + right, no_wrap=True, overflow="crop")


Role = Literal["history", "now", "next"]


class TimelineRow(ListItem):
    """One track of the Playback timeline. Its ``role`` says where it sits:
    ``history`` (Recently Played, muted ``↺``), ``now`` (accent, ▶/⏸) or
    ``next`` (Up Next, numbered). ``configure`` changes role, number, heart
    and pause state in place, so when a track ends the same row just moves
    from Up Next to now to history instead of the list being rebuilt."""

    DEFAULT_CSS = """
    TimelineRow { height: 2; padding: 0 1; }
    TimelineRow Label { width: 1fr; }
    TimelineRow.-next .row-title { text-style: bold; }
    TimelineRow.-next .row-meta { color: $qobit-muted; }
    TimelineRow.-history .row-title { color: $qobit-muted; }
    TimelineRow.-history .row-meta { color: $qobit-muted; }  /* 60% was 4.1–4.3:1 */
    /* Accent text in its readable variant ($qobit-accent-text: darker in a
       light theme), on a tint that's none in ANSI themes (they can't blend). */
    TimelineRow.-now { background: $qobit-now; }
    TimelineRow.-now .row-title { text-style: bold; color: $qobit-accent-text; }
    TimelineRow.-now .row-meta { color: $qobit-accent-text; }
    """

    role: Role | None = None  # set by the first configure()
    timeline_index: int = 0

    def __init__(self, track: Track) -> None:
        super().__init__()
        self.track = track
        self._number = 0
        self._favorite = False
        self._is_paused = False
        self._width = 0  # the title line's width, once laid out (see _with_time)

    def configure(
        self,
        role: Role,
        *,
        timeline_index: int,
        number: int = 0,
        favorite: bool = False,
        paused: bool = False,
    ) -> None:
        self.timeline_index = timeline_index
        if (role, number, favorite, paused) == (
            self.role,
            self._number,
            self._favorite,
            self._is_paused,
        ):
            return
        for r in ("history", "now", "next"):
            self.set_class(r == role, f"-{r}")
        self.role, self._number, self._favorite, self._is_paused = (
            role,
            number,
            favorite,
            paused,
        )
        track_live(self, role == "now")
        self._refresh_title()

    def _refresh_primary(self) -> None:  # the beat's redraw (_now_playing.tick)
        self._refresh_title()

    def _primary(self) -> tuple[Content, tuple[str, str] | str]:
        """The title (gutter, artist — title) and the ♥ that follows it."""
        t = self.track
        lead = {
            "history": "↺",
            "now": playing_icon(_GUTTER, self._is_paused),
            "next": f"{self._number}.",
        }[self.role or "next"]
        text = f"{t.artist} — {t.display_title}"
        heart = heart_suffix(self._favorite)
        if self.role == "next":  # the number recedes behind the title
            return Content.assemble((gutter(lead, _GUTTER), "$qobit-muted"), text), heart
        return playing_content(lead, text, False, False, width=_GUTTER), heart

    def _with_time(self, title: Content, heart: tuple[str, str] | str = "") -> Content:
        """The title line with the length (and HI-RES) at its right edge: drawn
        into the line, so the album line below keeps its whole width. The title
        gives way with an ellipsis, never the ♥ after it nor the length. Unknown
        width (not laid out yet): as is."""
        suffix = Content.assemble(heart)
        if self._width <= 0:
            return Content.assemble(title, suffix)
        time = self.track.duration_str
        badge = "HI-RES  " if self.track.hires else ""
        room = max(8, self._width - len(badge) - len(time) - 2)
        if title.cell_length + suffix.cell_length > room:
            title = title.truncate(max(1, room - suffix.cell_length), ellipsis=True)
        left = Content.assemble(title, suffix)
        left = left.pad_right(max(0, room - left.cell_length))
        muted = "$qobit-muted" if self.role == "next" else ""
        parts: list[Content | tuple[str, str] | str] = [left, "  "]
        if badge:
            parts.append((badge, "bold $qobit-hires"))
        parts.append((time, muted))
        return Content.assemble(*parts)

    def _refresh_title(self) -> None:
        with contextlib.suppress(NoMatches):
            # One line (nowrap): no layout pass (see NowPlayingRowMixin).
            title = plain_if_highlighted(self, self._with_time(*self._primary()))
            self.query_one(".row-title", Label).update(title, layout=False)

    def on_resize(self, event: Resize) -> None:
        width = self.content_size.width
        if width != self._width:
            self._width = width
            self._refresh_title()

    def watch_highlighted(self, value: bool) -> None:
        super().watch_highlighted(value)  # ListItem: the -highlight class
        if self.role is not None:
            self._refresh_title()

    def compose(self) -> ComposeResult:
        yield Label(self._with_time(*self._primary()), classes="row-title")
        yield Label(_meta(self.track), classes="row-meta", markup=False)

    def set_paused(self, paused: bool) -> None:
        self._is_paused = paused
        self._refresh_title()

    def set_favorite(self, favorite: bool) -> None:
        self._favorite = favorite
        self._refresh_title()
