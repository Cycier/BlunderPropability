"""Saves each finished live game so it can be replayed later (rehearsals, or a backup on demo day).

The PGN carries the same headers and [%clk] comments a Lichess export has, so the replay source
and the team's own scripts can both read it.
"""
import datetime as dt
import json

import chess
import chess.pgn

from .config import RECORDINGS_DIR

RESULTS = {"white": "1-0", "black": "0-1"}


def build_pgn(session) -> chess.pgn.Game:
    info = session.info
    game = chess.pgn.Game()
    game.headers["Event"] = "Blunder probability demo"
    game.headers["Site"] = info.url or f"https://lichess.org/{info.game_id}"
    game.headers["Date"] = dt.datetime.fromtimestamp(session.started_at).strftime("%Y.%m.%d")
    game.headers["White"] = info.white.name
    game.headers["Black"] = info.black.name
    if info.white.rating is not None:
        game.headers["WhiteElo"] = str(info.white.rating)
    if info.black.rating is not None:
        game.headers["BlackElo"] = str(info.black.rating)
    game.headers["TimeControl"] = info.time_control
    game.headers["Termination"] = session.status
    if session.winner in RESULTS:
        game.headers["Result"] = RESULTS[session.winner]
    elif session.over and session.status in ("draw", "stalemate", "insufficientMaterialClaim"):
        game.headers["Result"] = "1/2-1/2"
    else:
        game.headers["Result"] = "*"

    node = game
    for move, clock in zip(session.moves, session.move_clocks):
        node = node.add_variation(move)
        if clock is not None:
            node.set_clock(float(clock))
    return game


def save_recording(session):
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.fromtimestamp(session.started_at).strftime("%Y%m%d-%H%M%S")
    base = RECORDINGS_DIR / f"{stamp}_{session.info.game_id}"

    pgn_path = base.with_suffix(".pgn")
    pgn_path.write_text(str(build_pgn(session)) + "\n", encoding="utf-8")

    details = {
        "game": session.to_dict(),
        "verdicts": {str(ply): verdict for ply, verdict in sorted(session.verdicts.items())},
        "model": session.model.info,
    }
    base.with_suffix(".json").write_text(json.dumps(details, indent=2), encoding="utf-8")
    return pgn_path
