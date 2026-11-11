"""Run one isolated research request using the authenticated pipe."""

from engine.worker.evaluation import evaluate_snapshot
from engine.worker.pipe_server import serve_once


def main() -> None:
    serve_once(evaluate_snapshot)


if __name__ == "__main__":
    main()
