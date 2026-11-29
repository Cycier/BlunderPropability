"""Shared test helpers: fixture games, and fast fakes for Stockfish and the model."""
import asyncio
import socket
import threading
import time
from pathlib import Path

import chess
import chess.engine
import pytest
import uvicorn

from demo.team_code import complexity as C

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLES = Path(__file__).parent.parent / "sample_games"


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: uses the real Stockfish engine and takes several seconds")


class FakeEngine:
    """Instant 'analysis': material balance for the side to move, first legal move as best move."""

    name = "fake engine"

    def __init__(self):
        self.calls = 0

    def analyse(self, board: chess.Board, move: chess.Move | None = None):
        self.calls += 1
        player = board.turn
        if move is None:
            best = next(iter(board.legal_moves))
            return {"score": chess.engine.PovScore(chess.engine.Cp(self._material(board, player)), player),
                    "pv": [best], "depth": 1, "nodes": 1}
        after = board.copy(stack=False)
        after.push(move)
        return {"score": chess.engine.PovScore(chess.engine.Cp(self._material(after, player)), player),
                "pv": [move], "depth": 1, "nodes": 1}

    @staticmethod
    def _material(board: chess.Board, player: chess.Color) -> int:
        return C.material(board, player) - C.material(board, not player)

    def close(self):
        pass


class FakeModel:
    """A fixed, readable rule: risk grows as the mover's clock runs down."""

    info = {"label": "Fake model", "stand_in": True}
    base_rate = 0.115

    def __init__(self):
        self.rows = []

    def predict(self, row: dict) -> float:
        self.rows.append(row)
        fraction = row.get("time_left_fraction")
        if fraction is None or fraction != fraction:   # None or NaN: clock not known yet
            return 0.05
        return round(0.05 + 0.4 * (1 - min(max(fraction, 0.0), 1.0)), 4)


@pytest.fixture
def fake_engine():
    return FakeEngine()


@pytest.fixture
def fake_model():
    return FakeModel()


async def wait_until(condition, timeout: float = 10.0, interval: float = 0.02):
    """Poll until condition() is true; fail the test if it never is."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        await asyncio.sleep(interval)
    raise AssertionError("condition was not met in time")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ServerThread:
    """Runs an ASGI app on a real local port, because streaming responses need a real server."""

    def __init__(self, app):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self._server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning"))
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def __enter__(self):
        self._thread.start()
        deadline = time.monotonic() + 15
        while not self._server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("test server did not start")
            time.sleep(0.02)
        return self

    def __exit__(self, *exc):
        self._server.should_exit = True
        self._thread.join(timeout=10)
