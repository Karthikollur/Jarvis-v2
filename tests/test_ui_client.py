"""P6.1 A: the ui-role bridge client."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib
import os
import socket
import threading
import time

import pytest
import uvicorn

from bridge.app import create_app, load_token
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


def test_non_ascii_token_raises_without_a_cause(tmp_path):
    path = tmp_path / "ui.token"
    path.write_bytes(b"\xff" + b"ab" * 31)
    with pytest.raises(RuntimeError, match="^Invalid ui token$") as raised:
        read_token(path)
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__
    assert "xff" not in str(raised.value).lower()
    assert _VALID not in str(raised.value)
