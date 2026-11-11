import ctypes
import sys
from ctypes import wintypes

import pytest

from engine.worker.pipe_security import (
    ENGINE_SID,
    WORKER_SID,
    pipe_security_attributes,
)

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows security API")


def test_pipe_descriptor_has_only_two_protected_aces():
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW
    convert.argtypes = (
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(wintypes.DWORD),
    )
    convert.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p

    with pipe_security_attributes() as attributes:
        assert attributes.nLength == ctypes.sizeof(attributes)
        assert attributes.bInheritHandle is False or attributes.bInheritHandle == 0
        out = wintypes.LPWSTR()
        assert convert(attributes.lpSecurityDescriptor, 1, 4,
                       ctypes.byref(out), None), ctypes.get_last_error()
        try:
            sddl = out.value
        finally:
            kernel.LocalFree(ctypes.cast(out, ctypes.c_void_p))
    assert sddl == (
        f"D:P(A;;0x100083;;;{ENGINE_SID})"
        f"(A;;FA;;;{WORKER_SID})"
    )


def test_client_cannot_create_pipe_instances():
    from engine.worker.pipe_security import ENGINE_PIPE_ACCESS, WORKER_PIPE_ACCESS

    assert ENGINE_PIPE_ACCESS & 0x0004 == 0
    assert ENGINE_PIPE_ACCESS & 0x0003 == 0x0003
    assert ENGINE_PIPE_ACCESS & 0x0080 == 0x0080
    assert WORKER_PIPE_ACCESS & 0x0004 == 0x0004
