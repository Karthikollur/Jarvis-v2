"""Jarvis panel. The tk thread owns the widgets. The worker only queues polls."""

import queue
import threading
import time
import tkinter

from ui.cards import Cards, card_lines, escape


def poll(client, out: queue.Queue, stop: threading.Event, every: float = 0.5) -> None:
    """The worker's whole body. No widget, no root. One failure ends it."""
    try:
        while True:
            state, items = client.pending()
            out.put(("pending", state, items))
            if state == "refused":
                return
            if stop.wait(every):
                return
    except Exception:
        out.put(("pending", "dead", None))


class Panel:
    """Topmost approval panel. Close is destroy; <Destroy> on the root stops the worker."""

    def __init__(self, root: tkinter.Tk, client) -> None:
        self._root = root
        self._client = client
        self._cards = Cards()
        self._out: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._stopped = False
        self._after: str | None = None
        self._arm: str | None = None
        self._decided_at: float | None = None
        self._drawn_at: float | None = None
        root.title("Jarvis")
        root.attributes("-topmost", True)
        root.resizable(False, False)
        self._label = tkinter.Label(root, text="bridge: …", wraplength=300)
        self._label.pack()
        row = tkinter.Frame(root)
        self._scroll = tkinter.Scrollbar(row)
        self._card = tkinter.Text(
            row,
            height=12,
            width=36,
            wrap="char",
            state="disabled",
            yscrollcommand=self._scroll.set,
        )
        self._scroll.configure(command=self._card.yview)
        self._card.pack(side="left", fill="both", expand=True)
        self._scroll.pack(side="right", fill="y")
        row.pack(fill="both", expand=True)
        self._waiting = tkinter.Label(root, text="0 more waiting", wraplength=300)
        self._waiting.pack()
        buttons = tkinter.Frame(root)
        self._deny = tkinter.Button(
            buttons,
            text="Deny",
            command=self._on_deny,
            state="disabled",
        )
        self._approve = tkinter.Button(
            buttons,
            text="Approve",
            command=self._on_approve,
            takefocus=0,
            state="disabled",
        )
        self._deny.pack(side="left")
        self._approve.pack(side="left")
        buttons.pack()
        self._result = tkinter.Label(root, text="", wraplength=300)
        self._result.pack()
        self._thread = threading.Thread(
            target=poll,
            args=(client, self._out, self._stop),
            name="ui-poll",
            daemon=True,
        )
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Destroy>", self._on_destroy)
        root.bind("<Control-Return>", self._on_approve)
        self._thread.start()
        self._after = root.after(100, self._drain)

    def _drain(self) -> None:
        try:
            while True:
                self._apply(self._out.get_nowait())
        except queue.Empty:
            pass
        self._after = self._root.after(100, self._drain)

    def _apply(self, message: tuple) -> None:
        kind = message[0]
        if kind == "result":
            _kind, tool, _status, text = message
            self._result["text"] = escape(f"{tool}: {text}")
            return
        _kind, state, items = message
        if state == "ok":
            self._label["text"] = "bridge: ok"
            previous = self._cards.shown_at
            self._cards.update(items, time.monotonic())
            self._draw()
            if self._cards.shown_at == previous and previous is not None:
                return
            self._arm_approve()
            return
        self._cards.clear()
        self._decided_at = None
        self._cancel_arm()
        self._draw()
        self._deny["state"] = "disabled"
        self._approve["state"] = "disabled"
        if state == "refused":
            self._label["text"] = "bridge: token refused (restart the UI)"
        elif state == "dead":
            self._label["text"] = "bridge: poll stopped (restart the UI)"
        else:
            self._label["text"] = f"bridge: {state}"

    def _draw(self) -> None:
        shown = self._cards.shown
        same = shown is not None and self._cards.shown_at == self._drawn_at
        # Tk 8.6's yview fraction is stale until count -update, so a saved
        # fraction would otherwise land on an earlier line.
        if same:
            self._card.count("1.0", "end", "update", "ypixels")
        kept = self._card.yview()[0] if same else None
        if shown is None:
            body = ""
            self._waiting["text"] = "0 more waiting"
        else:
            body = "\n".join(f"{label}: {value}" for label, value in card_lines(shown))
            self._waiting["text"] = f"{self._cards.waiting} more waiting"
        self._card.configure(state="normal")
        self._card.delete("1.0", "end")
        if body:
            self._card.insert("1.0", body)
        if kept is not None:
            self._card.count("1.0", "end", "update", "ypixels")
            self._card.yview_moveto(kept)
        self._card.configure(state="disabled")
        self._drawn_at = self._cards.shown_at

    def _arm_approve(self) -> None:
        """Enable Approve later if this same card is still shown and not decided.

        The timer does not ask can_approve. A tick a millisecond early would
        otherwise leave the button grey, and Cards.click still gates the send.
        """
        self._cancel_arm()
        if self._cards.shown is None:
            self._deny["state"] = "disabled"
            self._approve["state"] = "disabled"
            return
        self._deny["state"] = "normal"
        self._approve["state"] = "disabled"
        stamp = self._cards.shown_at

        def enable(expected: float | None = stamp) -> None:
            self._arm = None
            if self._cards.shown_at != expected or self._decided():
                return
            self._approve["state"] = "normal"

        self._arm = self._root.after(700, enable)

    def _decided(self) -> bool:
        return self._cards.shown_at is not None and self._cards.shown_at == self._decided_at

    def _on_approve(self, _event: object = None) -> None:
        """Approve button and Ctrl+Enter. A decided card sends nothing."""
        shown = self._cards.shown
        if shown is None or self._decided():
            return
        if self._cards.click(shown["id"], time.monotonic()) != "send":
            return
        self._decided_at = self._cards.shown_at
        self._approve["state"] = "disabled"
        self._deny["state"] = "disabled"
        self._send("approve", shown)

    def _on_deny(self) -> None:
        shown = self._cards.shown
        if shown is None or self._decided():
            return
        self._decided_at = self._cards.shown_at
        self._approve["state"] = "disabled"
        self._deny["state"] = "disabled"
        self._send("deny", shown)

    def _send(self, action: str, item: dict) -> None:
        tool = str(item["tool"])
        pending_id = item["id"]
        client = self._client

        def run() -> None:
            try:
                if action == "approve":
                    status, text = client.approve(pending_id)
                else:
                    status, text = client.deny(pending_id)
            except Exception:
                status, text = None, "no answer"
            self._out.put(("result", tool, status, text))

        threading.Thread(target=run, name="ui-decide", daemon=True).start()

    def _cancel_arm(self) -> None:
        if self._arm is None:
            return
        try:
            self._root.after_cancel(self._arm)
        except tkinter.TclError:
            pass
        self._arm = None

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
        self._cancel_arm()
        self._stop.set()
        self._thread.join(timeout=1.0)
