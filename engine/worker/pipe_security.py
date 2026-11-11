"""Security attributes for the local research pipe.

The descriptor is only one part of authentication: both peers must also check
the identity of their connected peer before exchanging advisory data.
"""

from __future__ import annotations

import ctypes
import sys
from contextlib import contextmanager
from ctypes import wintypes
from typing import Iterator

ENGINE_SID = "S-1-5-21-3271772529-2386803782-413032149-1001"
WORKER_SID = "S-1-5-21-3271772529-2386803782-413032149-1006"

ENGINE_PIPE_ACCESS = 0x00100003
WORKER_PIPE_ACCESS = 0x001F01FF


class PipeSecurityError(RuntimeError):
    """The operating system could not create the required descriptor."""


class SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


@contextmanager
def pipe_security_attributes() -> Iterator[SecurityAttributes]:
    """Hold a protected, non-inheritable two-user pipe descriptor."""
    if sys.platform != "win32":
        raise PipeSecurityError("named-pipe security requires Windows")
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD),
    )
    convert.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p
    descriptor = ctypes.c_void_p()
    sddl = (
        f"D:P(A;;0x{ENGINE_PIPE_ACCESS:08x};;;{ENGINE_SID})"
        f"(A;;0x{WORKER_PIPE_ACCESS:08x};;;{WORKER_SID})"
    )
    if not convert(sddl, 1, ctypes.byref(descriptor), None):
        raise PipeSecurityError(
            f"security descriptor creation failed: {ctypes.get_last_error()}"
        )
    try:
        yield SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
    finally:
        kernel.LocalFree(descriptor)
