"""P6.1 B: the panel and window close. P6.3 C: the approval card."""

import gc
import inspect
import queue
import threading
import time
import tkinter

import pytest

from ui.app import Panel, poll
from ui.cards import card_lines
from ui.__main__ import open_panel

_FORBIDDEN = {"<Return>", "<KP_Enter>", "<space>"}


def _exists(window: tkinter.Misc) -> bool:
    try:
        return bool(window.winfo_exists())
    except tkinter.TclError:
        return False


def _open_root() -> tkinter.Tk:
    """Tk sometimes fails one library read on this machine. The next try works."""
    for attempt in range(5):
        try:
            window = tkinter.Tk()
        except tkinter.TclError:
            # Do not store the exception: its traceback would keep the half-built Tk
            # alive, and Tcl aborts the process if another thread frees it.
            if attempt == 4:
                raise
            time.sleep(0.05)
            continue
        window.withdraw()
        return window


@pytest.fixture
def root():
    """A real Tk root, withdrawn, destroyed when the test ends."""
    window = _open_root()
    try:
        yield window
    finally:
        if _exists(window):
            window.destroy()


def test_a_failed_open_leaves_no_window(monkeypatch):
    """A half-built Tk left to the garbage collector can be freed on a worker thread."""
    real = tkinter.Tk._loadtk
    calls = []

    def flaky(self) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise tkinter.TclError("simulated")
        real(self)

    monkeypatch.setattr(tkinter.Tk, "_loadtk", flaky)
    gc.collect()
    gc.disable()
    try:
        window = _open_root()
        windows = sum(type(thing) is tkinter.Tk for thing in gc.get_objects())
        window.destroy()
    finally:
        gc.collect()  # on this thread, so a failure here cannot abort the run
        gc.enable()
    assert len(calls) >= 2
    assert windows == 1


def _walk(window: tkinter.Misc):
    yield window
    for child in window.winfo_children():
        yield from _walk(child)


def _label(window: tkinter.Misc) -> tkinter.Widget:
    return window.winfo_children()[0]


def _text(window: tkinter.Misc) -> tkinter.Text:
    for widget in _walk(window):
        if isinstance(widget, tkinter.Text):
            return widget
    raise AssertionError("no card")


def _button(window: tkinter.Misc, label: str) -> tkinter.Button:
    for widget in _walk(window):
        if isinstance(widget, tkinter.Button) and widget.cget("text") == label:
            return widget
    raise AssertionError(label)


def _body(window: tkinter.Misc) -> str:
    return _text(window).get("1.0", "end-1c")


def _pump(window: tkinter.Misc, text: str, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        window.update()
        if _label(window)["text"] == text:
            return
        time.sleep(0.02)


def _until(window: tkinter.Misc, ready, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        window.update()
        if ready():
            return True
        time.sleep(0.02)
    return False


def _item(**overrides) -> dict:
    item = {
        "id": "a" * 32,
        "task_id": "task",
        "tool": "delete_file",
        "args": {"path": "C:\\JarvisSandbox\\old.zip"},
        "paths": {"path": "C:\\JarvisSandbox\\old.zip"},
        "reason": "T2",
        "age": 10,
        "time_left": 100,
    }
    item.update(overrides)
    return item


class _Script:
    def __init__(self, states: list[str]) -> None:
        self._states = list(states)
        self.calls = 0

    def pending(self):
        self.calls += 1
        state = self._states.pop(0) if self._states else "down"
        if state == "ok":
            return "ok", []
        return state, None


class _Hold:
    """One card, every poll, until the test changes items."""

    def __init__(self, items: list[dict], approve=None) -> None:
        self.items = items
        self.approves: list[str] = []
        self.threads: list[int] = []
        self._approve = approve

    def pending(self):
        return "ok", list(self.items)

    def approve(self, pending_id: str):
        self.threads.append(threading.get_ident())
        self.approves.append(pending_id)
        if self._approve is not None:
            return self._approve(pending_id)
        return 200, "done"

    def deny(self, pending_id: str):
        return 200, "denied"


def test_poll_puts_ok_then_down_and_returns_when_stopped():
    answers = ["ok", "down"]
    out: queue.Queue = queue.Queue()
    stop = threading.Event()

    class Fake:
        def pending(self):
            value = answers.pop(0)
            if value == "down":
                stop.set()
            if value == "ok":
                return "ok", []
            return value, None

    poll(Fake(), out, stop, every=0.05)
    assert out.get_nowait() == ("pending", "ok", [])
    assert out.get_nowait() == ("pending", "down", None)
    assert out.empty()


def test_poll_refused_calls_pending_once():
    calls: list[int] = []
    out: queue.Queue = queue.Queue()
    stop = threading.Event()

    class Fake:
        def pending(self):
            calls.append(1)
            return "refused", None

    worker = threading.Thread(target=poll, args=(Fake(), out, stop), kwargs={"every": 0})
    worker.start()
    try:
        worker.join(0.5)
        assert not worker.is_alive()
        assert calls == [1]
        assert out.get_nowait() == ("pending", "refused", None)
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
    assert root.title() == "Jarvis"
    assert root.attributes("-topmost")
    assert root.resizable() == (False, False)


def test_pending_item_draws_every_card_line(root):
    item = _item()
    Panel(root, _Hold([item]))
    assert _until(root, lambda: item["tool"] in _body(root), 2)
    body = _body(root)
    for label, value in card_lines(item):
        assert label in body
        assert value in body
    card = _text(root)
    assert card.cget("state") == "disabled"
    assert card.cget("wrap") == "char"
    assert int(card.cget("height")) <= 12
    assert any(isinstance(widget, tkinter.Scrollbar) for widget in _walk(root))


def test_approve_disabled_at_half_second_and_enabled_after_700ms(root):
    item = _item()
    Panel(root, _Hold([item]))
    assert _until(root, lambda: item["tool"] in _body(root), 2)
    shown = time.monotonic()
    approve = _button(root, "Approve")
    while time.monotonic() < shown + 0.5:
        root.update()
        time.sleep(0.02)
    assert time.monotonic() < shown + 0.7
    assert approve.cget("state") == "disabled"
    assert _until(root, lambda: time.monotonic() >= shown + 0.85, 2)
    assert approve.cget("state") == "normal"


def test_keyboard_cannot_approve_except_ctrl_enter(root):
    """Called directly. event_generate would need OS focus and is not used."""
    item = _item()
    fake = _Hold([item])
    panel = Panel(root, fake)
    assert _until(root, lambda: item["tool"] in _body(root), 2)
    approve = _button(root, "Approve")
    assert str(approve.cget("takefocus")) == "0"
    for widget in _walk(root):
        assert _FORBIDDEN.isdisjoint(widget.bind())
    # Tk stores the bound <Control-Return> as <Control-Key-Return>.
    assert "<Control-Key-Return>" in root.bind()
    for widget in _walk(root):
        if widget is not root:
            assert "<Control-Key-Return>" not in widget.bind()
    shown = time.monotonic()
    while time.monotonic() < shown + 0.4:
        root.update()
        time.sleep(0.02)
    panel._on_approve()
    root.update()
    assert fake.approves == []
    assert approve.cget("state") == "disabled"
    assert _button(root, "Deny").cget("state") == "normal"
    assert _until(root, lambda: time.monotonic() >= shown + 0.85, 2)
    panel._on_approve()
    assert _until(root, lambda: fake.approves == [item["id"]], 2)
    assert fake.threads[0] != threading.get_ident()


def test_approve_click_then_ctrl_enter_sends_one(root):
    item = _item()
    fake = _Hold([item])
    panel = Panel(root, fake)
    assert _until(root, lambda: item["tool"] in _body(root), 2)
    shown = time.monotonic()
    approve = _button(root, "Approve")
    deny = _button(root, "Deny")
    ready = lambda: approve.cget("state") == "normal" and time.monotonic() >= shown + 0.75
    assert _until(root, ready, 2)
    approve.invoke()
    assert approve.cget("state") == "disabled"
    assert deny.cget("state") == "disabled"
    assert _until(root, lambda: fake.approves == [item["id"]], 2)
    panel._on_approve()
    root.update()
    time.sleep(0.15)
    root.update()
    assert fake.approves == [item["id"]]


def test_panel_does_not_take_focus_when_a_card_is_replaced(root, monkeypatch):
    def boom(self, *args, **kwargs):
        raise AssertionError("focus")

    for name in ("focus", "focus_set", "focus_force", "grab_set", "grab_set_global"):
        monkeypatch.setattr(tkinter.Misc, name, boom)
    first = _item()
    second = _item(id="c" * 32, age=1, tool="rename_file")

    class Fake:
        def __init__(self) -> None:
            self.calls = 0

        def pending(self):
            self.calls += 1
            if self.calls < 3:
                return "ok", [first]
            return "ok", [second]

    Panel(root, Fake())
    assert _until(root, lambda: "rename_file" in _body(root), 3)


def test_long_path_wraps_inside_the_card(root):
    prefix = "C:\\JarvisSandbox\\"
    path = prefix + ("n" * (300 - len(prefix)))
    assert len(path) == 300 and " " not in path
    item = _item(args={"path": path}, paths={"path": path})
    Panel(root, _Hold([item]))
    assert _until(root, lambda: path in _body(root), 2)
    card = _text(root)
    root.update()
    assert path in card.get("1.0", "end-1c")
    width = card.winfo_width()
    assert width > 1
    index = "1.0"
    end = card.index("end-1c")
    lines = 0
    while True:
        info = card.dlineinfo(index)
        assert info is not None
        lines += 1
        assert info[2] <= width
        nxt = card.index(f"{index} + 1 display lines")
        if card.compare(nxt, ">", end) or card.compare(nxt, "==", index):
            break
        index = nxt
    assert lines > 1
    assert any(isinstance(widget, tkinter.Scrollbar) for widget in _walk(root))


def test_dead_worker_clears_the_card(root):
    item = _item()

    class Die:
        def __init__(self) -> None:
            self.calls = 0

        def pending(self):
            self.calls += 1
            if self.calls == 1:
                return "ok", [item]
            raise RuntimeError("stopped")

    Panel(root, Die())
    assert _until(root, lambda: item["tool"] in _body(root), 2)
    assert _until(root, lambda: "poll stopped" in _label(root)["text"], 2)
    assert _body(root) == ""
    assert _button(root, "Approve").cget("state") == "disabled"


def test_approving_the_first_shows_the_second_disabled(root):
    first = _item(
        age=20,
        paths={"path": "C:\\JarvisSandbox\\first.txt"},
        args={"path": "C:\\JarvisSandbox\\first.txt"},
    )
    second = _item(
        id="b" * 32,
        age=5,
        paths={"path": "C:\\JarvisSandbox\\second.txt"},
        args={"path": "C:\\JarvisSandbox\\second.txt"},
    )

    class Queue:
        def __init__(self) -> None:
            self.approves: list[str] = []
            self.gone = False

        def pending(self):
            if self.gone:
                return "ok", [second]
            return "ok", [first, second]

        def approve(self, pending_id: str):
            self.approves.append(pending_id)
            self.gone = True
            return 200, "done"

        def deny(self, pending_id: str):
            return 200, "denied"

    fake = Queue()
    Panel(root, fake)
    assert _until(root, lambda: "first.txt" in _body(root), 2)
    waiting = [
        widget.cget("text")
        for widget in _walk(root)
        if isinstance(widget, tkinter.Label)
    ]
    assert "1 more waiting" in waiting
    approve = _button(root, "Approve")
    assert approve.cget("state") == "disabled"
    assert _until(root, lambda: approve.cget("state") == "normal", 2)
    approve.invoke()
    seen: dict[str, str] = {}

    def ready() -> bool:
        body = _body(root)
        if "second.txt" in body and "first.txt" not in body:
            seen["state"] = approve.cget("state")
            return True
        return False

    assert _until(root, ready, 3)
    assert seen["state"] == "disabled"
    assert fake.approves == [first["id"]]


def test_click_whose_client_raises_shows_no_answer(root):
    item = _item()

    def boom(_pending_id: str):
        raise RuntimeError("read failed")

    fake = _Hold([item], approve=boom)
    Panel(root, fake)
    assert _until(root, lambda: item["tool"] in _body(root), 2)
    shown = time.monotonic()
    approve = _button(root, "Approve")
    ready = lambda: approve.cget("state") == "normal" and time.monotonic() >= shown + 0.75
    assert _until(root, ready, 2)
    approve.invoke()
    assert approve.cget("state") == "disabled"
    assert _button(root, "Deny").cget("state") == "disabled"

    def result() -> bool:
        for widget in _walk(root):
            if isinstance(widget, tkinter.Label) and widget.cget("text") == "delete_file: no answer":
                return True
        return False

    assert _until(root, result, 2)
    assert item["paths"]["path"] in _body(root)


def test_bad_answer_clears_the_card(root):
    item = _item()

    class Then:
        def __init__(self) -> None:
            self.calls = 0

        def pending(self):
            self.calls += 1
            if self.calls == 1:
                return "ok", [item]
            return "bad answer", None

    Panel(root, Then())
    assert _until(root, lambda: item["tool"] in _body(root), 2)
    assert _until(root, lambda: _label(root)["text"] == "bridge: bad answer", 2)
    assert _body(root) == ""
    assert _button(root, "Approve").cget("state") == "disabled"


def test_refused_keeps_its_sentence(root):
    Panel(root, _Script(["refused"]))
    _pump(root, "bridge: token refused (restart the UI)", 2)
    assert _label(root)["text"] == "bridge: token refused (restart the UI)"
    assert _body(root) == ""


def test_same_card_keeps_scroll_and_a_new_card_starts_at_the_top(root):
    """A 20-path batch stays where it was scrolled. The next card opens at the top."""
    sources = [f"C:\\JarvisSandbox\\batch-{index:02}.txt" for index in range(20)]
    item = _item(
        tool="move_files",
        args={"sources": sources},
        paths={"sources": sources},
        time_left=100,
    )
    fake = _Hold([item])
    Panel(root, fake)
    assert _until(root, lambda: "time left: 100" in _body(root) and "batch-19.txt" in _body(root), 2)
    card = _text(root)
    root.update()
    card.yview_moveto(1.0)
    root.update()
    # Same refresh _draw uses. Without it Tk 8.6 reports a stale fraction.
    card.count("1.0", "end", "update", "ypixels")
    saved = card.yview()[0]
    assert saved > 0
    item["time_left"] = 50
    assert _until(root, lambda: "time left: 50" in _body(root), 3)
    card.count("1.0", "end", "update", "ypixels")
    assert card.yview()[0] == saved
    nxt = [f"C:\\JarvisSandbox\\next-{index:02}.txt" for index in range(20)]
    fake.items = [
        _item(
            id="b" * 32,
            age=1,
            tool="move_files",
            args={"sources": nxt},
            paths={"sources": nxt},
            time_left=80,
        )
    ]
    assert _until(
        root,
        lambda: "next-19.txt" in _body(root) and "batch-19.txt" not in _body(root),
        3,
    )
    card.count("1.0", "end", "update", "ypixels")
    assert card.yview()[0] == 0


def test_three_redraws_keep_the_bottom_without_a_test_count(root):
    """Three same-card redraws stay at the bottom. The test does not count first."""
    sources = [f"C:\\JarvisSandbox\\batch-{index:02}.txt" for index in range(20)]
    item = _item(
        tool="move_files",
        args={"sources": sources},
        paths={"sources": sources},
        time_left=100,
    )
    fake = _Hold([item])
    Panel(root, fake)
    assert _until(root, lambda: "time left: 100" in _body(root) and "batch-19.txt" in _body(root), 2)
    card = _text(root)
    root.update()
    card.yview_moveto(1.0)
    root.update()
    for time_left in (75, 50, 25):
        item["time_left"] = time_left
        assert _until(root, lambda left=time_left: f"time left: {left}" in _body(root), 3)
    card.count("1.0", "end", "update", "ypixels")
    seen = card.yview()
    assert seen[1] == 1.0, seen
