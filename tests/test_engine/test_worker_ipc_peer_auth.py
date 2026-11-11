"""Opt-in real-identity named-pipe tests; never uses a broker or providers."""

import ctypes
import json
import os
import sys
import threading
import time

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


def _response(data):
    request = decode_request(data)
    result = {key: request[key] for key in (
        "version", "request_id", "symbol", "bar_open_utc", "input_hash",
        "strategy_version", "config_hash")}
    result.update(direction="HOLD", confidence=0.5, reasons=[], agents=[])
    return _encode(result)


def _retry_missing_server(action):
    deadline = time.monotonic() + 20
    while True:
        try:
            return action()
        except pipe_native.PipeError as exc:
            if (str(exc) not in ("CreateFile failed: Windows error 2",
                                 "CreateFile failed: Windows error 231")
                    or time.monotonic() >= deadline):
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


def test_worker_accepts_real_engine_peer():
    _role("worker-positive", WORKER_SID)
    serve_once(_response)


def test_engine_authenticates_real_worker_peer():
    _role("engine-positive", ENGINE_SID)
    response = _retry_missing_server(lambda: exchange(_encode(_request())))
    assert response["request_id"] == "real-peer-test"
    assert response["direction"] == "HOLD"
