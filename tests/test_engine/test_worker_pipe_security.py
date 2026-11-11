import ctypes
import os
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


def test_engine_token_effective_access_to_pipe_dacl():
    from engine.worker.pipe_security import ENGINE_PIPE_ACCESS
    from engine.worker.windows_identity import process_user_sid

    if process_user_sid(os.getpid()) != ENGINE_SID:
        pytest.skip("requires actual engine identity")
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p
    advapi.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    advapi.DuplicateToken.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(wintypes.HANDLE))
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = (
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(wintypes.DWORD))
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD))

    class GenericMapping(ctypes.Structure):
        _fields_ = [(name, wintypes.DWORD) for name in
                    ("read", "write", "execute", "all")]

    advapi.AccessCheck.argtypes = (
        ctypes.c_void_p, wintypes.HANDLE, wintypes.DWORD,
        ctypes.POINTER(GenericMapping), ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.BOOL))
    process_handle = wintypes.HANDLE()
    impersonation = wintypes.HANDLE()
    descriptor = ctypes.c_void_p()
    text = wintypes.LPWSTR()
    try:
        assert advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x000A, ctypes.byref(process_handle)), ctypes.get_last_error()
        assert advapi.DuplicateToken(process_handle, 2, ctypes.byref(impersonation)), ctypes.get_last_error()
        with pipe_security_attributes() as attributes:
            assert advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                attributes.lpSecurityDescriptor, 1, 4, ctypes.byref(text), None), ctypes.get_last_error()
            sddl = f"O:{ENGINE_SID}G:{ENGINE_SID}{text.value}"
        assert advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None), ctypes.get_last_error()
        mapping = GenericMapping(0x00120089, 0x00120116, 0x001200A0, 0x001F01FF)
        for desired, expected in ((ENGINE_PIPE_ACCESS, True), (0x0004, False)):
            privileges = ctypes.create_string_buffer(1024)
            size = wintypes.DWORD(len(privileges))
            granted = wintypes.DWORD()
            allowed = wintypes.BOOL()
            assert advapi.AccessCheck(
                descriptor, impersonation, desired, ctypes.byref(mapping),
                privileges, ctypes.byref(size), ctypes.byref(granted),
                ctypes.byref(allowed)), ctypes.get_last_error()
            assert bool(allowed.value) is expected, (desired, granted.value)
    finally:
        if text:
            kernel.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        if descriptor:
            kernel.LocalFree(descriptor)
        if impersonation:
            kernel.CloseHandle(impersonation)
        if process_handle:
            kernel.CloseHandle(process_handle)
