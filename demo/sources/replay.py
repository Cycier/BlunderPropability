"""Replays a recorded game (a PGN with [%clk] comments) through the same pipeline as a live game.

Used for rehearsals, for the automated tests, and as the fallback if the venue has no internet.
"""
import asyncio
from pathlib import Path

import chess
import chess.pgn

from ..session import GameInfo, Player

FIRST_MOVES_SECONDS = 1.5   # Lichess clocks only start after each side's first move


def read_replay(path: Path):
    """Return (GameInfo, steps, status, winner).

    Each step is (uci, white_ms, black_ms, seconds_spent). A side's clock is None while it is
    not known, which happens in a recording of a game the dashboard joined part-way: the moves
    before the join have no [%clk] comment.
    """
    with open(path, encoding="utf-8") as handle:
        game = chess.pgn.read_game(handle)
    if game is None:
        raise ValueError(f"{path.name} contains no game")
    headers = game.headers

    def rating(key):
        value = headers.get(key, "")
        return int(value) if value.isdigit() else None

    time_control = headers.get("TimeControl", "180+0")
    if "+" not in time_control:
        time_control = "180+0"
    initial_ms = int(time_control.split("+")[0]) * 1000

    info = GameInfo(
        game_id=headers.get("Site", path.stem).rstrip("/").split("/")[-1] or path.stem,
        white=Player(name=headers.get("White", "White"), rating=rating("WhiteElo")),
        black=Player(name=headers.get("Black", "Black"), rating=rating("BlackElo")),
        time_control=time_control,
        source="replay",
        url=headers.get("Site") if headers.get("Site", "").startswith("http") else None,
    )

    clocks = {chess.WHITE: initial_ms, chess.BLACK: initial_ms}
    clock_known = {chess.WHITE: True, chess.BLACK: True}   # both start on the full clock
    steps = []
    board = game.board()
    for node in game.mainline():
        player = board.turn
        seconds = node.clock()
        spent = FIRST_MOVES_SECONDS
        if seconds is None:
            clock_known[player] = False
        else:
            new_ms = int(round(seconds * 1000))
            if board.ply() >= 2 and clock_known[player]:
                spent = max(0.0, (clocks[player] - new_ms) / 1000)
            clocks[player] = new_ms
            clock_known[player] = True
        steps.append((node.move.uci(),
                      clocks[chess.WHITE] if clock_known[chess.WHITE] else None,
                      clocks[chess.BLACK] if clock_known[chess.BLACK] else None,
                      spent))
        board.push(node.move)

    result = headers.get("Result", "*")
    termination = headers.get("Termination", "")
    outcome = board.outcome()
    if outcome is not None and outcome.termination == chess.Termination.CHECKMATE:
        status = "mate"
    elif outcome is not None:
        status = "draw"
    elif termination in ("Time forfeit", "outoftime"):
        status = "outoftime"
    elif result == "1/2-1/2":
        status = "draw"
    elif result in ("1-0", "0-1"):
        status = "resign"
    else:
        status = None   # an unfinished recording (the presenter stopped the demo)
    winner = {"1-0": "white", "0-1": "black"}.get(result)
    return info, steps, status, winner


class ReplaySource:
    def __init__(self, stage, path: Path, speed: float = 1.0, max_wait: float = 20.0):
        self.stage = stage
        self.path = Path(path)
        self.speed = max(speed, 0.01)
        self.max_wait = max_wait

    async def run(self):
        info, steps, status, winner = read_replay(self.path)
        session = self.stage.start_game(info)
        if steps and steps[0][1] is not None:   # recorded from move 1 (not joined part-way)
            initial_ms = int(info.time_control.split("+")[0]) * 1000
            session.apply_state([], initial_ms, initial_ms)   # the start position, as a live source sends it
        moves = []
        delivered = 0
        for index, (uci, white_ms, black_ms, spent) in enumerate(steps):
            moves.append(uci)
            mover_clock = white_ms if index % 2 == 0 else black_ms
            if mover_clock is None:
                continue   # recorded without a clock: delivered together with the next clocked move
            await asyncio.sleep(min(spent, self.max_wait) / self.speed)
            session.apply_state(list(moves), white_ms, black_ms)
            delivered = len(moves)
        if delivered < len(moves):
            session.apply_state(list(moves))
        if status is not None:
            await asyncio.sleep(1.0 / self.speed)
            session.finish(status, winner)
        else:
            session.stop()
