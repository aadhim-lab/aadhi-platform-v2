import pytest

from app.audit import redact
from app.security import decrypt_secret, encrypt_secret, validate_password_strength
from app.services import scanners, storage


def test_redaction_removes_tokens():
    s = redact("token ghp_abcdefghijklmnopqrstuvwxyz0123456789 and sk-ant-api03-abcdefghijklmnop")
    assert "abcdefghijklmnopqrstuvwxyz0123" not in s
    assert "[REDACTED]" in s


def test_encryption_roundtrip():
    enc = encrypt_secret("s3cret-value")
    assert "s3cret" not in enc
    assert decrypt_secret(enc) == "s3cret-value"


@pytest.mark.parametrize("path", ["../etc/passwd", "/abs/../../x", "a/../../b", ".git/config"])
def test_unsafe_paths_rejected(path):
    with pytest.raises(ValueError):
        storage.safe_rel_path(path)


def test_safe_path_normalised():
    assert storage.safe_rel_path("/src/app.py") == "src/app.py"


def test_password_policy():
    with pytest.raises(ValueError):
        validate_password_strength("short")
    validate_password_strength("LongEnoughPassw0rd")


def test_scanners_detect_issues():
    files = {
        "app.py": "import subprocess\nsubprocess.run(cmd, shell=True)\nAWS='AKIAABCDEFGHIJKLMNOP'\n",
        "bad.py": "def x(:\n",
        "ok.json": "{\"a\": 1}",
    }
    sec = scanners.secret_scan(files)
    sast = scanners.sast_scan(files)
    assert any(f["rule"] == "aws-access-key" for f in sec)
    assert any(f["rule"] == "py-shell-true" for f in sast)
    rep = scanners.static_checks(files)
    assert rep["failed"] == 1 and rep["passed"] == 2
