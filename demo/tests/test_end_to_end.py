"""Slow tests with the real Stockfish engine.

1. The live pipeline must reproduce the team's batch pipeline (Complexity.process_pgn) exactly:
   same 60 predictor values and the same blunder label for every move of a game.
2. The dashboard server must replay a game end to end and serve the stage page.
"""
import contextlib
import csv
import json
import math
import os
import time

import chess.engine
import httpx
import pytest

from demo import config
from demo import model as model_module
from demo import recorder
from demo.engine import StockfishEngine
from demo.server import DemoApp, create_app
from demo.sources.replay import ReplaySource
from demo.stage import Stage
from demo.team_code import complexity as C

from .conftest import FIXTURES, FakeModel, ServerThread, wait_until

try:
    STOCKFISH = config.stockfish_path()
except FileNotFoundError:
    STOCKFISH = None

needs_stockfish = pytest.mark.skipif(STOCKFISH is None, reason="Stockfish is not installed")


def number(text):
    return math.nan if text == "" else float(text)


def same(a, b):
    return (math.isnan(a) and math.isnan(b)) or a == pytest.approx(b, abs=1e-9)


@pytest.mark.slow
@needs_stockfish
@pytest.mark.asyncio
@pytest.mark.parametrize("fixture", ["game_5m.pgn", "game_1m.pgn"])
async def test_live_pipeline_reproduces_the_teams_batch_pipeline(tmp_path, fixture):
    pgn_path = FIXTURES / fixture

    # The team's pipeline: one CSV row per move, with features, pre_eval_cp and the label y.
    csv_path = tmp_path / "rows.csv"
    with chess.engine.SimpleEngine.popen_uci(STOCKFISH) as engine:
        engine.configure({"Threads": C.THREADS, "Hash": C.HASH_MB, "SyzygyPath": ""})
        with open(os.devnull, "w") as devnull, contextlib.redirect_stdout(devnull):
            C.process_pgn(pgn_path, csv_path, engine)
    with open(csv_path, newline="", encoding="utf-8") as handle:
        batch_rows = list(csv.DictReader(handle))
    assert len(batch_rows) >= 20

    # The demo's pipeline on the same game, move by move.
    model = FakeModel()
    predict_engine, verdict_engine = StockfishEngine(), StockfishEngine()
    try:
        stage = Stage(model, predict_engine, verdict_engine, record_games=False)
        await ReplaySource(stage, pgn_path, speed=5000).run()
        session = stage.session
        await wait_until(lambda: len(session.verdicts) == len(batch_rows), timeout=180, interval=0.2)
        session.close()
    finally:
        predict_engine.close()
        verdict_engine.close()

    for index, batch in enumerate(batch_rows):
        ply = index + 1
        live = model.rows[index]
        for column in C.PREDICTOR_COLUMNS:     # the 59 position/clock/rating values and pre_eval_cp
            assert same(live[column], number(batch[column])), f"ply {ply}: {column}"
        verdict = session.verdicts[ply]
        expected_y = None if batch["y"] == "" else int(batch["y"])
        assert verdict["y"] == expected_y, f"ply {ply}: label"
        assert verdict["status"] == batch["label_status"], f"ply {ply}: label status"
        if batch["eval_loss_cp"] != "":
            assert verdict["lossCp"] == int(float(batch["eval_loss_cp"])), f"ply {ply}: eval loss"


@pytest.mark.slow
@needs_stockfish
def test_the_dashboard_replays_a_game_and_serves_the_stage(tmp_path, monkeypatch):
    if not (model_module.TEAM_MODEL_FILE.exists() or model_module.STANDIN_MODEL_FILE.exists()):
        pytest.skip("no model file yet (run demo.standin.train)")
    monkeypatch.setattr(recorder, "RECORDINGS_DIR", tmp_path / "recordings")

    with ServerThread(create_app(DemoApp(use_lichess=False))) as server, httpx.Client(base_url=server.url, timeout=20) as http:
        page = http.get("/")
        assert page.status_code == 200 and "Will the next move be a blunder?" in page.text
        for asset in ["/static/app.js", "/static/style.css", "/static/vendor/chessground/chessground.min.js",
                      "/static/vendor/chessground/chessground.cburnett.css"]:
            assert http.get(asset).status_code == 200, asset

        state = http.get("/api/state").json()
        assert state["game"] is None and state["connection"]["state"] == "no-token"
        assert 0 < state["model"]["baseRate"] < 1

        assert http.post("/api/follow", json={"game": "not a link"}).status_code == 400
        assert http.post("/api/replay", json={"name": "missing"}).status_code == 404
        replays = http.get("/api/replays").json()["replays"]
        assert "sample: blitz_3plus0_short" in replays

        # Server-sent events: the first message is a full snapshot.
        with http.stream("GET", "/events") as events:
            first = next(line for line in events.iter_lines() if line.startswith("data: "))
        assert json.loads(first[len("data: "):])["game"] is None

        assert http.post("/api/replay", json={"name": "sample: blitz_3plus0_short", "speed": "fast"}).status_code == 422
        assert http.post("/api/token", json={"token": "x"}).status_code == 400      # started without Lichess
        assert http.delete("/api/token").status_code == 400
        names = {"names": [{"player": "player a", "shown": "Anna"}, {"player": "Player B", "shown": ""}]}
        assert http.post("/api/names", json=names).status_code == 200
        assert http.post("/api/replay", json={"name": "sample: blitz_3plus0_short", "speed": 50}).status_code == 200

        deadline = time.monotonic() + 180
        game = None
        while time.monotonic() < deadline:
            game = http.get("/api/state").json()["game"]
            if game and game["summary"] and len(game["verdicts"]) == 43:
                break
            time.sleep(0.3)
        assert game is not None and game["summary"], "the replay did not finish in time"

        assert game["white"]["name"] == "Anna" and game["white"]["lichessName"] == "Player A"
        assert game["black"]["name"] == "Player B" and game["resultText"] == "Checkmate: Anna wins"
        assert game["timeControl"] == "3+0" and game["scoredAs"] == "5+0" and game["source"] == "replay"
        assert game["ply"] == 43 and game["status"] == "mate" and game["winner"] == "white"
        assert len(game["predictions"]) == 43
        assert all(0.0 <= p["p"] <= 1.0 for p in game["predictions"])
        assert all(p["computedAt"] >= p["receivedAt"] for p in game["predictions"])
        assert game["summary"]["moves"] == 43
        assert game["summary"]["blunders"] == sum(game["verdicts"].values())

        # stop and resume are harmless on a finished game; clearing empties the stage
        assert http.post("/api/stop").status_code == 200 and http.post("/api/resume").status_code == 200
        assert http.get("/api/state").json()["game"]["summary"]["moves"] == 43
        assert http.post("/api/clear").status_code == 200
        assert http.get("/api/state").json()["game"] is None
    assert not (tmp_path / "recordings").exists()     # replays are not recorded again
