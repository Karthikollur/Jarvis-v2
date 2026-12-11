"""P6.1 A: the ui-role bridge client. P6.3 A: pending, approve, deny."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib
import json
import os
import socket
import urllib.request
import threading
import time
from contextlib import contextmanager

import pytest
import uvicorn

from bridge.app import create_app, load_token
from safety.policy import MAX_SECONDS
from ui.client import UiClient, read_token

_VALID = "ab" * 32


@pytest.fixture
def bridge(tmp_path):
    """A real bridge on a free loopback port. Yields (base, storage)."""
    storage = tmp_path / "storage"
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    app = create_app(storage, roots=[tmp_path], protected=[], hotkey=None)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", workers=1)
    )
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() >= deadline or not thread.is_alive():
                pytest.fail("bridge did not start")
            time.sleep(0.05)
        yield f"http://127.0.0.1:{port}", storage
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


@pytest.fixture
def fake_health():
    """Loopback GET /health that always answers 500."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, _format, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_health_ok_for_the_ui_token_and_refused_for_zeros(bridge):
    base, storage = bridge
    token = load_token(storage, "ui.token")
    assert UiClient(base, token=token).health() == "ok"
    assert UiClient(base, token="0" * 64).health() == "refused"


def test_http_500_is_an_error(fake_health):
    assert UiClient(fake_health, token="0" * 64).health() == "error 500"


def test_closed_port_is_down():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert UiClient(f"http://127.0.0.1:{port}", token="0" * 64).health() == "down"


def test_garbage_answer_is_down():
    ready = threading.Event()
    port: list[int] = []
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(5)

    def serve() -> None:
        port.append(listener.getsockname()[1])
        ready.set()
        try:
            conn, _addr = listener.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(2)
            data = b""
            try:
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
            except OSError:
                return
            conn.sendall(b"garbage\r\n\r\n")

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert ready.wait(5)
    try:
        assert UiClient(f"http://127.0.0.1:{port[0]}", token="0" * 64).health() == "down"
    finally:
        listener.close()
        thread.join(timeout=5)


def test_rejects_xyz_and_uppercase_tokens():
    with pytest.raises(RuntimeError, match="^Invalid ui token$") as short:
        UiClient(token="xyz")
    assert "xyz" not in str(short.value)
    with pytest.raises(RuntimeError, match="^Invalid ui token$") as upper:
        UiClient(token="A" * 64)
    assert "A" * 64 not in str(upper.value)


def test_proxy_env_is_ignored(fake_health, monkeypatch):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    dead = sock.getsockname()[1]
    sock.close()
    proxy = f"http://127.0.0.1:{dead}"
    monkeypatch.setenv("HTTP_PROXY", proxy)
    monkeypatch.setenv("http_proxy", proxy)
    # The opener is built when the module loads. Reload after the env is set, so a
    # build_opener() with no ProxyHandler({}) would capture this dead proxy.
    import ui.client as client_mod

    reloaded = importlib.reload(client_mod)
    try:
        assert reloaded.UiClient(fake_health, token="0" * 64).health() == "error 500"
    finally:
        importlib.reload(client_mod)


@pytest.mark.parametrize(
    "base",
    [
        "http://192.168.1.5:8765",
        "http://localhost:8765",
        "http://127.0.0.1:80@example.com",
        "https://127.0.0.1:8765",
        "http://127.0.0.1:8765/x",
        "http://127.0.0.1",
    ],
)
def test_bad_base_raises(base):
    with pytest.raises(ValueError):
        UiClient(base, token="0" * 64)


def test_read_token_errors_hide_the_token_text(tmp_path):
    good = tmp_path / "good"
    good.write_text(_VALID, encoding="ascii")
    assert read_token(good) == _VALID
    assert _VALID not in repr(UiClient(token=_VALID))

    missing = tmp_path / "missing"
    short = tmp_path / "short"
    short.write_text("a" * 63, encoding="ascii")
    upper = tmp_path / "upper"
    upper.write_text("A" * 64, encoding="ascii")
    cases = [
        (missing, "ui token not found: start the bridge once"),
        (short, "Invalid ui token"),
        (upper, "Invalid ui token"),
    ]
    for path, message in cases:
        with pytest.raises(RuntimeError, match=f"^{message}$") as raised:
            read_token(path)
        text = str(raised.value)
        assert _VALID not in text
        assert "A" * 64 not in text
        if path.exists():
            assert path.read_text(encoding="ascii") not in text


def test_read_token_refuses_a_symlink(tmp_path):
    real = tmp_path / "real"
    real.write_text(_VALID, encoding="ascii")
    link = tmp_path / "link"
    try:
        os.symlink(real, link)
    except OSError:
        pytest.skip("this account may not create symlinks")
    with pytest.raises(RuntimeError, match="^Unsafe token file$") as raised:
        read_token(link)
    assert _VALID not in str(raised.value)


def test_read_token_refuses_a_junction_folder(tmp_path):
    import _winapi

    real = tmp_path / "real"
    real.mkdir()
    (real / "ui.token").write_text(_VALID, encoding="ascii")
    jump = tmp_path / "jump"
    _winapi.CreateJunction(str(real), str(jump))
    with pytest.raises(RuntimeError, match="^Unsafe token file$") as raised:
        read_token(jump / "ui.token")
    assert _VALID not in str(raised.value)


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _core_post(opener, base, token, path, body):
    request = urllib.request.Request(
        base + path,
        data=json.dumps(body).encode(),
        headers={"x-jarvis-token": token, "content-type": "application/json"},
        method="POST",
    )
    with opener.open(request, timeout=10) as response:
        return response.status, json.loads(response.read())


def _queue_delete(base, storage, name):
    victim = storage.parent / name
    victim.write_text("keep", encoding="ascii")
    opener = _opener()
    token = load_token(storage)
    _status, task = _core_post(opener, base, token, "/task", {})
    status, queued = _core_post(
        opener, base, token, "/tool",
        {"task_id": task["task_id"], "tool": "delete_file", "args": {"path": str(victim)}},
    )
    assert status == 202
    return victim, queued["pending_id"], task["task_id"]


def test_pending_deny_and_approve_against_a_real_bridge(bridge):
    base, storage = bridge
    client = UiClient(base, token=load_token(storage, "ui.token"))
    assert client.pending() == ("ok", [])
    assert UiClient(base, token="0" * 64).pending() == ("refused", None)

    victim, pending_id, task_id = _queue_delete(base, storage, "old.txt")
    state, items = client.pending()
    assert state == "ok"
    assert len(items) == 1
    item = items[0]
    assert set(item) == {"id", "task_id", "tool", "args", "paths", "reason", "age", "time_left"}
    assert item["id"] == pending_id
    assert item["task_id"] == task_id
    assert item["tool"] == "delete_file"
    assert item["reason"] == "T2"
    assert item["args"] == {"path": str(victim)}
    assert item["paths"] == {"path": str(victim)}
    assert type(item["age"]) is not bool and item["age"] >= 0
    assert type(item["time_left"]) is not bool
    assert 0 <= item["time_left"] <= MAX_SECONDS

    assert client.deny(pending_id) == (200, "denied")
    assert victim.read_text(encoding="ascii") == "keep"
    assert client.pending() == ("ok", [])

    second, second_id, _task = _queue_delete(base, storage, "next.txt")
    assert client.approve(second_id) == (200, "done")
    assert not second.exists()
    kept = list((storage / "quarantine").glob("*/item"))
    assert len(kept) == 1
    assert kept[0].read_text(encoding="utf-8") == "keep"
    assert client.approve(second_id) == (404, "Unknown pending action")


def _pending_item(**overrides):
    item = {
        "id": "ab" * 16,
        "task_id": "task",
        "tool": "delete_file",
        "args": {"path": "C:\\JarvisSandbox\\a.txt"},
        "paths": {"path": "C:\\JarvisSandbox\\a.txt"},
        "reason": "T2",
        "age": 1,
        "time_left": 119,
    }
    item.update(overrides)
    return item


def _pending_body(items):
    return json.dumps({"pending": items}).encode()


@contextmanager
def _serve(body: bytes):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            served.append(self.path)

        def log_message(self, _format, *_args):
            return

    served: list[str] = []
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", served
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _bad_bodies():
    missing = _pending_item()
    missing.pop("tool")
    seventeen = [_pending_item(id=f"{i:032x}") for i in range(17)]
    infinite = _pending_item(age=float("inf"))
    flagged = _pending_item(time_left=True)
    return [
        ("missing field", _pending_body([missing])),
        ("id of 31 chars", _pending_body([_pending_item(id="a" * 31)])),
        ("reason T3", _pending_body([_pending_item(reason="T3")])),
        ("path number", _pending_body([_pending_item(paths={"path": 1})])),
        ("17 items", _pending_body(seventeen)),
        ("duplicate id", _pending_body([_pending_item(), _pending_item()])),
        ("not json", b"not-json"),
        ("infinity", json.dumps({"pending": [infinite]}).encode()),
        ("bool", _pending_body([flagged])),
    ]


@pytest.mark.parametrize(
    "body",
    [body for _label, body in _bad_bodies()],
    ids=[label for label, _body in _bad_bodies()],
)
def test_bad_pending_answer(body):
    with _serve(body) as (base, _served):
        assert UiClient(base, token="0" * 64).pending() == ("bad answer", None)


def test_pending_accepts_a_path_list():
    item = _pending_item(paths={"destination": "C:\\box", "sources": ["a", "b"]})
    with _serve(_pending_body([item])) as (base, _served):
        assert UiClient(base, token="0" * 64).pending() == ("ok", [item])


def test_pending_http_500_is_an_error(fake_health):
    assert UiClient(fake_health, token="0" * 64).pending() == ("error 500", None)


def test_pending_closed_port_is_down():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert UiClient(f"http://127.0.0.1:{port}", token="0" * 64).pending() == ("down", None)


def test_approve_rejects_a_bad_id_before_any_request():
    with _serve(b"{}") as (base, served):
        client = UiClient(base, token="0" * 64)
        bad = "a" * 31
        with pytest.raises(ValueError, match="^invalid pending id$") as raised:
            client.approve(bad)
        assert bad not in str(raised.value)
        with pytest.raises(ValueError, match="^invalid pending id$"):
            client.deny("not-an-id")
        assert served == []


def test_approve_closed_port_is_no_answer():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    client = UiClient(f"http://127.0.0.1:{port}", token="ab" * 32)
    assert client.approve("ab" * 16) == (None, "no answer")
    assert client.deny("ab" * 16) == (None, "no answer")


def _deep_list() -> bytes:
    """Nested past the recursion limit. Built as bytes so the test itself does not recurse."""
    return b"[" * 100_000 + b"0" + b"]" * 100_000


def test_deeply_nested_pending_is_bad_answer():
    with _serve(_deep_list()) as (base, _served):
        assert UiClient(base, token="0" * 64).pending() == ("bad answer", None)


def test_deeply_nested_error_body_is_no_answer():
    body = _deep_list()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            # Unread POST bytes make Windows reset the socket and drop the reply.
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(500)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        assert UiClient(base, token="0" * 64).approve("ab" * 16) == (500, "no answer")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_non_ascii_token_raises_without_a_cause(tmp_path):
    path = tmp_path / "ui.token"
    path.write_bytes(b"\xff" + b"ab" * 31)
    with pytest.raises(RuntimeError, match="^Invalid ui token$") as raised:
        read_token(path)
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__
    assert "xff" not in str(raised.value).lower()
    assert _VALID not in str(raised.value)
