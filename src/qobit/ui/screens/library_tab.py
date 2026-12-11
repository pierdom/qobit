"""The library tabs' shared part: Tracks, Albums, Artists and Playlists each show
one of the user's lists, sorted (`s` cycles the order, `r` reverses it) and
filtered as you type (`/`). ``LibraryTab`` holds that and the loading;
``GridTab`` adds what the three card grids share. A tab names its sorts, what
the filter matches, and how its list is drawn."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar, Generic, Protocol, TypeVar

from textual import work
from textual.binding import Binding
from textual.timer import Timer
from textual.widget import Widget

from .._filter import TypeToFilter, filter_prompt
from .._utils import focus_later, readout, status_line
from ..widgets.grid import CardGrid, GridCard


class _Item(Protocol):
    @property
    def id(self) -> str: ...


T = TypeVar("T", bound=_Item)  # Track, Album, Artist, Playlist


@dataclass(frozen=True)
class Sort:
    label: str
    key: Callable[[Any], Any]
    newest_first: bool = False  # a date: descending when chosen


class LibraryTab(TypeToFilter, Widget, Generic[T]):
    BINDINGS = [
        Binding("s", "cycle_sort", "Sort"),
        Binding("r", "toggle_reverse", "Rev"),
        Binding("/", "start_filter", "Filter"),
    ]

    KIND: ClassVar[str]  # the Library list it shows ("tracks", "albums"...)
    TITLE: ClassVar[str]
    SORTS: ClassVar[list[Sort]]  # the first is the default
    FILTER_DELAY: ClassVar[float] = 0.12  # a burst of keys is one filter pass

    _loaded = False
    _reselect: str | None = None  # id of the item to put the cursor back on
    _render_version = 0
    _filter_timer: Timer | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._items: list[T] = []
        self._sort = self.SORTS[0]
        self._sort_reverse = self._sort.newest_first

    # ── what a tab provides ─────────────────────────────────────────────────

    def _panel(self) -> Widget:
        """The bordered widget whose title and subtitle describe the list."""
        raise NotImplementedError

    async def _fetch(self) -> list[T]:
        """The list, loaded once (``library.ensure_*``)."""
        raise NotImplementedError

    def _cached(self) -> list[T] | None:
        """The list as the library holds it now (None: not loaded)."""
        raise NotImplementedError

    def _matches(self, item: T, query: str) -> bool:
        """Whether ``item`` passes the filter (``query`` is lowercase)."""
        raise NotImplementedError

    def _redraw(self) -> None:
        """Draw ``_sorted()`` again, filtered."""
        raise NotImplementedError

    def _apply_filter(self) -> None:
        """Show what passes the filter now."""
        raise NotImplementedError

    def _selected_id(self) -> str | None:
        """The id under the cursor, kept across a redraw."""
        raise NotImplementedError

    def _focus(self) -> None:
        raise NotImplementedError

    async def _show_status(self, text: str, error: bool = False) -> None:
        """A one-line message in place of the list."""
        raise NotImplementedError

    # ── the tab ─────────────────────────────────────────────────────────────

    def on_mount(self) -> None:
        self._panel().border_title = readout(self.TITLE)
        self._update_subtitle()

    def activate(self) -> None:
        """Called by QobitApp when this tab becomes active: first load, focus."""
        if not self._loaded:
            self._loaded = True
            self._load()
        focus_later(self, self._focus)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # Sort and filter act on the list: hidden while a detail is open.
        if action in ("cycle_sort", "toggle_reverse", "start_filter"):
            return self._filter_allowed()
        return True

    def can_navigate_back(self) -> bool:
        return self._filter_active or bool(self._filter_query)

    def action_navigate_back(self) -> bool:
        """Escape clears the filter."""
        if not self.can_navigate_back():
            return False
        self._filter_active = False
        self._filter_query = ""
        self._update_subtitle()
        self._apply_filter()
        return True

    # ── sort ────────────────────────────────────────────────────────────────

    def action_cycle_sort(self) -> None:
        if self._filter_active or not self._filter_allowed():
            return
        self._sort = self.SORTS[(self.SORTS.index(self._sort) + 1) % len(self.SORTS)]
        self._sort_reverse = self._sort.newest_first
        self._resort()

    def action_toggle_reverse(self) -> None:
        if self._filter_active or not self._filter_allowed():
            return
        self._sort_reverse = not self._sort_reverse
        self._resort()

    def _resort(self) -> None:
        self._update_subtitle()
        self._redraw()

    def _sorted(self) -> list[T]:
        return sorted(self._items, key=self._sort.key, reverse=self._sort_reverse)

    def _filtered(self) -> list[T]:
        query = self._filter_query.lower()
        items = self._sorted()
        return [i for i in items if self._matches(i, query)] if query else items

    def _subtitle(self) -> str:
        if self._filter_active:
            return filter_prompt(self._filter_query)
        if self._filter_query:
            return f"⌕ {self._filter_query}"
        arrow = "↓" if self._sort_reverse else "↑"
        return f"{arrow} {self._sort.label}  ·  {len(self._items)}"

    def _update_subtitle(self) -> None:
        self._panel().border_subtitle = self._subtitle()

    # ── filter ──────────────────────────────────────────────────────────────

    def _schedule_filter(self) -> None:
        self._stop_filter_timer()
        self._filter_timer = self.set_timer(self.FILTER_DELAY, self._apply_filter)

    def _stop_filter_timer(self) -> None:
        if self._filter_timer is not None:
            self._filter_timer.stop()
            self._filter_timer = None

    # ── data ────────────────────────────────────────────────────────────────

    @work
    async def _load(self) -> None:
        self._panel().border_subtitle = "loading…"
        try:
            self._items = list(await self._fetch())
        except Exception as e:
            self._panel().border_subtitle = ""
            await self._show_status(str(e), error=True)
            return
        self._update_subtitle()
        self._redraw()

    def library_changed(self) -> None:
        """The list changed elsewhere (a toggle, or a background refresh of the
        library): redraw it, the cursor on the item it was on. Before the
        first load there's nothing to redraw; the load reads the list anyway."""
        items = self._cached()
        if not self._loaded or items is None:
            return
        self._reselect = self._selected_id()
        self._items = list(items)
        self._update_subtitle()
        self._redraw()


class GridTab(LibraryTab[T]):
    """A library tab drawn as a grid of cards. Filtering hides cards instead of
    remounting them, so Kitty images aren't sent again."""

    EMPTY: ClassVar[str]  # shown when the list is empty

    def _grid(self) -> CardGrid:
        raise NotImplementedError

    def _card(self, item: T) -> GridCard:
        raise NotImplementedError

    def _panel(self) -> Widget:
        return self._grid()

    def _focus(self) -> None:
        self._grid().focus()

    def _selected_id(self) -> str | None:
        card = self._grid().selected_card()
        return card.item_id if isinstance(card, GridCard) else None

    async def _show_status(self, text: str, error: bool = False) -> None:
        await self._grid().mount(status_line(text, error=error))

    def _redraw(self) -> None:
        self._stop_filter_timer()
        self._render_version += 1
        self._grid()._cursor = -1
        self._mount_cards(self._sorted(), self._render_version)

    @work
    async def _mount_cards(self, items: list[T], version: int) -> None:
        if version != self._render_version:
            return
        grid = self._grid()
        await grid.clear_cards()
        if version != self._render_version:
            return
        if not items:
            await self._show_status(self.EMPTY)
            return
        await grid.set_cards([self._card(i) for i in items])
        self._apply_filter()
        if (keep := self._reselect) is not None:
            self._reselect = None
            await grid.select_where(lambda c: isinstance(c, GridCard) and c.item_id == keep)

    def _apply_filter(self) -> None:
        self._stop_filter_timer()
        grid = self._grid()
        query = self._filter_query.lower()
        ids = {i.id for i in self._items if self._matches(i, query)} if query else None
        any_visible = grid.filter_cards(ids)
        no_match = not any_visible and bool(self._items)
        shown = list(grid.query("#grid-empty"))
        if no_match and not shown:
            grid.mount(status_line("No matches.", id="grid-empty"))
        elif not no_match and shown:
            shown[0].remove()
