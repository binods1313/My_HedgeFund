from types import SimpleNamespace
from pathlib import Path

import pytest
import yaml

from config_loader import load_config
from engine.config import load_engine_config
from engine.research.brain import build_brain_strategy, build_shadow_hook


@pytest.mark.parametrize("mode", ["none", "shadow", "primary"])
def test_engine_config_parses_brain_mode(tmp_path, mode):
    path = tmp_path / "config.yaml"
    path.write_text(f"mode: PAPER\nbrain:\n  mode: {mode}\n", encoding="utf-8")
    assert load_engine_config(root=tmp_path, config_path=path).brain.mode == mode


@pytest.mark.parametrize("brain", [
    "mode: invalid", "enabled: true", "shadow_enabled: true", "mode: primary\n  enabled: true"
])
def test_engine_config_rejects_invalid_or_legacy_modes(tmp_path, brain):
    path = tmp_path / "config.yaml"
    path.write_text(f"mode: PAPER\nbrain:\n  {brain}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_engine_config(root=tmp_path, config_path=path)


def test_absent_brain_defaults_to_none(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("mode: PAPER\n", encoding="utf-8")
    assert load_engine_config(root=tmp_path, config_path=path).brain.mode == "none"


@pytest.mark.parametrize("mode,primary,shadow", [
    ("none", False, False), ("shadow", False, True), ("primary", True, False)
])
def test_mode_selects_correct_brain_hooks(mode, primary, shadow):
    config = SimpleNamespace(brain=SimpleNamespace(mode=mode))
    fake_brain = SimpleNamespace()
    assert (build_brain_strategy(config, brain=fake_brain) is not None) is primary
    assert (build_shadow_hook(config, brain=fake_brain) is not None) is shadow


@pytest.mark.parametrize("mode", ["none", "shadow", "primary"])
def test_app_config_parses_same_mode(tmp_path, mode):
    source = Path(__file__).resolve().parents[2] / "config.yaml"
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    raw["brain"] = {"mode": mode}
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    assert load_config(path).brain.mode == mode


def test_shadow_returns_original_signal_and_journals_verdict():
    events = []
    baseline = object()
    brain = SimpleNamespace(evaluate=lambda symbol, frame: SimpleNamespace(
        direction="BUY", confidence=0.8, score=0.6, regime=None,
        reasons=[], agents=[]))
    journal = SimpleNamespace(log_event=lambda *a, **k: events.append((a, k)))
    hook = build_shadow_hook(SimpleNamespace(brain=SimpleNamespace(mode="shadow")),
                             journal=journal, brain=brain)
    assert hook(lambda symbol, frame: baseline)("EURUSD", None) is baseline
    assert events[0][0][0] == "brain_shadow"


@pytest.mark.parametrize("mode", ["shadow", "primary"])
def test_unavailable_modes_fail_before_terminal_access(tmp_path, monkeypatch, mode):
    import engine.__main__ as main

    def forbidden(*args, **kwargs):
        raise AssertionError("startup accessed credentials or terminal")

    monkeypatch.setattr(main, "read_mt5_credentials", forbidden)
    monkeypatch.setattr(main, "Gateway", forbidden)
    path = tmp_path / "config.yaml"
    path.write_text(f"mode: PAPER\nbrain:\n  mode: {mode}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="isolation"):
        main.build_engine(root=tmp_path, config_path=path,
                          journal_path=tmp_path / "journal.db")
    assert not (tmp_path / "journal.db").exists()
