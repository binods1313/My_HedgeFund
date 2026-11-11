import json
import os
import threading

import pytest

from engine.research_protocol import bars_digest, brain_settings_digest
from engine.worker.pipe_client import exchange
from engine.worker.pipe_server import serve_once


def _request():
    bars = [{"time": 900, "open": 1.0, "high": 1.2, "low": 0.9,
             "close": 1.1, "tick_volume": 10}]
    settings = {"weights": {}, "min_confidence": 0.55}
    return {
        "version": 2, "request_id": "id-1", "symbol": "EURUSD",
        "bar_open_utc": 900, "input_hash": bars_digest(bars), "bars": bars,
        "mode": "primary", "strategy_version": "1.0.0",
        "brain_settings": settings, "config_hash": brain_settings_digest(settings),
    }


def _encode(data):
    return json.dumps(data, separators=(",", ":"), allow_nan=False).encode()


class _Connection:
    def __init__(self, inbound):
        self.inbound = inbound
        self.writes = []
        self.authenticated = False

    def authenticate(self, expected_sid):
        self.authenticated = True

    def read_frame(self):
        assert self.authenticated
        return self.inbound

    def write_frame(self, data):
        assert self.authenticated
        self.writes.append(data)


def test_client_validates_response_after_authentication(monkeypatch):
    from engine.worker import pipe_client
    from engine.worker.frames import frame

    request = _request()
    response = {key: request[key] for key in
                ("version", "request_id", "symbol", "bar_open_utc",
                 "input_hash", "strategy_version", "config_hash")}
    response.update(direction="BUY", confidence=0.5, reasons=[], agents=[])
    connection = _Connection(frame(_encode(response)))

    class Open:
        def __enter__(self):
            return connection
        def __exit__(self, *args):
            pass

    monkeypatch.setattr(pipe_client, "open_client", lambda: Open())
    assert exchange(_encode(request)) == response
    assert connection.writes == [frame(_encode(request))]


def test_server_rejects_bad_request_before_evaluation(monkeypatch):
    from engine.worker import pipe_server
    from engine.worker.frames import frame
    from engine.research_protocol import ProtocolError

    connection = _Connection(frame(b'{"unknown":true}'))

    class Open:
        def __enter__(self):
            return connection
        def __exit__(self, *args):
            pass

    monkeypatch.setattr(pipe_server, "open_server", lambda: Open())
    with pytest.raises(ProtocolError):
        serve_once(lambda _: pytest.fail("invalid request evaluated"))
    assert connection.writes == []


def test_native_pipe_roundtrip_same_identity_is_only_a_transport_probe(monkeypatch):
    from engine.worker import pipe_native
    from engine.worker.frames import frame
    from engine.worker.windows_identity import process_user_sid

    identity = process_user_sid(os.getpid())
    monkeypatch.setattr(pipe_native, "_local_identity", lambda _: None)
    ready = threading.Event()
    errors = []
    original = pipe_native._connect

    def notify(*args):
        ready.set()
        return original(*args)

    monkeypatch.setattr(pipe_native, "_connect", notify)

    def server():
        try:
            with pipe_native.open_server() as peer:
                peer.authenticate(identity)
                assert peer.read_frame() == frame(b"request")
                peer.write_frame(frame(b"response"))
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=server)
    thread.start()
    assert ready.wait(5)
    with pipe_native.open_client() as peer:
        peer.authenticate(identity)
        peer.write_frame(frame(b"request"))
        assert peer.read_frame() == frame(b"response")
    thread.join(6)
    assert not thread.is_alive()
    assert not errors


def test_native_server_connect_times_out(monkeypatch):
    from engine.worker import pipe_native

    monkeypatch.setattr(pipe_native, "_local_identity", lambda _: None)
    monkeypatch.setattr(pipe_native, "TIMEOUT_SECONDS", 0.1)
    with pytest.raises(TimeoutError):
        with pipe_native.open_server():
            pytest.fail("unexpected connection")


def test_native_client_rejects_wrong_server_identity(monkeypatch):
    from engine.worker import pipe_native
    from engine.worker.pipe_security import WORKER_SID

    monkeypatch.setattr(pipe_native, "_local_identity", lambda _: None)
    ready = threading.Event()
    errors = []
    original = pipe_native._connect

    def notify(*args):
        ready.set()
        return original(*args)

    monkeypatch.setattr(pipe_native, "_connect", notify)

    def server():
        try:
            with pipe_native.open_server():
                pass
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=server)
    thread.start()
    assert ready.wait(5)
    with pipe_native.open_client() as peer:
        with pytest.raises(pipe_native.PipeError):
            peer.authenticate(WORKER_SID)
    thread.join(6)
    assert not thread.is_alive()
    assert not errors


def test_client_does_not_send_when_peer_authentication_fails(monkeypatch):
    from engine.worker import pipe_client

    connection = _Connection(b"")

    def reject(expected_sid):
        raise PermissionError("wrong identity")

    connection.authenticate = reject

    class Open:
        def __enter__(self):
            return connection
        def __exit__(self, *args):
            pass

    monkeypatch.setattr(pipe_client, "open_client", lambda: Open())
    with pytest.raises(PermissionError):
        exchange(_encode(_request()))
    assert connection.writes == []


def test_server_rejects_mismatched_response(monkeypatch):
    from engine.worker import pipe_server
    from engine.worker.frames import frame
    from engine.research_protocol import ProtocolError

    request = _request()
    connection = _Connection(frame(_encode(request)))
    response = {key: request[key] for key in
                ("version", "request_id", "symbol", "bar_open_utc",
                 "input_hash", "strategy_version", "config_hash")}
    response.update(request_id="other", direction="BUY", confidence=0.5,
                    reasons=[], agents=[])

    class Open:
        def __enter__(self):
            return connection
        def __exit__(self, *args):
            pass

    monkeypatch.setattr(pipe_server, "open_server", lambda: Open())
    with pytest.raises(ProtocolError):
        serve_once(lambda _: _encode(response))
    assert connection.writes == []


def test_server_reverts_before_accepting_impersonated_identity(monkeypatch):
    from engine.worker import pipe_native

    actions = []
    peer = pipe_native._Pipe(123, True)
    monkeypatch.setattr(peer, "_read_exactly", lambda size: b"H")
    monkeypatch.setattr(pipe_native, "_impersonate", lambda handle: actions.append("impersonate") or 1)
    monkeypatch.setattr(pipe_native, "thread_user_sid", lambda: actions.append("sid") or "allowed")
    monkeypatch.setattr(pipe_native, "_revert", lambda: actions.append("revert") or 1)
    peer.authenticate("allowed")
    assert actions == ["impersonate", "sid", "revert"]
    assert peer._authenticated


@pytest.mark.parametrize("sid_error,revert_ok", [(True, True), (False, False)])
def test_impersonation_failures_never_authenticate(monkeypatch, sid_error, revert_ok):
    from engine.worker import pipe_native

    actions = []
    peer = pipe_native._Pipe(123, True)
    monkeypatch.setattr(peer, "_read_exactly", lambda size: b"H")
    monkeypatch.setattr(pipe_native, "_impersonate", lambda handle: 1)

    def identity():
        if sid_error:
            raise pipe_native.IdentityError("token failure")
        return "allowed"

    monkeypatch.setattr(pipe_native, "thread_user_sid", identity)
    monkeypatch.setattr(pipe_native, "_revert", lambda: actions.append("revert") or revert_ok)
    with pytest.raises(pipe_native.PipeError):
        peer.authenticate("allowed")
    assert actions == ["revert"]
    assert not peer._authenticated


def test_unauthorized_identity_is_reverted_and_cannot_read_frame(monkeypatch):
    from engine.worker import pipe_native

    actions = []
    peer = pipe_native._Pipe(123, True)
    monkeypatch.setattr(peer, "_read_exactly", lambda size: b"H")
    monkeypatch.setattr(pipe_native, "_impersonate", lambda handle: 1)
    monkeypatch.setattr(pipe_native, "thread_user_sid", lambda: "wrong")
    monkeypatch.setattr(pipe_native, "_revert", lambda: actions.append("revert") or 1)
    with pytest.raises(pipe_native.PipeError, match="unauthorized pipe peer"):
        peer.authenticate("allowed")
    assert actions == ["revert"]
    with pytest.raises(pipe_native.PipeError, match="not been authenticated"):
        peer.read_frame()


def test_bad_handshake_never_impersonates_or_authenticates(monkeypatch):
    from engine.worker import pipe_native

    peer = pipe_native._Pipe(123, True)
    monkeypatch.setattr(peer, "_read_exactly", lambda size: b"X")
    monkeypatch.setattr(pipe_native, "_impersonate", lambda handle: pytest.fail("impersonated"))
    with pytest.raises(pipe_native.PipeError, match="invalid authentication handshake"):
        peer.authenticate("allowed")
    assert not peer._authenticated


def test_impersonation_failure_never_falls_back_to_process_identity(monkeypatch):
    from engine.worker import pipe_native

    peer = pipe_native._Pipe(123, True)
    monkeypatch.setattr(peer, "_read_exactly", lambda size: b"H")
    monkeypatch.setattr(pipe_native, "_impersonate", lambda handle: 0)
    monkeypatch.setattr(pipe_native, "process_user_sid", lambda pid: pytest.fail("fallback"))
    monkeypatch.setattr(pipe_native, "_revert", lambda: pytest.fail("not impersonating"))
    with pytest.raises(pipe_native.PipeError, match="ImpersonateNamedPipeClient"):
        peer.authenticate("allowed")
    assert not peer._authenticated


def test_native_failure_preserves_raw_windows_error(monkeypatch):
    from engine.worker import pipe_native

    monkeypatch.setattr(pipe_native.ctypes, "get_last_error", lambda: 5)
    error = pipe_native._failure("CreateFile")
    assert error.operation == "CreateFile"
    assert error.winerror == 5
    assert str(error) == "CreateFile failed: Windows error 5"
