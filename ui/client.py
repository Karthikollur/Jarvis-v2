"""ui-role bridge client. Reads the ui token. Never creates it."""

import http.client
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN = Path(os.environ["LOCALAPPDATA"]) / "Jarvis" / "ui.token"


def _require_token(token: str) -> str:
    if re.fullmatch(r"[0-9a-f]{64}", token) is None:
        raise RuntimeError("Invalid ui token")
    return token


def read_token(path: Path = TOKEN) -> str:
    """The ui token as ASCII hex. Fixed errors, and never the file's bytes."""
    folder = path.parent
    if path.is_symlink() or path.is_junction() or folder.is_symlink() or folder.is_junction():
        raise RuntimeError("Unsafe token file")
    try:
        text = path.read_text(encoding="ascii")
    except FileNotFoundError:
        raise RuntimeError("ui token not found: start the bridge once")
    except UnicodeDecodeError:
        raise RuntimeError("Invalid ui token") from None
    return _require_token(text)


def _require_loopback(base: str) -> str:
    parts = urllib.parse.urlsplit(base)
    if (
        parts.scheme != "http"
        or parts.hostname != "127.0.0.1"
        or parts.port is None
        or parts.username is not None
        or parts.password is not None
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise ValueError("bridge must be loopback")
    return base


class UiClient:
    """GET /health on the bridge. The opener ignores proxy environment variables."""

    # Built per process, not per call. ProxyHandler({}) is what blocks HTTP_PROXY.
    _opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def __init__(self, base: str = "http://127.0.0.1:8765", token: str | None = None) -> None:
        self._base = _require_loopback(base)
        self._token = read_token() if token is None else _require_token(token)

    def health(self) -> str:
        request = urllib.request.Request(
            self._base + "/health",
            headers={"x-jarvis-token": self._token},
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=2) as response:
                response.read()
            return "ok"
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                return "refused"
            return f"error {error.code}"
        except (OSError, http.client.HTTPException):
            return "down"
