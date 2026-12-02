"""Patch the four socket calls the offline test watches. Yields refused attempts."""

import contextlib
import socket
import traceback

_ALLOWED = ("127.0.0.1", "::1", "localhost")


def _host_port(address):
    if isinstance(address, tuple):
        host = address[0]
        port = address[1] if len(address) > 1 else None
        return host, port
    return address, None


def _refuse(refused, host, port, address):
    if host in _ALLOWED:
        return
    refused.append((host, port, "".join(traceback.format_stack())))
    raise OSError(f"offline test: {address}")


@contextlib.contextmanager
def guard():
    """Record non-loopback attempts, then put the four functions back."""
    refused = []
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    create_connection = socket.create_connection
    getaddrinfo = socket.getaddrinfo

    def patched_connect(self, address):
        host, port = _host_port(address)
        _refuse(refused, host, port, address)
        return connect(self, address)

    def patched_connect_ex(self, address):
        host, port = _host_port(address)
        _refuse(refused, host, port, address)
        return connect_ex(self, address)

    def patched_create_connection(address, *args, **kwargs):
        host, port = _host_port(address)
        _refuse(refused, host, port, address)
        return create_connection(address, *args, **kwargs)

    def patched_getaddrinfo(host, port, *args, **kwargs):
        _refuse(refused, host, port, (host, port))
        return getaddrinfo(host, port, *args, **kwargs)

    socket.socket.connect = patched_connect
    socket.socket.connect_ex = patched_connect_ex
    socket.create_connection = patched_create_connection
    socket.getaddrinfo = patched_getaddrinfo
    try:
        yield refused
    finally:
        socket.socket.connect = connect
        socket.socket.connect_ex = connect_ex
        socket.create_connection = create_connection
        socket.getaddrinfo = getaddrinfo
