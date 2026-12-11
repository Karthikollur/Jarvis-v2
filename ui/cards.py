"""Approval-card model. No tkinter: the panel only draws these strings."""

import unicodedata

_ESCAPED = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
_CLOCK = frozenset({"age", "time_left"})


def escape(text: str) -> str:
    """Control, format, surrogate, and line/paragraph separators become \\uXXXX."""
    parts: list[str] = []
    for char in text:
        if unicodedata.category(char) not in _ESCAPED:
            parts.append(char)
            continue
        code = ord(char)
        if code > 0xFFFF:
            parts.append(f"\\U{code:08x}")
        else:
            parts.append(f"\\u{code:04x}")
    return "".join(parts)


def _freeze(value: object) -> object:
    if isinstance(value, dict):
        return tuple(sorted((key, _freeze(item)) for key, item in value.items()))
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _identity(item: dict) -> tuple:
    """Every field except age and time_left. Those two may change between polls."""
    return tuple(sorted(
        (key, _freeze(value)) for key, value in item.items() if key not in _CLOCK
    ))


def _path_pieces(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [part if isinstance(part, str) else repr(part) for part in value]
    return [repr(value)]


def _non_ascii(text: str) -> bool:
    return any(ord(char) > 0x7F for char in text)


def card_lines(item: dict) -> list[tuple[str, str]]:
    """Label and value pairs. A non-ASCII path adds one warning line at the end."""
    lines = [
        ("tool", escape(str(item["tool"]))),
        ("reason", escape(str(item["reason"]))),
    ]
    paths = item["paths"]
    warn = False
    for name in sorted(paths):
        for piece in _path_pieces(paths[name]):
            if _non_ascii(piece):
                warn = True
            lines.append((escape(str(name)), escape(piece)))
    for name in sorted(item["args"]):
        if name in paths:
            continue
        value = item["args"][name]
        shown = value if isinstance(value, str) else repr(value)
        lines.append((escape(str(name)), escape(shown)))
    lines.append(("time left", str(int(item["time_left"]))))
    if warn:
        lines.append(("warning", "a path has non-ASCII characters"))
    return lines


class Cards:
    """The one shown card, its 0.7 s clock, and the latest poll."""

    def __init__(self) -> None:
        self.shown: dict | None = None
        self.shown_at: float | None = None
        self._items: list[dict] = []

    @property
    def waiting(self) -> int:
        if self.shown is None or not self._items:
            return 0
        return len(self._items) - 1

    def update(self, items: list[dict], now: float) -> None:
        self._items = list(items)
        if self.shown is not None:
            identity = _identity(self.shown)
            match = next((item for item in self._items if _identity(item) == identity), None)
            if match is not None:
                self.shown = match
                return
        if not self._items:
            self.shown = None
            self.shown_at = None
            return
        self.shown = min(self._items, key=lambda item: (-item["age"], item["id"]))
        self.shown_at = now

    def can_approve(self, now: float) -> bool:
        return self.shown_at is not None and now - self.shown_at >= 0.7

    def click(self, pending_id: str, now: float) -> str:
        if self.shown is None or self.shown["id"] != pending_id:
            return "expired"
        in_poll = any(_identity(item) == _identity(self.shown) for item in self._items)
        if in_poll and self.can_approve(now):
            return "send"
        if not self.can_approve(now):
            return "too soon"
        return "expired"

    def clear(self) -> None:
        self.shown = None
        self.shown_at = None
        self._items = []
