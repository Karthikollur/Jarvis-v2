"""Jarvis panel. The tk thread owns the widgets. The worker only queues health."""

import queue
import threading
import tkinter


def poll(client, out: queue.Queue, stop: threading.Event, every: float = 2.0) -> None:
    """The worker's whole body. No widget, no root."""
    while True:
        state = client.health()
        out.put(("health", state))
        if state == "refused":
            return
        if stop.wait(every):
            return


class Panel:
    """Topmost health panel. Close is destroy; <Destroy> on the root stops the worker."""

    def __init__(self, root: tkinter.Tk, client) -> None:
        self._root = root
        self._out: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._stopped = False
        self._after: str | None = None
        root.title("Jarvis")
        root.attributes("-topmost", True)
        root.resizable(False, False)
        self._label = tkinter.Label(root, text="bridge: …", wraplength=300)
        self._label.pack()
        self._thread = threading.Thread(
            target=poll,
            args=(client, self._out, self._stop),
            name="ui-poll",
            daemon=True,
        )
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Destroy>", self._on_destroy)
        self._thread.start()
        self._after = root.after(100, self._drain)

    def _drain(self) -> None:
        try:
            while True:
                _kind, state = self._out.get_nowait()
                if state == "refused":
                    self._label["text"] = "bridge: token refused (restart the UI)"
                else:
                    self._label["text"] = f"bridge: {state}"
        except queue.Empty:
            pass
        self._after = self._root.after(100, self._drain)

    def close(self) -> None:
        self._root.destroy()

    def _on_destroy(self, event: tkinter.Event) -> None:
        if event.widget is not self._root:
            return
        if self._stopped:
            return
        self._stopped = True
        if self._after is not None:
            try:
                self._root.after_cancel(self._after)
            except tkinter.TclError:
                pass
            self._after = None
        self._stop.set()
        self._thread.join(timeout=1.0)
