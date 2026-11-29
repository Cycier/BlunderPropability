"""Stockfish, configured and called exactly as in the team's labelling run.

Searches go through Complexity.analyse_position (100,000 nodes, fresh search state), and the
blunder label comes from Complexity.move_target, so the live pre-move evaluation and the live
blunder verdict match the training data's definitions.
"""
import logging
import threading

import chess
import chess.engine

from .config import stockfish_path
from .team_code import complexity as C

log = logging.getLogger(__name__)


class StockfishEngine:
    """One single-thread Stockfish process. Calls block; run them in a worker thread."""

    def __init__(self, path: str | None = None):
        self._path = path or stockfish_path()
        self._lock = threading.Lock()
        self._engine = None
        self.name = None
        self._start()

    def _start(self):
        self._engine = chess.engine.SimpleEngine.popen_uci(self._path)
        self._engine.configure({"Threads": C.THREADS, "Hash": C.HASH_MB, "SyzygyPath": ""})
        self.name = self._engine.id.get("name")

    def analyse(self, board: chess.Board, move: chess.Move | None = None):
        """Best continuation from this position, or the continuation after `move` if one is given."""
        root_moves = [move] if move is not None else None
        with self._lock:
            try:
                return C.analyse_position(self._engine, board, root_moves=root_moves)
            except chess.engine.EngineTerminatedError:
                log.warning("Stockfish stopped unexpectedly; restarting it once")
                self._start()
                return C.analyse_position(self._engine, board, root_moves=root_moves)

    def close(self):
        with self._lock:
            if self._engine is not None:
                try:
                    self._engine.quit()
                except chess.engine.EngineError:
                    pass
                self._engine = None


def pre_eval_cp(analysis, player: chess.Color):
    """The pre_eval_cp predictor: centipawns for the player to move, None for mates or bounds."""
    return C.pre_move_cp(analysis, player)


def label_move(best_analysis, played_analysis, player: chess.Color) -> dict:
    """The team's label for one played move: {'y', 'eval_loss_cp', 'label_status'}."""
    best_cp = C.pre_move_cp(best_analysis, player)
    played_cp = C.pre_move_cp(played_analysis, player)
    _, best_status = C.check_for_mate(best_analysis, player)
    _, played_status = C.check_for_mate(played_analysis, player)
    return C.move_target(best_cp, played_cp, best_status, played_status)
