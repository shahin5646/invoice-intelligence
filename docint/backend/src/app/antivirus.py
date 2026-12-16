"""Antivirus scanning protocol, BasicAntivirusScanner, and live ClamAV (clamd) INSTREAM scanner."""

import socket
import struct
from collections.abc import Iterable
from typing import Protocol

EICAR_SIGNATURE = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)


class AntivirusScanner(Protocol):
    def scan(self, data: bytes) -> tuple[bool, str | None]: ...


class BasicAntivirusScanner:
    """Deterministic scanner detecting EICAR test payloads (unit-test / offline fallback)."""

    def scan(self, data: bytes) -> tuple[bool, str | None]:
        if EICAR_SIGNATURE in data:
            return False, "Eicar-Test-Signature"
        return True, None


class ClamdAntivirusScanner:
    """Live ClamAV daemon scanner over TCP using the zINSTREAM protocol (stdlib socket only)."""

    def __init__(self, host: str = "clamd", port: int = 3310, timeout_s: float = 15.0) -> None:
        self.host = host
        self.port = port
        self.timeout_s = timeout_s

    def scan_chunks(self, chunks: Iterable[bytes]) -> tuple[bool, str | None]:
        with socket.create_connection((self.host, self.port), timeout=self.timeout_s) as sock:
            sock.settimeout(self.timeout_s)
            sock.sendall(b"zINSTREAM\0")
            for chunk in chunks:
                if not chunk:
                    continue
                sock.sendall(struct.pack("!I", len(chunk)) + chunk)
            sock.sendall(struct.pack("!I", 0))
            reply = b""
            while True:
                buf = sock.recv(4096)
                if not buf:
                    break
                reply += buf
                if b"\0" in buf or b"\n" in buf:
                    break
        text = reply.rstrip(b"\0\r\n").decode("utf-8", errors="replace").strip()
        if text.endswith("OK"):
            return True, None
        if "FOUND" in text:
            sig = text.removeprefix("stream:").removesuffix("FOUND").strip()
            return False, sig or "ClamAV-Detected"
        raise RuntimeError(f"Unexpected clamd response: {text!r}")

    def scan(self, data: bytes) -> tuple[bool, str | None]:
        chunk_size = 65536
        return self.scan_chunks(
            data[i : i + chunk_size] for i in range(0, len(data), chunk_size)
        )


def build_antivirus_scanner(settings) -> AntivirusScanner:
    """Return ClamdAntivirusScanner when ANTIVIRUS_MODE=clamd, else BasicAntivirusScanner."""
    if getattr(settings, "antivirus_mode", "basic") == "clamd":
        return ClamdAntivirusScanner(
            host=getattr(settings, "clamd_host", "clamd"),
            port=int(getattr(settings, "clamd_port", 3310)),
        )
    return BasicAntivirusScanner()
