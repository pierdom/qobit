"""Shared test builders: tracks, streams and a fake mpv player. Import from a
test module with `from factories import track` (tests/ is on the path, as for
`album_pages`). A module that needs other defaults wraps these in one line."""

from __future__ import annotations

from qobit.qobuz.models import StreamUrl, Track


def track(
    id_: str,
    *,
    title: str | None = None,
    artist: str = "A",
    album: str = "B",
    album_id: str = "1",
    duration: int = 200,
    **extra,
) -> Track:
    """A track whose title is its id unless told otherwise."""
    return Track(
        id=id_,
        title=id_ if title is None else title,
        artist=artist,
        album=album,
        album_id=album_id,
        duration=duration,
        **extra,
    )


def numbered(n: int, duration: int = 100) -> Track:
    """Track ``T<n>`` with id ``"<n>"``."""
    return track(str(n), title=f"T{n}", duration=duration)


def stream(name: str, sample: bool = False) -> StreamUrl:
    return StreamUrl(f"url-{name}", 6, 44100.0, 16, sample=sample)


class FakePlayer:
    """The slice of MpvPlayer the gapless code uses; everything else is a no-op."""

    def __init__(self) -> None:
        self.gen = 1
        self.running = True
        self.appended: list[str] = []
        self.cleared: list[int] = []
        self.played: list[str] = []

    def snapshot(self) -> tuple[int, bool]:
        return self.gen, self.running

    def append(self, url: str, gen: int) -> bool:
        if gen != self.gen:
            return False
        self.appended.append(url)
        return True

    def clear_next(self, gen: int) -> None:
        self.cleared.append(gen)

    def play(self, url: str, start: float = 0.0) -> None:
        self.played.append(url)
        self.gen += 1  # what stop() does
        self.running = True

    def stop(self) -> None:
        self.gen += 1
        self.running = False

    def get_property(self, _name: str):
        return None

    def __getattr__(self, name: str):  # set_volume, seek, ...: not under test
        return lambda *a, **k: None
