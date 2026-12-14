from __future__ import annotations

import html as _html
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from textual.dom import DOMNode
from textual.widget import Widget

if TYPE_CHECKING:
    from .app import QobitApp

    WidgetBase = Widget
else:
    # Mixins are plain classes at run time (they sit before the widget in the
    # MRO); for the type checker they are widgets, so self.query() and the like
    # are known.
    WidgetBase = object

_BLOCK_TAG = re.compile(r"</?(?:p|br|div|li|ul|ol|h[1-6]|tr|td|blockquote)\b[^>]*>", re.I)
_ANY_TAG = re.compile(r"<[^>]+>")


def qapp(node: DOMNode) -> QobitApp:
    """The app, typed: Textual's ``node.app`` is a plain ``App``. A cast, not an
    import: the shared UI layer never imports the app at run time."""
    return cast("QobitApp", node.app)


def markup_escape(text: str) -> str:
    """``text`` for a markup string, shown as it is. Textual reads any
    ``[Word]`` as a style tag (``[PIAS] Recordings`` lost its label), and
    rich's ``escape`` only covers lowercase ones: every ``[`` gets a ``\\``.
    A trailing backslash would escape the closing tag the caller adds after
    it, so it is dropped."""
    return text.rstrip("\\").replace("[", "\\[")


def link(text: str, action: str) -> str:
    """Markup for ``text`` that runs ``action`` when clicked. Use an ``app.``
    action: Textual doesn't bubble link actions, so a bare name only reaches
    the Label. Give the label ``link_css`` for the look."""
    return f"[@click={action}]{markup_escape(text)}[/]" if text else ""


def link_css(selector: str, color: str, hover: str) -> str:
    """CSS for the links in ``selector``'s labels: the label's own colour,
    underlined under the mouse. No fill: Textual's default hover paints a
    background, and the page has none (see "Backgrounds" in CLAUDE.md)."""
    return f"""
{selector} {{
    link-color: {color}; link-style: none; link-background: transparent;
    link-color-hover: {hover}; link-style-hover: underline;
    link-background-hover: transparent;
}}
"""


def within(widget: DOMNode | None, css_class: str) -> bool:
    """Whether ``widget`` (e.g. a click's) is, or sits inside, a widget with
    ``css_class``."""
    return widget is not None and any(w.has_class(css_class) for w in widget.ancestors_with_self)


def focus_later(view: Widget, focus: Callable[[], object]) -> None:
    """Call ``focus`` after the next refresh if ``view`` (a tab's view) is
    still the one shown. A busy view's deferred focus could run after the
    user had switched tabs and pull the focus back to a hidden list: the
    Playback tab's startup focus did, behind a quick ``4``."""

    def run() -> None:
        if view.is_attached and view.display:
            focus()

    view.call_after_refresh(run)


def set_own_class(widget: Widget, add: bool, css_class: str) -> None:
    """Toggle a class that only ``widget``'s own rules use (a container's
    border), restyling just the widget. ``set_class`` restyles everything
    inside it: a whole track list on each focus change."""
    if widget.has_class(css_class) == add:
        return
    widget.set_class(add, css_class, update=False)
    widget.app.stylesheet.update_nodes([widget], animate=True)


def strip_html(text: str) -> str:
    """Strip HTML tags and decode HTML entities to plain text. Block and
    break tags (p, br, div, li) separate words with a space; inline ones
    (b, i, a, span…) just go ("<b>Alton</b>, IL" read "Alton , IL").
    Runs of spaces collapse to one; line breaks stay."""
    spaced = _BLOCK_TAG.sub(" ", text)
    plain = _html.unescape(_ANY_TAG.sub("", spaced))
    return re.sub(r"[ \t]+", " ", plain).strip()


# Shared "art + metadata header" layout used by both AlbumDetailPanel
# (album_detail.py) and PlaylistScreen (playlist_detail.py): art on the left,
# a scrollable title/subtitle/description column on the right, a tracklist
# below. Each widget concatenates this onto its own DEFAULT_CSS and composes
# with these class names (.detail-header/-art/-meta/-title/-sub/-desc/
# -tracklist); anything specific to one of them (e.g. album version/badges/
# awards) stays local to that widget's own CSS.
DETAIL_HEADER_CSS = """
.detail-header {
    height: 16;
    layout: horizontal;
    padding: 1 2;
}
.detail-art {
    width: 16;
    height: 14;
    margin-right: 2;
}
.detail-meta { width: 1fr; height: 14; }
/* Constrain the text rows to the meta column so long text wraps instead of
   overflowing to the right (the description in particular). */
.detail-meta Label { width: 1fr; }
.detail-title { height: auto; text-style: bold; }
.detail-sub   { height: auto; color: $qobit-muted; margin-top: 1; }
.detail-desc  { height: auto; color: $qobit-muted; margin-top: 1; }
.detail-tracklist {
    height: 1fr;
    border-top: round $accent 40%;
}
/* A short panel (album_detail.fit_detail_panel): no art, the header down to
   the title and the info line. */
.detail-header.-no-art { padding: 0 2; }
.detail-header.-no-art .detail-art { display: none; }
.detail-header.-no-art .detail-sub { margin-top: 0; }
.detail-header.-no-art .detail-meta { overflow-y: hidden; }
""" + link_css(".detail-sub", "$qobit-muted", "$qobit-accent-text")


def status_line(text: str, *, error: bool = False, id: str | None = None):  # -> Label
    """The one look for an empty or failed list/grid: a muted line (``$error``
    for failures; styled in app_css.py). Plain text, never markup: an
    exception message or a search query may contain ``[``."""
    from textual.widgets import Label

    return Label(
        text, classes="status-line -error" if error else "status-line", id=id, markup=False
    )


def readout(text: str) -> str:
    """A panel title in qobit's readout style: uppercase, like the queue's
    ``── UP NEXT ──`` dividers and the transport's ``[ ▶ PLAYING ]``. Keeps
    the length (a letter whose uppercase is longer, like ß, stays as is):
    clickable titles map a click to a name by its position."""
    return "".join(u if len(u := c.upper()) == 1 else c for c in text)
