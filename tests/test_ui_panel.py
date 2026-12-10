"""P6.1 B: the panel, the worker, and window close."""

import inspect
import queue
import threading
import time
import tkinter

import pytest

from ui.app import Panel, poll
from ui.__main__ import open_panel


def _exists(window: tkinter.Misc) -> bool:
    try:
        return bool(window.winfo_exists())
    except tkinter.TclError:
        return False


def _open_root() -> tkinter.Tk:
    """Tk sometimes fails one library read on this machine. The next try works."""
    error: tkinter.TclError | None = None
    for _attempt in range(5):
        try:
            window = tkinter.Tk()
        except tkinter.TclError as exc:
            error = exc
            time.sleep(0.05)
            continue
        window.withdraw()
        return window
    assert error is not None
    raise error


@pytest.fixture
def root():
    """A real Tk root, withdrawn, destroyed when the test ends."""
    window = _open_root()
    try:
        yield window
    finally:
        if _exists(window):
            window.destroy()


def _label(window: tkinter.Misc) -> tkinter.Widget:
    return window.winfo_children()[0]


def _pump(window: tkinter.Misc, text: str, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        window.update()
        if _label(window)["text"] == text:
            return
        time.sleep(0.02)


class _Script:
    def __init__(self, states: list[str]) -> None:
        self._states = list(states)
        self.calls = 0

    def health(self) -> str:
        self.calls += 1
        if self._states:
            return self._states.pop(0)
        return "down"


def test_poll_puts_ok_then_down_and_returns_when_stopped():
    answers = ["ok", "down"]
    out: queue.Queue = queue.Queue()
    stop = threading.Event()

    class Fake:
        def health(self) -> str:
            value = answers.pop(0)
            if value == "down":
                stop.set()
            return value

    poll(Fake(), out, stop, every=0.05)
    assert out.get_nowait() == ("health", "ok")
    assert out.get_nowait() == ("health", "down")
    assert out.empty()


def test_poll_refused_calls_health_once():
    calls: list[int] = []
    out: queue.Queue = queue.Queue()
    stop = threading.Event()

    class Fake:
        def health(self) -> str:
            calls.append(1)
            return "refused"

    worker = threading.Thread(target=poll, args=(Fake(), out, stop), kwargs={"every": 0})
    worker.start()
    try:
        worker.join(0.5)
        assert not worker.is_alive()
        assert calls == [1]
        assert out.get_nowait() == ("health", "refused")
    finally:
        stop.set()
        worker.join(1)


def test_poll_signature_has_no_tk_object():
    assert list(inspect.signature(poll).parameters) == ["client", "out", "stop", "every"]


def test_panel_shows_bridge_down(root):
    Panel(root, _Script(["down"]))
    _pump(root, "bridge: down", 1)
    label = _label(root)
    assert label["text"] == "bridge: down"
    assert int(label.cget("wraplength")) == 300
    assert root.resizable() == (False, False)


def test_panel_is_topmost(root):
    Panel(root, _Script(["ok"]))
    assert root.attributes("-topmost")
    assert root.title() == "Jarvis"


def test_panel_does_not_take_focus(root, monkeypatch):
    def boom(self, *args, **kwargs):
        raise AssertionError("focus")

    for name in ("focus", "focus_set", "focus_force", "grab_set", "grab_set_global"):
        monkeypatch.setattr(tkinter.Misc, name, boom)
    Panel(root, _Script(["ok", "down", "error 500"]))
    _pump(root, "bridge: error 500", 6)
    assert _label(root)["text"] == "bridge: error 500"


def test_destroying_a_child_leaves_the_worker_running(root):
    panel = Panel(root, _Script(["ok"]))
    extra = tkinter.Label(root, text="card")
    extra.pack()
    root.update()
    extra.destroy()
    root.update()
    alive = [
        thread for thread in threading.enumerate() if thread.name == "ui-poll" and thread.is_alive()
    ]
    assert len(alive) == 1
    assert alive[0].daemon
    panel.close()
    assert not any(thread.name == "ui-poll" and thread.is_alive() for thread in threading.enumerate())
    assert not _exists(root)


def test_missing_token_shows_the_message_and_starts_no_worker(root, monkeypatch):
    message = "ui token not found: start the bridge once"

    def missing(_path=None):
        raise RuntimeError(message)

    monkeypatch.setattr("ui.client.read_token", missing)
    assert open_panel(root) is None
    root.update()
    assert _label(root)["text"] == message
    assert not any(thread.name == "ui-poll" and thread.is_alive() for thread in threading.enumerate())


def test_oserror_at_start_shows_the_message_and_starts_no_worker(root, monkeypatch):
    def denied(_path=None):
        raise OSError("access is denied")

    monkeypatch.setattr("ui.client.read_token", denied)
    assert open_panel(root) is None
    root.update()
    assert _label(root)["text"] == "access is denied"
    assert not any(thread.name == "ui-poll" and thread.is_alive() for thread in threading.enumerate())
