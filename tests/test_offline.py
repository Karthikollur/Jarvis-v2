"""Offline test (P8.3 A).

This covers Python code in this process. Ollama's own process, the UI and voice
are not covered. On Windows the default asyncio loop (ProactorEventLoop) connects
through ConnectEx, and a literal IP skips getaddrinfo, so an async connect to a
literal IP is not seen. A hostname is still caught at getaddrinfo.
"""

import contextlib
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tests.offline_guard import guard
from tests.test_core import _serve, answer, folders, make_core, tool_call

REPO = Path(__file__).resolve().parent.parent

CHILD = """\
import json
from tests.offline_guard import guard

with guard() as refused:
    import core.agent
    import bridge.app
    import bridge.tools
    import safety.policy
    import memory.store
    import memory.search
    import memory.embed
    import memory.ingest
print(json.dumps(refused))
"""


@pytest.fixture
def offline():
    with guard() as refused:
        yield refused


def test_guard_works(offline):
    sock = socket.socket()
    sock.settimeout(1)
    try:
        with pytest.raises(OSError, match="offline test:"):
            sock.connect(("192.0.2.1", 80))
    finally:
        sock.close()
    with pytest.raises(OSError, match="offline test:"):
        socket.getaddrinfo("example.com", 80)
    assert [(host, port) for host, port, _stack in offline] == [
        ("192.0.2.1", 80),
        ("example.com", 80),
    ]


def test_runtime_makes_no_outbound_connection(folders, offline):
    completed = subprocess.run(
        [sys.executable, "-c", CHILD],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    child_refused = json.loads(completed.stdout.strip().splitlines()[-1])
    assert child_refused == [], child_refused

    with contextlib.contextmanager(_serve)(folders) as live:
        _client, root, _storage, _base = live
        core, _engine, _client, _root, _storage, _base = make_core(
            live,
            [
                tool_call("list_dir", json.dumps({"path": str(root)})),
                answer("Listed."),
            ],
        )
        assert core.handle("list it") == "Listed."
        assert [(item.tool_name, item.success) for item in core.results] == [
            ("list_dir", True),
        ]
    assert offline == []
