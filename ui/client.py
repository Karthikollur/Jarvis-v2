"""ui-role bridge client. Reads the ui token. Never creates it."""

import http.client
import json
import math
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


_ITEM_KEYS = frozenset({"id", "task_id", "tool", "args", "paths", "reason", "age", "time_left"})


def _finite_time(value: object) -> bool:
    """A non-negative finite number. bool is an int, and json.loads accepts Infinity."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def _string_keys(value: object) -> bool:
    return isinstance(value, dict) and all(isinstance(key, str) for key in value)


def _path_value(value: object) -> bool:
    if isinstance(value, str):
        return True
    return isinstance(value, list) and all(isinstance(part, str) for part in value)


def _valid_item(item: object) -> bool:
    if not isinstance(item, dict) or set(item) != _ITEM_KEYS:
        return False
    if not isinstance(item["id"], str) or re.fullmatch(r"[0-9a-f]{32}", item["id"]) is None:
        return False
    if not isinstance(item["task_id"], str) or not isinstance(item["tool"], str):
        return False
    if not _string_keys(item["args"]):
        return False
    paths = item["paths"]
    if not _string_keys(paths) or not all(_path_value(value) for value in paths.values()):
        return False
    if item["reason"] not in ("T2", "tainted T1"):
        return False
    return _finite_time(item["age"]) and _finite_time(item["time_left"])


def parse_pending(body: bytes | str) -> list[dict] | None:
    """The pending list, or None when any field is outside the bridge shape."""
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(parsed, dict) or set(parsed) != {"pending"}:
        return None
    items = parsed["pending"]
    if not isinstance(items, list) or len(items) > 16:
        return None
    seen: set[str] = set()
    for item in items:
        if not _valid_item(item) or item["id"] in seen:
            return None
        seen.add(item["id"])
    return items


def _detail(raw: bytes) -> str:
    try:
        parsed = json.loads(raw or b"{}")
    except (ValueError, UnicodeDecodeError, RecursionError):
        return "no answer"
    if isinstance(parsed, dict) and isinstance(parsed.get("detail"), str):
        return parsed["detail"]
    return "no answer"


class UiClient:
    """ui-role calls. The opener ignores proxy environment variables."""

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

    def pending(self) -> tuple[str, list[dict] | None]:
        """GET /pending. The list comes back only with ok."""
        request = urllib.request.Request(
            self._base + "/pending",
            headers={"x-jarvis-token": self._token},
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=2) as response:
                items = parse_pending(response.read())
            if items is None:
                return "bad answer", None
            return "ok", items
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                return "refused", None
            return f"error {error.code}", None
        except (OSError, http.client.HTTPException):
            return "down", None

    def approve(self, pending_id: str) -> tuple[int | None, str]:
        return self._decide("/approve", pending_id, "done")

    def deny(self, pending_id: str) -> tuple[int | None, str]:
        return self._decide("/deny", pending_id, "denied")

    def _decide(self, path: str, pending_id: str, ok_text: str) -> tuple[int | None, str]:
        if not isinstance(pending_id, str) or re.fullmatch(r"[0-9a-f]{32}", pending_id) is None:
            raise ValueError("invalid pending id")
        request = urllib.request.Request(
            self._base + path,
            data=json.dumps({"pending_id": pending_id}).encode(),
            headers={
                "x-jarvis-token": self._token,
                "content-type": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=10) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        except (OSError, http.client.HTTPException):
            return None, "no answer"
        if status == 200:
            return 200, ok_text
        return status, _detail(raw)
