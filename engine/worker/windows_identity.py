"""Read Windows process and impersonated-thread user SIDs.

This helper alone does not authenticate a named-pipe peer. Callers must also
establish that a live pipe belongs to the process whose token was inspected.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes


class IdentityError(RuntimeError):
    """A process identity could not be established."""


if sys.platform == "win32":
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi = ctypes.WinDLL("advapi32", use_last_error=True)

    _kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.GetCurrentThread.argtypes = ()
    _kernel.GetCurrentThread.restype = wintypes.HANDLE
    _kernel.GetExitCodeProcess.argtypes = (
        wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
    )
    _kernel.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel.CloseHandle.restype = wintypes.BOOL
    _kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    _kernel.LocalFree.restype = ctypes.c_void_p
    _advapi.OpenProcessToken.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
    )
    _advapi.OpenProcessToken.restype = wintypes.BOOL
    _advapi.OpenThreadToken.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL,
        ctypes.POINTER(wintypes.HANDLE),
    )
    _advapi.OpenThreadToken.restype = wintypes.BOOL
    _advapi.GetTokenInformation.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    _advapi.GetTokenInformation.restype = wintypes.BOOL
    _advapi.ConvertSidToStringSidW.argtypes = (
        ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR),
    )
    _advapi.ConvertSidToStringSidW.restype = wintypes.BOOL


def _failure(operation: str) -> IdentityError:
    return IdentityError(f"{operation} failed with Windows error {ctypes.get_last_error()}")


def _require_running(process):
    exit_code = wintypes.DWORD()
    if not _kernel.GetExitCodeProcess(process, ctypes.byref(exit_code)):
        raise _failure("GetExitCodeProcess")
    if exit_code.value != 259:
        raise IdentityError("process has exited")


def _token_user_sid(handle):
    size = wintypes.DWORD()
    if _advapi.GetTokenInformation(handle, 1, None, 0, ctypes.byref(size)):
        raise IdentityError("unexpected token information result")
    if ctypes.get_last_error() != 122 or not size.value:
        raise _failure("GetTokenInformation size")
    buffer = ctypes.create_string_buffer(size.value)
    if not _advapi.GetTokenInformation(handle, 1, buffer, size.value, ctypes.byref(size)):
        raise _failure("GetTokenInformation")
    sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
    text = wintypes.LPWSTR()
    if not _advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise _failure("ConvertSidToStringSidW")
    try:
        return text.value
    finally:
        _kernel.LocalFree(ctypes.cast(text, ctypes.c_void_p))


def thread_user_sid() -> str:
    """Return the current thread's impersonation-token SID, never the process SID."""
    if sys.platform != "win32":
        raise IdentityError("thread identity requires Windows")
    handle = wintypes.HANDLE()
    if not _advapi.OpenThreadToken(_kernel.GetCurrentThread(), 0x0008, True,
                                   ctypes.byref(handle)):
        raise _failure("OpenThreadToken")
    try:
        return _token_user_sid(handle)
    finally:
        _kernel.CloseHandle(handle)


def process_user_sid(pid: int) -> str:
    """Return the user SID of a live process, or fail closed."""
    if sys.platform != "win32":
        raise IdentityError("process identity requires Windows")
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        raise IdentityError("invalid process id")
    process = _kernel.OpenProcess(0x1000, False, pid)
    if not process:
        raise _failure("OpenProcess")
    try:
        _require_running(process)
        handle = wintypes.HANDLE()
        if not _advapi.OpenProcessToken(process, 0x0008, ctypes.byref(handle)):
            raise _failure("OpenProcessToken")
        try:
            identity = _token_user_sid(handle)
            _require_running(process)
            return identity
        finally:
            _kernel.CloseHandle(handle)
    finally:
        _kernel.CloseHandle(process)
