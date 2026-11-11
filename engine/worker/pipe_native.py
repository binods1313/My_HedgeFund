"""Windows named-pipe transport. Not available on non-Windows platforms."""

from __future__ import annotations

import ctypes
import os
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes

from engine.worker.frames import HEADER_BYTES, payload_size
from engine.worker.pipe_security import (
    ENGINE_PIPE_ACCESS, ENGINE_SID, WORKER_SID, pipe_security_attributes,
)
from engine.worker.windows_identity import IdentityError, process_user_sid, thread_user_sid

PIPE_NAME = r"\\.\pipe\HedgeFundResearchV2"
TIMEOUT_SECONDS = 5.0
INVALID_HANDLE = ctypes.c_void_p(-1).value
_AUTH_HELLO = b"H"


class PipeError(RuntimeError):
    """Pipe or peer authentication failure."""

    def __init__(self, message: str, *, operation: str | None = None,
                 winerror: int | None = None):
        super().__init__(message)
        self.operation = operation
        self.winerror = winerror


class _Overlapped(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


if sys.platform == "win32":
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi = ctypes.WinDLL("advapi32", use_last_error=True)

    def _api(name, restype, *args):
        function = getattr(_kernel, name)
        function.restype = restype
        function.argtypes = args
        return function

    _create_pipe = _api(
        "CreateNamedPipeW", wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, ctypes.c_void_p,
    )
    _create_file = _api(
        "CreateFileW", wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD,
        wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
        wintypes.HANDLE,
    )
    _connect = _api("ConnectNamedPipe", wintypes.BOOL, wintypes.HANDLE,
                    ctypes.POINTER(_Overlapped))
    _read = _api("ReadFile", wintypes.BOOL, wintypes.HANDLE, ctypes.c_void_p,
                 wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                 ctypes.POINTER(_Overlapped))
    _write = _api("WriteFile", wintypes.BOOL, wintypes.HANDLE, ctypes.c_void_p,
                  wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                  ctypes.POINTER(_Overlapped))
    _event = _api("CreateEventW", wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL,
                  wintypes.BOOL, wintypes.LPCWSTR)
    _wait = _api("WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
    _result = _api("GetOverlappedResult", wintypes.BOOL, wintypes.HANDLE,
                   ctypes.POINTER(_Overlapped), ctypes.POINTER(wintypes.DWORD),
                   wintypes.BOOL)
    _cancel = _api("CancelIoEx", wintypes.BOOL, wintypes.HANDLE,
                   ctypes.POINTER(_Overlapped))
    _close = _api("CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    _server_pid = _api("GetNamedPipeServerProcessId", wintypes.BOOL,
                       wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG))
    _impersonate = _advapi.ImpersonateNamedPipeClient
    _impersonate.argtypes = (wintypes.HANDLE,)
    _impersonate.restype = wintypes.BOOL
    _revert = _advapi.RevertToSelf
    _revert.argtypes = ()
    _revert.restype = wintypes.BOOL


def _failure(operation: str) -> PipeError:
    error = ctypes.get_last_error()
    return PipeError(f"{operation} failed: Windows error {error}",
                     operation=operation, winerror=error)


def _local_identity(expected: str) -> None:
    if sys.platform != "win32":
        raise PipeError("research pipe requires Windows")
    try:
        identity = process_user_sid(os.getpid())
    except IdentityError as exc:
        raise PipeError("cannot identify local process") from exc
    if identity != expected:
        raise PipeError("unauthorized local identity")


class _Pipe:
    def __init__(self, handle, server: bool):
        self._handle = handle
        self._server = server
        self._deadline = time.monotonic() + TIMEOUT_SECONDS
        self._authenticated = False

    def _operation(self, operation, *, pipe_connected=False):
        event = _event(None, True, False, None)
        if not event:
            raise _failure("CreateEvent")
        overlapped = _Overlapped()
        overlapped.hEvent = event
        count = wintypes.DWORD()
        try:
            ok = operation(ctypes.byref(overlapped), ctypes.byref(count))
            if not ok:
                error = ctypes.get_last_error()
                if pipe_connected and error == 535:
                    return 0
                if error != 997:
                    raise _failure("pipe operation")
                remaining = max(0, int((self._deadline - time.monotonic()) * 1000))
                result = _wait(event, remaining)
                if result != 0:
                    _cancel(self._handle, ctypes.byref(overlapped))
                    _result(self._handle, ctypes.byref(overlapped), ctypes.byref(count), True)
                    if result == 258:
                        raise TimeoutError("research pipe deadline exceeded")
                    raise _failure("WaitForSingleObject")
                if not _result(self._handle, ctypes.byref(overlapped), ctypes.byref(count), False):
                    raise _failure("GetOverlappedResult")
            if time.monotonic() > self._deadline:
                raise TimeoutError("research pipe deadline exceeded")
            return count.value
        finally:
            _close(event)

    def accept(self):
        self._operation(lambda overlap, _: _connect(self._handle, overlap),
                        pipe_connected=True)

    def authenticate(self, expected_sid: str):
        if self._server:
            if self._read_exactly(1) != _AUTH_HELLO:
                raise PipeError("invalid authentication handshake")
            if not _impersonate(self._handle):
                raise _failure("ImpersonateNamedPipeClient")
            try:
                try:
                    identity = thread_user_sid()
                except IdentityError as exc:
                    raise PipeError("cannot identify pipe peer") from exc
            finally:
                if not _revert():
                    raise _failure("RevertToSelf")
        else:
            pid = wintypes.ULONG()
            if not _server_pid(self._handle, ctypes.byref(pid)):
                raise _failure("GetNamedPipe peer process id")
            try:
                identity = process_user_sid(pid.value)
            except IdentityError as exc:
                raise PipeError("cannot identify pipe peer") from exc
        if identity != expected_sid:
            raise PipeError("unauthorized pipe peer")
        if not self._server:
            self._write_all(_AUTH_HELLO)
        self._authenticated = True

    def _require_authenticated(self):
        if not self._authenticated:
            raise PipeError("pipe peer has not been authenticated")

    def _read_exactly(self, size: int) -> bytes:
        parts = []
        while size:
            buffer = ctypes.create_string_buffer(size)
            received = self._operation(
                lambda overlap, count: _read(
                    self._handle, buffer, size, count, overlap
                )
            )
            if not received:
                raise PipeError("pipe closed during read")
            parts.append(buffer.raw[:received])
            size -= received
        return b"".join(parts)

    def read_frame(self) -> bytes:
        self._require_authenticated()
        header = self._read_exactly(HEADER_BYTES)
        return header + self._read_exactly(payload_size(header))

    def write_frame(self, data: bytes):
        self._require_authenticated()
        self._write_all(data)

    def _write_all(self, data: bytes):
        view = memoryview(data)
        while view:
            buf = ctypes.create_string_buffer(view.tobytes())
            sent = self._operation(
                lambda overlap, count: _write(
                    self._handle, buf, len(view), count, overlap
                )
            )
            if not sent:
                raise PipeError("pipe closed during write")
            view = view[sent:]


@contextmanager
def open_server():
    _local_identity(WORKER_SID)
    with pipe_security_attributes() as attributes:
        handle = _create_pipe(
            PIPE_NAME, 3 | 0x40000000 | 0x00080000, 0x00000008,
            1, 65536, 65536, 0, ctypes.byref(attributes)
        )
    if handle == INVALID_HANDLE:
        raise _failure("CreateNamedPipe")
    try:
        pipe = _Pipe(handle, True)
        pipe.accept()
        yield pipe
    finally:
        _close(handle)


@contextmanager
def open_client():
    _local_identity(ENGINE_SID)
    handle = _create_file(
        PIPE_NAME, ENGINE_PIPE_ACCESS, 0, None, 3,
        0x40000000 | 0x00110000, None,
    )
    if handle == INVALID_HANDLE:
        raise _failure("CreateFile")
    try:
        yield _Pipe(handle, False)
    finally:
        _close(handle)
