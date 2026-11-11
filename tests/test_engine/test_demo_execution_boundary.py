from types import SimpleNamespace

import pytest

from engine.account_guard import Fingerprint
from engine.executor import DemoExecutionBoundary, ExecutionRejected


EXPECTED = Fingerprint(login=123, server="Demo-Server", currency="USD")


@pytest.mark.parametrize("account", [
    None,
    SimpleNamespace(login=123, server="Demo-Server", currency="USD", trade_mode=1),
    SimpleNamespace(login=123, server="Demo-Server", currency="USD", trade_mode=2),
    SimpleNamespace(login=123, server="Demo-Server", currency="USD", trade_mode=None),
    SimpleNamespace(login=123, server="Demo-Server", currency="USD", trade_mode=-1),
    SimpleNamespace(login=124, server="Demo-Server", currency="USD", trade_mode=0),
    SimpleNamespace(login=123, server="Other", currency="USD", trade_mode=0),
    SimpleNamespace(login=123, server=None, currency="USD", trade_mode=0),
    SimpleNamespace(login=123, server=" ", currency="USD", trade_mode=0),
    SimpleNamespace(login=123.1, server="Demo-Server", currency="USD", trade_mode=0),
    SimpleNamespace(login=123, server="Demo-Server", currency="EUR", trade_mode=0),
])
def test_boundary_rejects_unverified_accounts(account):
    boundary = DemoExecutionBoundary(
        EXPECTED, SimpleNamespace(account_info=lambda: account))
    with pytest.raises(ExecutionRejected):
        boundary.verify()


def test_boundary_accepts_matching_demo():
    account = SimpleNamespace(
        login=123, server="Demo-Server", currency="USD", trade_mode=0)
    DemoExecutionBoundary(EXPECTED, SimpleNamespace(account_info=lambda: account)).verify()


def test_submit_requires_boundary_and_never_sends_without_it(tmp_path):
    from engine.executor import LiveExecutor
    from engine.journal import Journal
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "demo.db")
    calls = []
    gateway = SimpleNamespace(
        symbol_info_tick=lambda _: SimpleNamespace(bid=1.1, ask=1.1001),
        send_order=lambda payload: calls.append(payload))
    executor = LiveExecutor(journal=journal, gateway=gateway, live_confirmed=True)
    request = executor.prepare_order("EURUSD", "BUY", 0.01, 1.09)
    with pytest.raises(ExecutionRejected, match="DEMO boundary"):
        executor.submit(request, bound_approval(journal, request))
    assert calls == []


@pytest.mark.parametrize("mode,state,expected_calls", [
    (0, "IDLE", 1), (1, "IDLE", 0), (2, "IDLE", 0),
    (0, "EMERGENCY_STOP", 0), (0, "PAUSED", 0),
])
def test_submit_checks_fresh_account_and_stop_before_sending(
        tmp_path, mode, state, expected_calls):
    from engine.executor import LiveExecutor
    from engine.gateway import OrderOutcome, OrderResult, Resolution
    from engine.journal import Journal
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "demo-submit.db")
    calls = []
    account = SimpleNamespace(
        login=123, server="Demo-Server", currency="USD", trade_mode=mode)
    gateway = SimpleNamespace(
        account_info=lambda: account,
        symbol_info_tick=lambda _: SimpleNamespace(bid=1.1, ask=1.1001),
        send_order=lambda payload: (
            calls.append(payload) or OrderResult(
                OrderOutcome.NOT_EXECUTED, Resolution.RETRY_SAFE, comment="rejected")))
    executor = LiveExecutor(
        journal=journal, gateway=gateway, live_confirmed=True, state=state,
        demo_boundary=DemoExecutionBoundary(EXPECTED, gateway))
    request = executor.prepare_order("EURUSD", "BUY", 0.01, 1.09)
    if expected_calls:
        assert not executor.submit(request, bound_approval(journal, request)).ok
    else:
        with pytest.raises(ExecutionRejected):
            executor.submit(request, bound_approval(journal, request))
    assert len(calls) == expected_calls


def test_close_refuses_non_demo_even_when_paused():
    from engine.executor import LiveExecutor

    calls = []
    gateway = SimpleNamespace(
        account_info=lambda: SimpleNamespace(
            login=123, server="Demo-Server", currency="USD", trade_mode=2),
        close_position=lambda ticket: calls.append(ticket))
    executor = LiveExecutor(
        gateway=gateway, live_confirmed=True, state="PAUSED",
        demo_boundary=DemoExecutionBoundary(EXPECTED, gateway))
    with pytest.raises(ExecutionRejected, match="DEMO boundary"):
        executor.close(123)
    assert calls == []


def test_account_is_resampled_at_each_submit(tmp_path):
    from engine.executor import LiveExecutor
    from engine.gateway import OrderOutcome, OrderResult, Resolution
    from engine.journal import Journal
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "changing-account.db")
    current = SimpleNamespace(
        login=123, server="Demo-Server", currency="USD", trade_mode=0)
    calls = []
    gateway = SimpleNamespace(
        account_info=lambda: current,
        symbol_info_tick=lambda _: SimpleNamespace(bid=1.1, ask=1.1001),
        send_order=lambda payload: (
            calls.append(payload) or OrderResult(
                OrderOutcome.NOT_EXECUTED, Resolution.RETRY_SAFE, comment="rejected")))
    executor = LiveExecutor(
        journal=journal, gateway=gateway, live_confirmed=True,
        demo_boundary=DemoExecutionBoundary(EXPECTED, gateway))
    request = executor.prepare_order("EURUSD", "BUY", 0.01, 1.09)
    assert not executor.submit(request, bound_approval(journal, request)).ok
    current.trade_mode = 2
    with pytest.raises(ExecutionRejected, match="DEMO boundary"):
        executor.submit(request, bound_approval(journal, request))
    assert len(calls) == 1


def test_direct_gateway_order_requires_boundary(tmp_path):
    from engine.gateway import Gateway
    from tests.test_engine.fake_mt5 import FakeMT5

    mt5 = FakeMT5()
    gateway = Gateway(mt5_module=mt5, call_timeout=1)
    gateway.start()
    try:
        assert gateway.ensure_connected()
        result = gateway.send_order({"symbol": "EURUSD", "volume": 0.01, "type": 0})
        assert not result.ok
        assert "order_send" not in mt5.call_names()
    finally:
        gateway.stop()


@pytest.mark.parametrize("operation", ["direct", "disguised", "forged_equality"])
def test_gateway_call_cannot_send_orders(operation):
    from engine.gateway import Gateway, GatewayError
    from tests.test_engine.fake_mt5 import FakeMT5

    mt5 = FakeMT5()
    gateway = Gateway(mt5_module=mt5, call_timeout=1)
    gateway.start()
    try:
        assert gateway.ensure_connected()
        request = {"symbol": "EURUSD", "volume": 0.01, "type": 0}
        class ForgedCallable:
            def __eq__(self, other):
                return True

            def __call__(self):
                return mt5.order_send(request)

        fn = {
            "direct": mt5.order_send,
            "disguised": lambda: mt5.order_send(request),
            "forged_equality": ForgedCallable(),
        }[operation]
        args = (request,) if operation == "direct" else ()
        with pytest.raises(GatewayError):
            gateway.call("symbol_info", fn, *args)
        assert "order_send" not in mt5.call_names()
        assert gateway.account_info() is not None
    finally:
        gateway.stop()


@pytest.mark.parametrize("change", ["real", "fingerprint", "paused"])
def test_direct_gateway_rechecks_account_and_state_before_send(change):
    from engine.gateway import Gateway
    from tests.test_engine.fake_mt5 import FakeMT5

    mt5 = FakeMT5()
    gateway = Gateway(mt5_module=mt5, call_timeout=1)
    state = ["IDLE"]
    expected = Fingerprint(login=999999999, server="MetaQuotes-Demo", currency="EUR")
    gateway.bind_demo_boundary(DemoExecutionBoundary(expected, gateway), lambda: state[0])
    gateway.start()
    try:
        assert gateway.ensure_connected()
        if change == "real":
            mt5.account.trade_mode = 2
        elif change == "fingerprint":
            mt5.account.login += 1
        else:
            state[0] = "PAUSED"
        result = gateway.send_order({"symbol": "EURUSD", "volume": 0.01, "type": 0})
        assert not result.ok
        assert result.must_halt
        assert "order_send" not in mt5.call_names()
    finally:
        gateway.stop()


@pytest.mark.parametrize("mode,state", [(2, "IDLE"), (1, "IDLE"), (0, "PAUSED"), (0, None)])
def test_legacy_dispatch_requires_demo_and_running_state(mode, state):
    from engine.gateway import guarded_demo_send

    calls = []
    account = SimpleNamespace(
        login=123, server="Demo-Server", currency="USD", trade_mode=mode)
    mt5 = SimpleNamespace(
        account_info=lambda: account,
        order_send=lambda request: calls.append(request))
    journal = SimpleNamespace(
        get_account_fingerprint=lambda: {
            "login": 123, "server": "Demo-Server", "currency": "USD"},
        get_state=lambda: {"state": state})
    with pytest.raises(ExecutionRejected):
        guarded_demo_send(mt5, {}, journal)
    assert calls == []


def test_legacy_dispatch_uses_persisted_fingerprint_and_state(tmp_path):
    from engine.gateway import guarded_demo_send_from_path
    from engine.journal import Journal

    path = tmp_path / "legacy.db"
    journal = Journal(path)
    journal.set_account_fingerprint(login=123, server="Demo-Server", currency="USD")
    journal.set_state("IDLE")
    account = SimpleNamespace(
        login=123, server="Demo-Server", currency="USD", trade_mode=0)
    calls = []
    mt5 = SimpleNamespace(
        account_info=lambda: account,
        order_send=lambda request: calls.append(request) or "sent")
    try:
        assert guarded_demo_send_from_path(mt5, {"action": 1}, path) == "sent"
        account.login = 124
        with pytest.raises(ExecutionRejected, match="fingerprint mismatch"):
            guarded_demo_send_from_path(mt5, {"action": 1}, path)
        journal.set_state("EMERGENCY_STOP")
        account.login = 123
        with pytest.raises(ExecutionRejected, match="state blocks"):
            guarded_demo_send_from_path(mt5, {"action": 1}, path)
        assert len(calls) == 1
    finally:
        journal.close()


@pytest.mark.parametrize("account_mode,login,state,allowed", [
    (0, 123, "IDLE", True),
    (0, 124, "IDLE", False),
    (1, 123, "IDLE", False),
    (2, 123, "IDLE", False),
    (0, 123, "EMERGENCY_STOP", False),
    (0, 123, "PAUSED", False),
])
def test_legacy_close_checks_demo_boundary_before_order(
        tmp_path, monkeypatch, account_mode, login, state, allowed):
    import execution
    from engine.journal import Journal

    path = tmp_path / "close.db"
    journal = Journal(path)
    journal.set_account_fingerprint(login=123, server="Demo-Server", currency="USD")
    journal.set_state(state)
    journal.close()
    calls = []
    account = SimpleNamespace(
        login=login, server="Demo-Server", currency="USD", trade_mode=account_mode)
    mt5 = SimpleNamespace(
        account_info=lambda: account,
        positions_get=lambda **kwargs: [SimpleNamespace(
            symbol="EURUSD", volume=0.01, type=0)],
        symbol_info_tick=lambda symbol: SimpleNamespace(bid=1.1, ask=1.1001),
        symbol_info=lambda symbol: SimpleNamespace(filling_mode=0),
        order_send=lambda request: calls.append(request) or SimpleNamespace(
            retcode=10009, comment="done"),
        ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1, ORDER_FILLING_IOC=1,
        ORDER_FILLING_FOK=2, TRADE_ACTION_DEAL=1, ORDER_TIME_GTC=0,
        TRADE_RETCODE_DONE=10009,
    )
    monkeypatch.setattr(execution, "mt5", mt5)
    result = execution.close_position(777, journal_path=path)
    assert result["success"] is allowed
    assert len(calls) == int(allowed)
