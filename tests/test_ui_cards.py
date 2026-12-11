"""P6.3 B: the approval card model. No window."""

import pytest

from ui.cards import Cards, card_lines, escape


def _item(**overrides):
    item = {
        "id": "ab" * 16,
        "task_id": "task",
        "tool": "delete_file",
        "args": {"path": r"C:\JarvisSandbox\a.txt"},
        "paths": {"path": r"C:\JarvisSandbox\a.txt"},
        "reason": "T2",
        "age": 1.0,
        "time_left": 119.0,
    }
    item.update(overrides)
    return item


@pytest.mark.parametrize(
    ("raw", "escaped"),
    [
        ("\u202e", r"\u202e"),
        ("\u2066", r"\u2066"),
        ("\u200b", r"\u200b"),
        ("\u2028", r"\u2028"),
        ("\n", r"\u000a"),
        ("\x00", r"\u0000"),
        ("\ud800", r"\ud800"),
        ("\u2029", r"\u2029"),
        (chr(0xE0001), r"\U000e0001"),
    ],
    ids=["U+202E", "U+2066", "U+200B", "U+2028", "newline", "nul", "surrogate", "U+2029", "U+E0001"],
)
def test_escape_special(raw, escaped):
    assert escape(raw) == escaped
    assert escape(f"a{raw}b") == f"a{escaped}b"


def test_plain_windows_path_is_unchanged():
    path = r"C:\JarvisSandbox\notes.txt"
    assert escape(path) == path


def test_card_lines_order_and_whole_seconds():
    lines = card_lines(_item(
        tool="move_files",
        reason="T2",
        time_left=80.9,
        args={
            "destination": r"C:\JarvisSandbox\box",
            "sources": [r"C:\JarvisSandbox\a.txt", r"C:\JarvisSandbox\b.txt"],
            "note": "hello",
            "count": 3,
        },
        paths={
            "destination": r"C:\JarvisSandbox\box",
            "sources": [r"C:\JarvisSandbox\a.txt", r"C:\JarvisSandbox\b.txt"],
        },
    ))
    assert lines == [
        ("tool", "move_files"),
        ("reason", "T2"),
        ("destination", r"C:\JarvisSandbox\box"),
        ("sources", r"C:\JarvisSandbox\a.txt"),
        ("sources", r"C:\JarvisSandbox\b.txt"),
        ("count", "3"),
        ("note", "hello"),
        ("time left", "80"),
    ]


def test_batch_of_20_is_complete_and_in_order():
    sources = [f"C:\\JarvisSandbox\\f{i:02}.txt" for i in range(20)]
    lines = card_lines(_item(
        tool="move_files",
        args={"destination": r"C:\JarvisSandbox\box", "sources": sources},
        paths={"destination": r"C:\JarvisSandbox\box", "sources": sources},
    ))
    assert [value for label, value in lines if label == "sources"] == sources


def test_long_path_is_whole():
    path = r"C:\JarvisSandbox" + "\\" + ("a" * (300 - len(r"C:\JarvisSandbox") - 1))
    assert len(path) == 300
    lines = card_lines(_item(paths={"path": path}, args={"path": path}))
    assert ("path", path) in lines


def test_lookalike_folder_shows_the_escape():
    plain = r"C:\JarvisSandbox"
    twin = "C:\\JarvisSandbox\u200b"
    lines = card_lines(_item(
        paths={"left": plain, "right": twin},
        args={"left": plain, "right": twin},
    ))
    assert ("left", plain) in lines
    assert ("right", "C:\\JarvisSandbox\\u200b") in lines


def test_sentence_name_is_only_a_value():
    path = r"C:\JarvisSandbox\approved by Karthik.txt"
    lines = card_lines(_item(paths={"path": path}, args={"path": path}))
    assert "approved by Karthik.txt" not in [label for label, _value in lines]
    assert ("path", path) in lines


def test_bidi_in_a_name_shows_the_escape():
    path = "C:\\JarvisSandbox\\approved\u202e.txt"
    lines = card_lines(_item(paths={"path": path}, args={"path": path}))
    value = next(value for label, value in lines if label == "path")
    assert value == "C:\\JarvisSandbox\\approved\\u202e.txt"
    assert "\u202e" not in value


def test_oldest_is_shown_and_waiting_counts_the_rest():
    older = _item(id="a" * 32, age=10)
    newer = _item(id="b" * 32, age=1)
    cards = Cards()
    cards.update([newer, older], 0)
    assert cards.shown["id"] == older["id"]
    assert cards.waiting == 1


def test_equal_age_picks_the_smaller_id():
    low = _item(id="0" * 32, age=3)
    high = _item(id="f" * 32, age=3)
    cards = Cards()
    cards.update([high, low], 0)
    assert cards.shown["id"] == low["id"]


def test_ten_polls_keep_one_shown_at():
    cards = Cards()
    item = _item(age=1, time_left=100)
    cards.update([item], 0)
    for n in range(1, 11):
        cards.update([{**item, "age": 1 + n, "time_left": 100 - n}], n)
    assert cards.shown_at == 0
    assert cards.shown["time_left"] == 90


def test_changed_paths_reset_the_clock():
    cards = Cards()
    item = _item()
    cards.update([item], 0)
    changed = {**item, "paths": {"path": r"C:\JarvisSandbox\other.txt"}}
    cards.update([changed], 50)
    assert cards.shown_at == 50


def test_cyrillic_path_warns():
    letter = "\u0430"  # Cyrillic а
    path = f"C:\\JarvisSandbox\\{letter}.txt"
    lines = card_lines(_item(paths={"path": path}, args={"path": path}))
    assert letter in next(value for label, value in lines if label == "path")
    assert lines[-1] == ("warning", "a path has non-ASCII characters")
    batch = card_lines(_item(
        paths={"sources": [path]},
        args={"sources": [path]},
    ))
    assert batch[-1] == ("warning", "a path has non-ASCII characters")


def test_ascii_card_has_no_warning():
    lines = card_lines(_item())
    assert all(label != "warning" for label, _value in lines)


def test_non_ascii_argument_does_not_warn():
    lines = card_lines(_item(
        args={"path": r"C:\JarvisSandbox\a.txt", "title": "файл"},
        paths={"path": r"C:\JarvisSandbox\a.txt"},
    ))
    assert ("title", "файл") in lines
    assert all(label != "warning" for label, _value in lines)


def test_click_waits_then_the_next_clock_starts_fresh():
    older = _item(id="a" * 32, age=10)
    newer = _item(id="b" * 32, age=1)
    cards = Cards()
    cards.update([newer, older], 0)
    assert cards.click(older["id"], 0.5) == "too soon"
    assert cards.click(older["id"], 0.7) == "send"
    cards.update([newer], 5)
    assert cards.click(older["id"], 5) == "expired"
    assert cards.shown["id"] == newer["id"]
    assert cards.shown_at == 5
    assert cards.click(newer["id"], 5.5) == "too soon"
    assert cards.click(newer["id"], 6) == "send"


def test_click_expired_when_the_poll_drops_the_shown_card():
    """The shown card stays; only the poll is cleared. update([]) would hide this check."""
    cards = Cards()
    item = _item()
    cards.update([item], 0)
    cards._items = []
    assert cards.click(item["id"], 1) == "expired"


def test_clear_drops_the_card():
    cards = Cards()
    item = _item()
    cards.update([item], 0)
    cards.clear()
    assert cards.shown is None
    assert cards.waiting == 0
    assert cards.click(item["id"], 5) == "expired"
