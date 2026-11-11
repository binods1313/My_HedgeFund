import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows identity API")

from engine.worker.windows_identity import IdentityError, process_user_sid, thread_user_sid


def _current_sid():
    output = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"],
                                     text=True)
    import csv
    return next(csv.reader([output]))[1]


def test_current_process_sid_matches_windows_token():
    assert process_user_sid(os.getpid()) == _current_sid()


def test_child_process_sid_matches_windows_token():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    try:
        assert process_user_sid(child.pid) == _current_sid()
    finally:
        child.terminate()
        child.wait(timeout=10)


@pytest.mark.parametrize("pid", [0, -1, True, 2**40])
def test_invalid_process_id_fails_closed(pid):
    with pytest.raises(IdentityError):
        process_user_sid(pid)


def test_exited_process_cannot_authenticate():
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait(timeout=10)
    with pytest.raises(IdentityError):
        process_user_sid(child.pid)


def test_thread_without_impersonation_token_fails_closed():
    with pytest.raises(IdentityError, match="OpenThreadToken"):
        thread_user_sid()
