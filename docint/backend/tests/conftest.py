"""Global pytest configuration: hermetic test env and non-local network guard."""

from __future__ import annotations

import os
import socket

import pytest

_LOCAL_HOSTS = {"", "127.0.0.1", "::1", "localhost"}


def pytest_configure(config: pytest.Config) -> None:
    """Force fake/local LLM settings when running hermetically (e.g., scripts/check.ps1)."""
    if os.environ.get("DOCINT_HERMETIC_TEST") == "1":
        os.environ["LLM_PROVIDER"] = "fake"
        os.environ["ENVIRONMENT"] = "demo"
        os.environ["OPENAI_API_KEY"] = ""
        os.environ["OPENAI_BASE_URL"] = ""


def _is_local_host(host: object) -> bool:
    if host is None:
        return True
    text = str(host).strip().lower()
    if text in _LOCAL_HOSTS:
        return True
    if text.startswith("127.") or text == "0.0.0.0":
        return True
    return False


@pytest.fixture(autouse=True)
def _block_non_local_network(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """Fail any non-injection test that attempts a network connection to a non-local host."""
    if request.node.get_closest_marker("injection") is not None:
        return

    orig_create_connection = socket.create_connection
    orig_socket_connect = socket.socket.connect

    def guarded_create_connection(address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) and address else address
        if not _is_local_host(host):
            raise RuntimeError(
                f"Test attempted network call to non-local host {host!r} "
                "without @pytest.mark.injection"
            )
        return orig_create_connection(address, *args, **kwargs)

    def guarded_socket_connect(self, address):
        if isinstance(address, tuple) and address:
            host = address[0]
            if not _is_local_host(host):
                raise RuntimeError(
                    f"Test attempted network call to non-local host {host!r} "
                    "without @pytest.mark.injection"
                )
        return orig_socket_connect(self, address)

    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
    monkeypatch.setattr(socket.socket, "connect", guarded_socket_connect)
