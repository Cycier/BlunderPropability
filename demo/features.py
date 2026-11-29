"""Live features for the position on the board.

Nothing is re-implemented here: every measurement comes from the team's Complexity.py, and the
clock bookkeeping copies the loop in Complexity.process_pgn line for line. That keeps the numbers
the model sees during the demo identical to the numbers it was trained on.
"""
import math

import chess

from .config import SCORE_UNTRAINED_AS, TRAINED_TIME_CONTROLS
from .team_code import complexity as C

# The primary model's 49 predictors (M3 in notebooks/03_pipeline_models.ipynb), in training order.
TC_COLUMNS = ["tc_60+0", "tc_600+0"]

BLOCK_A = [
    "mover_elo", "rating_difference",
    "time_left_log1p", "time_left_fraction",
    "low_time_10s", "clock_difference",
    "last_move_seconds", "move_number",
] + TC_COLUMNS

BLOCK_B = [
    "legal_move_count", "capture_move_count",
    "checking_move_count", "checking_capture_count",
    "promotion_move_count", "castling_move_count",
    "in_check", "checker_count",
    "material_balance_cp", "total_material_cp",
    "own_non_pawn_material_cp", "opponent_non_pawn_material_cp",
    "own_queen_count", "opponent_queen_count",
    "own_bishop_pair", "opponent_bishop_pair",
    "own_doubled_pawn_count", "opponent_doubled_pawn_count",
    "own_isolated_pawn_count", "opponent_isolated_pawn_count",
    "own_passed_pawn_count", "opponent_passed_pawn_count",
    "own_king_zone_attacked_count", "opponent_king_zone_attacked_count",
    "own_pawn_shield_count", "opponent_pawn_shield_count",
    "own_castling_rights_count", "opponent_castling_rights_count",
    "own_pinned_piece_count", "opponent_pinned_piece_count",
    "own_attacked_piece_count", "opponent_attacked_piece_count",
    "own_hanging_piece_count", "opponent_hanging_piece_count",
    "own_hanging_material_cp", "opponent_hanging_material_cp",
    "own_rooks_on_open_files_count", "opponent_rooks_on_open_files_count",
]

BLOCK_C = ["pre_eval_cp"]

M3_FEATURES = BLOCK_A + BLOCK_B + BLOCK_C

# Every column the demo can supply to a model, by name.
AVAILABLE_COLUMNS = set(C.PREDICTOR_COLUMNS) | set(TC_COLUMNS) | {"pre_eval_cp_missing"}


def lichess_clock_seconds(milliseconds):
    """Whole seconds, rounded the way Lichess writes PGN clock comments (Centis.roundSeconds).

    The training clocks came from those PGN comments, so the live clock is rounded the same way.
    """
    if milliseconds is None:
        return None
    centiseconds = int(milliseconds) // 10
    return (centiseconds + 50) // 100


def scoring_time_control(time_control: str) -> str:
    """The time control the model is told about: the real one if it was trained on it."""
    return time_control if time_control in TRAINED_TIME_CONTROLS else SCORE_UNTRAINED_AS


class LiveGame:
    """A game in progress, with the same state process_pgn keeps while it walks through a PGN."""

    def __init__(self, white_rating, black_rating, time_control: str):
        self.time_control = time_control
        self.scored_as = scoring_time_control(time_control)

        # Complexity reads these three PGN headers; ratings must be digit strings, as in a PGN.
        self.headers = {"TimeControl": self.scored_as}
        if white_rating is not None:
            self.headers["WhiteElo"] = str(int(white_rating))
        if black_rating is not None:
            self.headers["BlackElo"] = str(int(black_rating))

        self.board = chess.Board()
        self.clocks = {chess.WHITE: None, chess.BLACK: None}
        self.last_spent = {chess.WHITE: None, chess.BLACK: None}

    def feature_row(self) -> dict:
        """The team's 59 pre-move measurements for the player about to move."""
        return C.get_all_features(self.headers, self.board, self.clocks, self.last_spent)

    def push(self, move: chess.Move, clock_after):
        """Play a move. clock_after is the mover's clock once the move is made, as in a PGN."""
        player = self.board.turn
        self.board.push(move)

        previous = self.clocks[player]
        self.last_spent[player] = None
        if previous is not None and clock_after is not None:
            self.last_spent[player] = previous - clock_after
        self.clocks[player] = clock_after


def model_row(feature_row: dict, pre_eval_cp, scored_as: str) -> dict:
    """All columns a model may ask for, as numbers; unknown values become NaN."""
    row = dict(feature_row)
    row["pre_eval_cp"] = pre_eval_cp
    row["pre_eval_cp_missing"] = int(pre_eval_cp is None)
    row["tc_60+0"] = int(scored_as == "60+0")
    row["tc_600+0"] = int(scored_as == "600+0")
    return {name: _number(value) for name, value in row.items()}


def _number(value) -> float:
    return math.nan if value is None else float(value)


def parse_lichess_move(board: chess.Board, uci: str) -> chess.Move:
    """Read a UCI move from Lichess. Castling may arrive as king-takes-rook (e1h1); python-chess
    turns it into the standard e1g1, so it compares equal to the engine's moves. Raises ValueError
    for a move that is not legal on this board."""
    return board.parse_uci(uci)
