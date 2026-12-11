"""Jarvis panel. `uv run python -m ui`."""

import tkinter

from ui.app import Panel
from ui.client import UiClient


def open_panel(root: tkinter.Misc) -> Panel | None:
    """The panel, or a label and no worker when the ui token cannot be read."""
    try:
        client = UiClient()
    except (RuntimeError, OSError) as error:
        root.title("Jarvis")
        root.attributes("-topmost", True)
        root.resizable(False, False)
        tkinter.Label(root, text=str(error), wraplength=300).pack()
        return None
    return Panel(root, client)


def main() -> None:
    root = tkinter.Tk()
    open_panel(root)
    root.mainloop()


if __name__ == "__main__":
    main()
