import importlib.util
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "requeue_ocr_quarantined.py"
_SPEC = importlib.util.spec_from_file_location("requeue_ocr_quarantined", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def test_is_ocr_false_quarantine_matches_timeouts_and_windows_console_crash():
    assert _MOD.is_ocr_false_quarantine("read: SandboxError('timeout: process killed after 120.0s')") is True
    assert (
        _MOD.is_ocr_false_quarantine(
            'read: SandboxError("crash: sandboxed process exited with code 3221225786: ")'
        )
        is True
    )


def test_is_ocr_false_quarantine_leaves_security_and_corrupt_files_alone():
    assert _MOD.is_ocr_false_quarantine("antivirus:Eicar-Test-Signature") is False
    assert _MOD.is_ocr_false_quarantine("read: FileRejectedError('corrupt pdf')") is False
    assert _MOD.is_ocr_false_quarantine("remote model not approved for real data (Q4)") is False
    assert _MOD.is_ocr_false_quarantine(None) is False
    assert _MOD.is_ocr_false_quarantine("") is False


def test_parse_ids_arg_handles_comma_and_space_lists():
    assert _MOD.parse_ids_arg(None) == []
    assert _MOD.parse_ids_arg(["a,b", " c "]) == ["a", "b", "c"]
    assert _MOD.ACTIVE_JOB_STATUSES == ("queued", "running")


def test_refuse_if_synthetic_digest_blocks_synthetic_sample():
    import hashlib
    from pathlib import Path

    import pytest

    s01 = Path(__file__).resolve().parents[3] / "data" / "samples" / "S01.pdf"
    digest = hashlib.sha256(s01.read_bytes()).digest()
    with pytest.raises(RuntimeError, match="Refusing to enqueue synthetic sample"):
        _MOD.refuse_if_synthetic_digest(digest, "doc-s01")
    _MOD.refuse_if_synthetic_digest(b"non-synthetic-bytes", "doc-real")
