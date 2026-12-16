"""Killable subprocess sandbox with memory, CPU, time limits and stripped environment."""
import asyncio
import ctypes
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.reading.preprocess import FileInfo, FileRejectedError, ReadingLimits
from app.reading.types import OcrDoc, OcrLine


@dataclass(frozen=True)
class SandboxLimits:
    timeout_s: float = 180.0
    max_memory_mb: int = 2048
    cpu_seconds: int = 180


class SandboxError(RuntimeError):
    """Raised when a sandboxed parser/OCR process times out, exceeds memory, or crashes."""

    def __init__(self, code: str, reason: str) -> None:
        self.code = code
        self.reason = reason
        super().__init__(f"{code}: {reason}")


def _clean_env() -> dict[str, str]:
    """Pass only minimal OS/runtime vars; strip secrets and proxy/network config."""
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "HOME", "PYTHONPATH")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["NO_PROXY"] = "*"
    env["HTTP_PROXY"] = ""
    env["HTTPS_PROXY"] = ""
    env["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _posix_preexec(limits: SandboxLimits):
    def _apply() -> None:
        import resource

        mem_bytes = limits.max_memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_seconds, limits.cpu_seconds))

    return _apply


def _win_rss_bytes(pid: int) -> int | None:
    """Return WorkingSetSize in bytes for a Windows process, or None if unavailable."""
    if sys.platform != "win32":
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_VM_READ = 0x0010

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        return None
    try:
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
            return int(pmc.WorkingSetSize)
        return None
    finally:
        kernel32.CloseHandle(handle)


async def run_sandboxed_call(
    target: str,
    args: list,
    kwargs: dict | None = None,
    limits: SandboxLimits | None = None,
) -> dict:
    """Execute a target in a killable child process with time/CPU/memory limits and no secrets."""
    limits = limits or SandboxLimits()
    payload = json.dumps({"target": target, "args": args, "kwargs": kwargs or {}}).encode("utf-8")

    proc_kwargs: dict = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "env": _clean_env(),
    }
    if sys.platform != "win32":
        proc_kwargs["preexec_fn"] = _posix_preexec(limits)
    else:
        proc_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    proc = subprocess.Popen(
        [sys.executable, "-m", "app.reading._sandbox_entry"], **proc_kwargs
    )

    mem_limit_bytes = limits.max_memory_mb * 1024 * 1024

    async def _watch_memory() -> None:
        while proc.poll() is None:
            rss = _win_rss_bytes(proc.pid)
            if rss is not None and rss > mem_limit_bytes:
                proc.kill()
                raise SandboxError("memory_limit", f"process exceeded {limits.max_memory_mb} MB")
            await asyncio.sleep(0.05)

    mem_task = asyncio.create_task(_watch_memory()) if sys.platform == "win32" else None
    try:
        stdout, stderr = await asyncio.wait_for(
            asyncio.to_thread(proc.communicate, payload), timeout=limits.timeout_s
        )
    except asyncio.TimeoutError as exc:
        proc.kill()
        await asyncio.to_thread(proc.wait)
        raise SandboxError("timeout", f"process killed after {limits.timeout_s}s") from exc
    except BaseException:
        if proc.poll() is None:
            proc.kill()
            await asyncio.to_thread(proc.wait)
        raise
    finally:
        if mem_task is not None:
            mem_task.cancel()
            await asyncio.gather(mem_task, return_exceptions=True)

    if proc.returncode != 0:
        msg = stderr.decode(errors="replace")[-200:]
        raise SandboxError("crash", f"sandboxed process exited with code {proc.returncode}: {msg}")

    out = json.loads(stdout.decode("utf-8"))
    if not out.get("ok"):
        if out.get("error_type") == "FileRejectedError":
            raise FileRejectedError(out["code"], out["reason"])
        raise SandboxError("error", str(out))
    return out["result"]


@dataclass(frozen=True)
class PreparedDocument:
    """Result of sandboxed file validation, preview rendering, QR decode, and PDF text check."""

    page_count: int
    ocr: OcrDoc | None = None
    ocr_disabled_scan: bool = False
    qr_payload: dict | None = None
    preview_paths: tuple[Path, ...] = field(default_factory=tuple)
    ocr_paths: tuple[Path, ...] = field(default_factory=tuple)


def _deserialize_ocr_doc(data: dict) -> OcrDoc:
    return OcrDoc(
        lines=[
            OcrLine(
                page=ln["page"],
                line_id=ln["line_id"],
                text=ln["text"],
                bbox=tuple(ln["bbox"]),
                conf=ln["conf"],
                source=ln["source"],
            )
            for ln in data["lines"]
        ],
        page_count=data["page_count"],
        source=data["source"],
    )


async def check_file_limits_sandboxed(
    path: Path,
    limits: ReadingLimits | None = None,
    sandbox_limits: SandboxLimits | None = None,
) -> FileInfo:
    """Validate PDF/image limits inside a killable sandboxed process."""
    limits = limits or ReadingLimits()
    data = await run_sandboxed_call(
        "check_file_limits",
        [str(path), asdict(limits)],
        limits=sandbox_limits,
    )
    return FileInfo(kind=data["kind"], size_bytes=data["size_bytes"], pages=data["pages"])


async def prepare_document_sandboxed(
    path: Path,
    work_dir: Path,
    limits: ReadingLimits | None = None,
    sandbox_limits: SandboxLimits | None = None,
    *,
    ocr_mode: str = "auto",
) -> PreparedDocument:
    """Validate, render previews/cleaned scan PNGs, decode QR, and read digital PDF text in sandbox."""
    limits = limits or ReadingLimits()
    data = await run_sandboxed_call(
        "prepare_document",
        [str(path), str(work_dir), asdict(limits), ocr_mode],
        limits=sandbox_limits,
    )
    ocr_raw = data.get("ocr")
    return PreparedDocument(
        page_count=int(data["page_count"]),
        ocr=_deserialize_ocr_doc(ocr_raw) if ocr_raw is not None else None,
        ocr_disabled_scan=bool(data.get("ocr_disabled_scan")),
        qr_payload=data.get("qr_payload"),
        preview_paths=tuple(Path(p) for p in data.get("preview_paths", ())),
        ocr_paths=tuple(Path(p) for p in data.get("ocr_paths", ())),
    )


async def read_document_sandboxed(
    path: Path,
    limits: ReadingLimits | None = None,
    sandbox_limits: SandboxLimits | None = None,
) -> OcrDoc:
    """Read a PDF or image in a killable sandboxed process."""
    limits = limits or ReadingLimits()
    data = await run_sandboxed_call(
        "read_document",
        [str(path), asdict(limits)],
        limits=sandbox_limits,
    )
    return _deserialize_ocr_doc(data)
