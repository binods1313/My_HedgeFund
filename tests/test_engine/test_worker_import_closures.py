"""Verify execution-facing and research-facing import capabilities separately."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _file(module):
    base = ROOT.joinpath(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _closure(*roots):
    seen = set()
    queue = list(roots)
    while queue:
        module = queue.pop()
        if module in seen:
            continue
        seen.add(module)
        path = _file(module)
        if path is None:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        package = module if path.name == "__init__.py" else module.rpartition(".")[0]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                queue.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    parts = package.split(".")
                    base = ".".join(parts[:len(parts) - node.level + 1])
                    module_name = ".".join(filter(None, (base, node.module)))
                else:
                    module_name = node.module or ""
                queue.append(module_name)
                queue.extend(f"{module_name}.{alias.name}" for alias in node.names
                             if alias.name != "*" and _file(f"{module_name}.{alias.name}"))
    return seen


def test_execution_facing_worker_closure_has_no_research_or_llm():
    reached = _closure(
        "engine.worker.protocol_validation", "engine.worker.pipe_client",
        "engine.worker.pipe_native", "engine.worker.frames",
        "engine.worker.scan_adapter",
    )
    assert "engine.worker.protocol_validation" in reached
    forbidden = sorted(
        module for module in reached
        if module == "engine.research" or module.startswith("engine.research.")
        or module == "engine.research_protocol"
        or "llm" in module.lower()
    )
    assert forbidden == []


def test_worker_evaluator_closure_has_no_execution_modules():
    reached = _closure("engine.worker.evaluation", "engine.worker.runner")
    assert "engine.research.brain" in reached
    forbidden = {"engine.executor", "engine.gateway", "engine.risk",
                 "engine.journal", "execution", "MetaTrader5"}
    assert not reached.intersection(forbidden)
