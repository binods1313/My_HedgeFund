"""Opt-in real-identity named-pipe tests; never uses a broker or providers."""

import ctypes
import json
import os
import sys
import threading
import time
from ctypes import wintypes
from datetime import datetime, timezone

import pytest

from engine.worker import pipe_native
from engine.worker.pipe_client import exchange
from engine.worker.pipe_security import (
    ENGINE_PIPE_ACCESS, ENGINE_SID, WORKER_SID, pipe_security_attributes,
)
from engine.worker.pipe_server import serve_once
from engine.worker.protocol_validation import (
    bars_digest, brain_settings_digest, decode_request,
)
from engine.worker.windows_identity import process_user_sid


def _role(role, sid):
    if os.environ.get("HF_IPC_TEST_ROLE") != role:
        pytest.skip(f"requires explicit {role} identity test")
    assert sys.platform == "win32"
    assert process_user_sid(os.getpid()) == sid


def _request():
    bars = [{"time": 900, "open": 1.0, "high": 1.2, "low": 0.9,
             "close": 1.1, "tick_volume": 10}]
    settings = {"weights": {}, "min_confidence": 0.55}
    return {
        "version": 2, "request_id": "real-peer-test", "symbol": "EURUSD",
        "bar_open_utc": 900, "input_hash": bars_digest(bars), "bars": bars,
        "mode": "shadow", "strategy_version": "1.0.0",
        "brain_settings": settings, "config_hash": brain_settings_digest(settings),
    }


def _encode(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def _trace(message):
    print(f"{datetime.now(timezone.utc).isoformat()} {message}", flush=True)


def _process_context(role):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    session_id = wintypes.DWORD()
    kernel.ProcessIdToSessionId.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    kernel.ProcessIdToSessionId.restype = wintypes.BOOL
    if not kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(session_id)):
        raise ctypes.WinError(ctypes.get_last_error())
    _trace(f"{role}: pid={os.getpid()} session={session_id.value} "
           f"sid={process_user_sid(os.getpid())} pipe={pipe_native.PIPE_NAME}")


def _response(data):
    request = decode_request(data)
    result = {key: request[key] for key in (
        "version", "request_id", "symbol", "bar_open_utc", "input_hash",
        "strategy_version", "config_hash")}
    result.update(direction="HOLD", confidence=0.5, reasons=[], agents=[])
    return _encode(result)


def _retry_missing_server(action, timeout=20):
    deadline = time.monotonic() + timeout
    next_report = 0.0
    count = 0
    while True:
        try:
            result = action()
            _trace(f"CreateFile connected after {count} retryable failure(s)")
            return result
        except pipe_native.PipeError as exc:
            count += 1
            now = time.monotonic()
            if now >= next_report or exc.operation != "CreateFile" or exc.winerror not in (2, 231):
                _trace(f"attempt={count} operation={exc.operation} winerror={exc.winerror} error={exc}")
                next_report = now + 1
            if (exc.operation != "CreateFile" or exc.winerror not in (2, 231)
                    or now >= deadline):
                raise
            time.sleep(0.05)


def test_worker_rejects_worker_identity_as_client():
    _role("worker-negative", WORKER_SID)
    errors = []

    def server():
        try:
            serve_once(lambda _: pytest.fail("unauthorized peer was evaluated"))
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=server)
    thread.start()

    def connect():
        handle = pipe_native._create_file(
            pipe_native.PIPE_NAME, ENGINE_PIPE_ACCESS, 0, None, 3,
            0x40000000 | 0x00110000, None,
        )
        if handle == pipe_native.INVALID_HANDLE:
            raise pipe_native._failure("CreateFile")
        return handle

    handle = _retry_missing_server(connect)
    try:
        pipe_native._Pipe(handle, False)._write_all(b"H")
        thread.join(6)
        assert not thread.is_alive()
        assert len(errors) == 1
        assert isinstance(errors[0], pipe_native.PipeError)
        assert str(errors[0]) == "unauthorized pipe peer"
    finally:
        pipe_native._close(handle)


def test_engine_rejects_engine_identity_as_server():
    _role("engine-negative", ENGINE_SID)
    ready = threading.Event()
    errors = []

    def wrong_server():
        try:
            with pipe_security_attributes() as attributes:
                handle = pipe_native._create_pipe(
                    pipe_native.PIPE_NAME, 3 | 0x40000000 | 0x00080000,
                    0x00000008, 1, 65536, 65536, 0, ctypes.byref(attributes),
                )
            if handle == pipe_native.INVALID_HANDLE:
                raise pipe_native._failure("CreateNamedPipe")
            try:
                peer = pipe_native._Pipe(handle, True)
                ready.set()
                peer.accept()
                with pytest.raises(pipe_native.PipeError):
                    peer._read_exactly(1)
            finally:
                pipe_native._close(handle)
        except Exception as exc:
            errors.append(exc)
            ready.set()

    thread = threading.Thread(target=wrong_server)
    thread.start()
    assert ready.wait(5)
    try:
        with pytest.raises(pipe_native.PipeError, match="unauthorized pipe peer"):
            exchange(_encode(_request()))
    finally:
        thread.join(6)
    assert not thread.is_alive()
    assert not errors


def test_worker_accepts_real_engine_peer(monkeypatch):
    _role("worker-positive", WORKER_SID)
    _process_context("worker")
    original_connect = pipe_native._connect

    def trace_connect(*args):
        _trace("worker: pipe created; starting ConnectNamedPipe (5 second deadline)")
        return original_connect(*args)

    monkeypatch.setattr(pipe_native, "_connect", trace_connect)
    try:
        serve_once(_response)
    except (pipe_native.PipeError, TimeoutError) as exc:
        _trace(f"worker: failed operation={getattr(exc, 'operation', None)} "
               f"winerror={getattr(exc, 'winerror', None)} error={exc}")
        raise
    _trace("worker: authenticated engine and returned validated response")


def test_engine_authenticates_real_worker_peer():
    _role("engine-positive", ENGINE_SID)
    _process_context("engine")
    response = _retry_missing_server(lambda: exchange(_encode(_request())), timeout=90)
    assert response["request_id"] == "real-peer-test"
    assert response["direction"] == "HOLD"
    _trace("engine: authenticated worker and validated response")


def test_retry_reports_raw_error_and_rejects_access_denied(capsys):
    attempts = []

    def denied():
        attempts.append(1)
        raise pipe_native.PipeError("CreateFile failed: Windows error 5",
                                    operation="CreateFile", winerror=5)

    with pytest.raises(pipe_native.PipeError) as caught:
        _retry_missing_server(denied)
    assert caught.value.winerror == 5
    assert len(attempts) == 1
    assert "winerror=5" in capsys.readouterr().out


def test_retry_reports_missing_before_success(monkeypatch, capsys):
    attempts = []
    monkeypatch.setattr(time, "sleep", lambda _: None)

    def connect():
        attempts.append(1)
        if len(attempts) == 1:
            raise pipe_native.PipeError("missing", operation="CreateFile", winerror=2)
        return "connected"

    assert _retry_missing_server(connect) == "connected"
    output = capsys.readouterr().out
    assert "winerror=2" in output
    assert "1 retryable failure" in output
