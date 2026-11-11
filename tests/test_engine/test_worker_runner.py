import subprocess
import sys

import pytest

from engine.worker import runner


def test_runner_serves_one_request_with_snapshot_evaluator(monkeypatch):
    seen = []
    monkeypatch.setattr(runner, "serve_once", lambda evaluate: seen.append(evaluate))
    runner.main()
    assert seen == [runner.evaluate_snapshot]


def test_runner_does_not_hide_server_errors(monkeypatch):
    def fail(_):
        raise RuntimeError("pipe unavailable")
    monkeypatch.setattr(runner, "serve_once", fail)
    with pytest.raises(RuntimeError, match="pipe unavailable"):
        runner.main()


def test_importing_runner_does_not_import_execution_modules():
    script = """
import sys
import engine.worker.runner
for name in ("engine.executor", "engine.gateway", "engine.risk",
             "engine.journal", "execution", "MetaTrader5"):
    assert name not in sys.modules, name
"""
    subprocess.run([sys.executable, "-c", script], check=True, timeout=30)
