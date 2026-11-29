"""The live feature code must produce exactly what the team's process_pgn loop produces."""
import math

import chess
import chess.pgn
import pytest

from demo.features import (AVAILABLE_COLUMNS, M3_FEATURES, LiveGame, lichess_clock_seconds, model_row,
                           parse_lichess_move, scoring_time_control)
from demo.team_code import complexity as C

from .conftest import FIXTURES, SAMPLES

ALL_GAMES = sorted(FIXTURES.glob("*.pgn")) + sorted(SAMPLES.glob("*.pgn"))


def reference_rows(game, headers):
    """The bookkeeping of Complexity.process_pgn, copied without the engine and the CSV writing."""
    board = game.board()
    clocks = {chess.WHITE: None, chess.BLACK: None}
    last_spent = {chess.WHITE: None, chess.BLACK: None}
    rows = []
    for node in game.mainline():
        player = board.turn
        rows.append(C.get_all_features(headers, board, clocks, last_spent))
        board.push(node.move)
        current = node.clock()
        previous = clocks[player]
        last_spent[player] = None
        if previous is not None and current is not None:
            last_spent[player] = previous - current
        clocks[player] = current
    return rows


def live_rows(game):
    """The same game fed move by move, with clocks in milliseconds as the Lichess Board API sends them."""
    headers = game.headers
    live = LiveGame(int(headers["WhiteElo"]), int(headers["BlackElo"]), headers["TimeControl"])
    rows = []
    for node in game.mainline():
        rows.append(live.feature_row())
        milliseconds = int(node.clock() * 1000)
        live.push(parse_lichess_move(live.board, node.move.uci()), lichess_clock_seconds(milliseconds))
    return rows, live


@pytest.mark.parametrize("path", ALL_GAMES, ids=lambda p: p.stem)
def test_live_features_equal_the_training_features(path):
    with open(path, encoding="utf-8") as handle:
        game = chess.pgn.read_game(handle)
    rows, live = live_rows(game)

    # A time control the model was not trained on is scored as 5+0; a trained one is used as it is.
    headers = dict(game.headers)
    headers["TimeControl"] = live.scored_as
    expected = reference_rows(game, headers)

    assert len(rows) == len(expected) > 20
    for ply, (ours, theirs) in enumerate(zip(rows, expected), start=1):
        assert ours == theirs, f"ply {ply} differs"
    assert set(rows[0]) == set(C.PREDICTOR_COLUMNS) - {"pre_eval_cp"}


def test_trained_time_controls_are_kept_and_others_scored_as_blitz():
    assert scoring_time_control("60+0") == "60+0"
    assert scoring_time_control("300+0") == "300+0"
    assert scoring_time_control("600+0") == "600+0"
    assert scoring_time_control("180+0") == "300+0"
    assert scoring_time_control("120+1") == "300+0"


def test_untrained_time_control_uses_the_scoring_clock_for_derived_features():
    live = LiveGame(1500, 1600, "180+0")
    live.push(chess.Move.from_uci("e2e4"), 180)
    live.push(chess.Move.from_uci("e7e5"), 180)
    row = live.feature_row()   # White to move with 180 s on a clock the model reads as 5+0
    assert row["initial_seconds"] == 300
    assert row["time_left_seconds"] == 180
    assert row["time_left_fraction"] == pytest.approx(0.6)
    assert row["mover_elo"] == 1500 and row["rating_difference"] == -100


def test_clock_is_rounded_like_a_lichess_pgn():
    assert lichess_clock_seconds(180000) == 180
    assert lichess_clock_seconds(179500) == 180     # 179.5 s rounds up, as Centis.roundSeconds does
    assert lichess_clock_seconds(179490) == 179
    assert lichess_clock_seconds(499) == 0
    assert lichess_clock_seconds(500) == 1
    assert lichess_clock_seconds(None) is None


def test_missing_ratings_become_missing_values():
    live = LiveGame(None, 1400, "300+0")
    row = live.feature_row()
    assert row["mover_elo"] is None and row["rating_difference"] is None


def test_model_row_has_every_primary_model_column_as_a_number():
    live = LiveGame(1500, 1500, "180+0")
    row = model_row(live.feature_row(), pre_eval_cp=None, scored_as=live.scored_as)
    assert set(M3_FEATURES) <= set(row) <= AVAILABLE_COLUMNS
    assert all(isinstance(value, float) for value in row.values())
    assert math.isnan(row["pre_eval_cp"]) and row["pre_eval_cp_missing"] == 1
    assert math.isnan(row["time_left_log1p"])            # the clock is unknown before the first move
    assert row["tc_60+0"] == 0 and row["tc_600+0"] == 0   # 3+0 is scored as the 5+0 reference

    bullet = LiveGame(1500, 1500, "60+0")
    assert model_row(bullet.feature_row(), 12, bullet.scored_as)["tc_60+0"] == 1


def test_castling_is_read_in_both_notations():
    board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    assert parse_lichess_move(board, "e1g1") == chess.Move.from_uci("e1g1")
    assert parse_lichess_move(board, "e1h1") == chess.Move.from_uci("e1g1")   # king takes rook
    assert parse_lichess_move(board, "e1a1") == chess.Move.from_uci("e1c1")
    with pytest.raises(ValueError):
        parse_lichess_move(board, "e1e3")
