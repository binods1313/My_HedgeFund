import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher")
ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "scripts" / "worker_ipc_launcher.ps1"


def _validate(*args):
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
         "Bypass", "-File", str(LAUNCHER), "-ValidateOnly", *args],
        capture_output=True, text=True, timeout=30,
    )


def test_launcher_compiles_without_credentials_or_child():
    result = _validate()
    assert result.returncode == 0, result.stderr


def test_launcher_rejects_unexpected_role():
    result = _validate("-Role", "execute")
    assert result.returncode != 0
    assert "ValidateSet" in result.stderr
