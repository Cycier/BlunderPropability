"""One game on stage: positions come in, blunder probabilities and blunder verdicts come out.

For every new position the session
  1. computes the team's features and one Stockfish search (pre_eval_cp), then asks the model for
     the probability that the player to move blunders, and
  2. once that player has moved, labels the move with the team's blunder rule (a second search
     with the played move forced). Verdicts are only shown in the end-of-game summary.
"""
import asyncio
import logging
import time
from dataclasses import asdict, dataclass

import chess

from .engine import label_move, pre_eval_cp
from .features import LiveGame, lichess_clock_seconds, model_row, parse_lichess_move

log = logging.getLogger(__name__)

LIVE_STATUSES = ("created", "started")
SUMMARY_FIRST_LOOK_SECONDS = 2    # the summary appears after this long at the latest
SUMMARY_WAIT_SECONDS = 120        # and is completed when the remaining verdicts are in

STATUS_TEXT = {
    "mate": "Checkmate",
    "resign": "Resignation",
    "outoftime": "Out of time",
    "timeout": "Opponent left the game",
    "draw": "Draw",
    "stalemate": "Stalemate",
    "aborted": "Game aborted",
    "noStart": "Game not started",
    "insufficientMaterialClaim": "Draw (insufficient material)",
    "cheat": "Game ended by Lichess",
    "variantEnd": "Game over",
    "unknownFinish": "Game over",
}


@dataclass
class Player:
    name: str
    rating: int | None = None
    provisional: bool = False
    title: str | None = None


@dataclass
class GameInfo:
    game_id: str
    white: Player
    black: Player
    time_control: str            # as played, e.g. "180+0"
    source: str                  # "lichess", "lichess-delayed" or "replay"
    url: str | None = None


def display_time_control(time_control: str) -> str:
    """'180+0' -> '3+0', the way players name time controls."""
    try:
        initial, increment = time_control.split("+")
        minutes = int(initial) / 60
        shown = str(int(minutes)) if minutes == int(minutes) else f"{minutes:g}"
        return f"{shown}+{int(increment)}"
    except ValueError:
        return time_control


class GameSession:
    def __init__(self, info: GameInfo, model, predict_engine, verdict_engine,
                 on_change=lambda: None, on_summary=lambda session: None):
        self.info = info
        self.model = model
        self.predict_engine = predict_engine
        self.verdict_engine = verdict_engine
        self.on_change = on_change
        self.on_summary = on_summary

        self.live = self._new_live_game()
        self.moves: list[chess.Move] = []
        self.sans: list[str] = []
        self.move_clocks: list[int | None] = []   # mover's clock after each move, PGN-style seconds

        initial_ms = int(info.time_control.split("+")[0]) * 1000
        self.clock_ms = {"white": initial_ms, "black": initial_ms}
        self.clock_as_of = time.time()

        self.status = "started"
        self.winner = None
        self.stopped = False
        self.started_at = time.time()

        self.predictions: dict[int, dict] = {}    # keyed by the ply the prediction is about
        self.verdicts: dict[int, dict] = {}
        self.summary: dict | None = None

        self._best: dict[int, asyncio.Future] = {}   # best-move search of the position before a ply
        self._predict_queue: asyncio.Queue = asyncio.Queue()
        self._verdict_queue: asyncio.Queue = asyncio.Queue()
        self._tasks: list[asyncio.Task] = []
        self._summary_task: asyncio.Task | None = None
        self._saved = False
        # Sides whose move-time history has a hole (after joining mid-game or a long connection
        # gap). Their next move is not predicted: the model would read the hole as "move 1".
        self._catching_up: set[chess.Color] = set()
        # Sides whose clock was read while they were thinking (so it is a little too low): the
        # time spent on the move in progress cannot be measured either.
        self._inexact_clock: set[chess.Color] = set()
        self._held_state: tuple | None = None    # the newest message received while stopped

    def _new_live_game(self) -> LiveGame:
        return LiveGame(self.info.white.rating, self.info.black.rating, self.info.time_control)

    # ---- lifecycle -------------------------------------------------------------------------

    def start(self):
        """Start the workers. Call inside the event loop, then feed the first message.

        Nothing is predicted yet: the first apply_state() shows whether the game is at its start
        (predict move 1) or already under way (catch up first).
        """
        self._tasks = [asyncio.create_task(self._predict_worker()),
                       asyncio.create_task(self._verdict_worker())]
        self.on_change()

    def close(self):
        """Leave the stage (a new game is starting or the server is shutting down)."""
        for task in self._tasks:
            task.cancel()
        if self._summary_task is not None and not self._summary_task.done():
            self._summary_task.cancel()
        self._save()   # also keeps a game that is replaced or shut down before its summary

    def _save(self):
        if self._saved:
            return
        self._saved = True
        try:
            self.on_summary(self)
        except Exception:
            log.exception("Saving the finished game failed")

    @property
    def over(self) -> bool:
        return self.status not in LIVE_STATUSES

    @property
    def source_finished(self) -> bool:
        """True once the source has reported the end of the game, even if the stage is stopped."""
        return self.over or (self._held_state is not None and self._held_state[3] not in LIVE_STATUSES)

    # ---- input -----------------------------------------------------------------------------

    def apply_state(self, moves: list[str], white_ms=None, black_ms=None, status="started", winner=None,
                    clocks_exact: bool = True):
        """Bring the session up to date with the full move list and the two clocks.

        clocks_exact=False says the clocks were read at an arbitrary moment (Lichess's gameFull on
        connecting): the clock of the side to move is then already reduced by its thinking time.
        A message sent when a move is played has exact clocks.
        """
        if self.over:
            return
        if self.stopped:   # keep the newest message so the live view can be resumed
            self._held_state = (list(moves), white_ms, black_ms, status, winner, clocks_exact)
            return

        known = [move.uci() for move in self.moves]
        rewound = False
        if not self._extends(known, moves):
            keep = self._common_prefix(known, moves)
            self._rewind(keep, white_ms, black_ms, more_moves_follow=len(moves) > keep)
            rewound = True

        new_moves = moves[len(self.moves):]
        game_live = status in LIVE_STATUSES
        try:
            if len(new_moves) == 1 and not rewound:
                # The normal case, identical to the training bookkeeping: one move, and the
                # mover's clock after it (exact even in a gameFull: the mover's clock is stopped).
                clock_ms = white_ms if self.live.board.turn == chess.WHITE else black_ms
                self._push(new_moves[0], lichess_clock_seconds(clock_ms))
            elif new_moves:
                self._push_after_gap(new_moves, white_ms, black_ms, clocks_exact, history_known=not rewound)
        except ValueError:
            log.exception("Stopped following moves: the move list from the source is not legal")

        if white_ms is not None and black_ms is not None:
            self.clock_ms = {"white": int(white_ms), "black": int(black_ms)}
            self.clock_as_of = time.time()

        if not game_live:
            self.finish(status, winner)
        else:
            self._predict_current_position()
        self.on_change()

    def finish(self, status: str, winner=None):
        if self.over:
            return
        if self.stopped:   # held like any other message, so the stopped view stays consistent
            moves, white_ms, black_ms = (self._held_state or ([m.uci() for m in self.moves], None, None))[:3]
            exact = self._held_state[5] if self._held_state else True
            self._held_state = (moves, white_ms, black_ms, status, winner, exact)
            return
        self.status = status
        self.winner = winner
        self._schedule_summary()
        self.on_change()

    def stop(self):
        """The presenter ends the demo before the game is over: freeze and summarise."""
        if self.stopped or self.over:
            return
        self.freeze_clock()
        self.stopped = True
        self._schedule_summary()
        self.on_change()

    def freeze_clock(self):
        """Fix the running clock at its current value (the demo is stopped or the feed dropped)."""
        running = self._running_color()
        now = time.time()
        if running is not None:
            elapsed_ms = int((now - self.clock_as_of) * 1000)
            self.clock_ms[running] = max(0, self.clock_ms[running] - elapsed_ms)
        self.clock_as_of = now

    def _running_color(self) -> str | None:
        if self.over or self.stopped or len(self.moves) < 2:   # clocks start after each side's first move
            return None
        return "white" if self.live.board.turn == chess.WHITE else "black"

    def resume(self):
        """Undo stop(): go back to the live game, including the moves played in the meantime."""
        if not self.stopped:
            return
        self.stopped = False
        if self._summary_task is not None and not self._summary_task.done():
            self._summary_task.cancel()
        self._summary_task = None
        self.summary = None
        self._saved = False
        held, self._held_state = self._held_state, None
        if held is not None:
            self.apply_state(*held)
        self.on_change()

    # ---- move handling ---------------------------------------------------------------------

    def _extends(self, known: list[str], incoming: list[str]) -> bool:
        if len(incoming) < len(known):
            return False
        board = chess.Board()
        for ours, theirs in zip(known, incoming):
            try:
                if parse_lichess_move(board, theirs).uci() != ours:
                    return False
            except ValueError:
                return False
            board.push_uci(ours)
        return True

    def _common_prefix(self, known: list[str], incoming: list[str]) -> int:
        board = chess.Board()
        count = 0
        for ours, theirs in zip(known, incoming):
            try:
                if parse_lichess_move(board, theirs).uci() != ours:
                    break
            except ValueError:
                break
            board.push_uci(ours)
            count += 1
        return count

    def _push(self, uci: str, clock_after):
        board = self.live.board
        ply = len(self.moves) + 1
        player = board.turn
        move = parse_lichess_move(board, uci)
        san = board.san(move)
        board_before = board.copy()   # keeps the move history, as in the labelling run

        self.live.push(move, clock_after)
        self.moves.append(move)
        self.sans.append(san)
        self.move_clocks.append(clock_after)

        if player in self._inexact_clock:
            # The clock before this move was read mid-think, so the time spent on it is unknown.
            # The clock after it is exact, so the history is complete again one move later.
            self._inexact_clock.discard(player)
            self.live.last_spent[player] = None
            self._catching_up.add(player)
        elif self.live.last_spent[player] is not None:
            self._catching_up.discard(player)   # this side's timing history is complete again
        else:
            self._mark_hole(player)

        best = self._best.get(ply)
        if best is not None:   # only moves whose position was predicted get a verdict
            self._verdict_queue.put_nowait((ply, board_before, move, best))

    def _moves_made(self, side: chess.Color) -> int:
        return (len(self.moves) + (1 if side == chess.WHITE else 0)) // 2

    def _mark_hole(self, side: chess.Color):
        """A missing value is normal at the start of a game (and was in the training data):
        no clock before a side's first move, no move time before its third. Anywhere else it is
        a hole in what the dashboard saw, and the side sits out until the hole has passed."""
        made = self._moves_made(side)
        if (made >= 1 and self.live.clocks[side] is None) or (made >= 2 and self.live.last_spent[side] is None):
            self._catching_up.add(side)

    def _push_after_gap(self, new_moves: list[str], white_ms, black_ms, clocks_exact: bool, history_known: bool):
        """Several moves arrived at once (joining a game in progress, or after a lost connection).

        The message only carries the two clocks as they are now. For the side that moved last,
        that is its clock after its latest move. The same holds for the side to move if the
        message was sent when the last move was played (clocks_exact); otherwise its clock has
        been running and is marked inexact. The time a side spent on its latest move is known
        only if it made a single move in the gap and its clock before the gap is known.
        """
        before = dict(self.live.clocks) if history_known else {chess.WHITE: None, chess.BLACK: None}
        first_new = len(self.moves)
        for uci in new_moves:
            self._push(uci, None)

        latest_ms = {chess.WHITE: white_ms, chess.BLACK: black_ms}
        to_move = self.live.board.turn
        for side in (chess.WHITE, chess.BLACK):
            own = [index for index in range(first_new, len(self.moves))
                   if (index % 2 == 0) == (side == chess.WHITE)]
            if not own:
                continue
            now = lichess_clock_seconds(latest_ms[side])
            exact = clocks_exact or side != to_move
            self.live.clocks[side] = now
            self.move_clocks[own[-1]] = now if exact else None
            self._inexact_clock.discard(side)
            if exact and len(own) == 1 and before[side] is not None and now is not None:
                self.live.last_spent[side] = before[side] - now
                self._catching_up.discard(side)
                continue
            self.live.last_spent[side] = None
            if not exact and now is not None:
                self._inexact_clock.add(side)
                self._catching_up.add(side)
            else:
                self._catching_up.discard(side)
                self._mark_hole(side)

    def _predict_current_position(self):
        board = self.live.board
        if board.is_game_over() or board.turn in self._catching_up:
            return
        if len(self.moves) + 1 not in self._best:
            self._enqueue_prediction()

    def _enqueue_prediction(self):
        ply = len(self.moves) + 1
        future = asyncio.get_running_loop().create_future()
        self._best[ply] = future
        self._predict_queue.put_nowait((ply, self.live.board.copy(), self.live.feature_row(), future, time.time()))

    def _rewind(self, keep: int, white_ms=None, black_ms=None, more_moves_follow: bool = False):
        """A takeback: rebuild the game up to the last move both move lists share."""
        log.info("Move list changed (takeback); keeping the first %d moves", keep)
        moves, clocks = self.moves[:keep], self.move_clocks[:keep]
        self.live = self._new_live_game()
        self.moves, self.sans, self.move_clocks = [], [], []
        for move, clock in zip(moves, clocks):
            self.sans.append(self.live.board.san(move))
            self.live.push(move, clock)
            self.moves.append(move)
            self.move_clocks.append(clock)

        # The position before ply keep+1 is unchanged, so its prediction stays valid.
        self.predictions = {ply: p for ply, p in self.predictions.items() if ply <= keep + 1}
        self.verdicts = {ply: v for ply, v in self.verdicts.items() if ply <= keep}
        self._best = {ply: f for ply, f in self._best.items() if ply <= keep + 1}
        self._catching_up.clear()
        self._inexact_clock.clear()

        if not more_moves_follow:
            # A plain takeback: the clocks in the message are the truth from here on.
            latest_ms = {chess.WHITE: white_ms, chess.BLACK: black_ms}
            for side in (chess.WHITE, chess.BLACK):
                if self._moves_made(side) >= 1 and latest_ms[side] is not None:
                    self.live.clocks[side] = lichess_clock_seconds(latest_ms[side])
        for side in (chess.WHITE, chess.BLACK):
            self._mark_hole(side)

    # ---- workers ---------------------------------------------------------------------------

    async def _predict_worker(self):
        while True:
            ply, board, features, future, received_at = await self._predict_queue.get()
            try:
                analysis = await asyncio.to_thread(self.predict_engine.analyse, board)
                if self._best.get(ply) is future:   # still the game's line (no takeback since)
                    centipawns = pre_eval_cp(analysis, board.turn)
                    probability = self.model.predict(model_row(features, centipawns, self.live.scored_as))
                    self.predictions[ply] = {
                        "ply": ply,
                        "color": "white" if board.turn == chess.WHITE else "black",
                        "moveNumber": board.fullmove_number,
                        "p": round(probability, 4),
                        "preEvalCp": centipawns,
                        # when the position arrived and when its prediction was ready (epoch ms)
                        "receivedAt": int(received_at * 1000),
                        "computedAt": int(time.time() * 1000),
                    }
                    self.on_change()
                future.set_result(analysis)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Prediction for ply %d failed", ply)
                if not future.done():
                    future.set_result(None)
            finally:
                self._predict_queue.task_done()

    async def _verdict_worker(self):
        while True:
            ply, board, move, best_future = await self._verdict_queue.get()
            try:
                best = await best_future
                if best is None:
                    best = await asyncio.to_thread(self.verdict_engine.analyse, board)
                if best is not None and move == best["pv"][0]:
                    played = best
                else:
                    played = await asyncio.to_thread(self.verdict_engine.analyse, board, move)
                label = label_move(best, played, board.turn)
                if ply <= len(self.moves) and self.moves[ply - 1] == move:
                    self.verdicts[ply] = {
                        "ply": ply,
                        "y": label["y"],
                        "lossCp": label["eval_loss_cp"],
                        "status": label["label_status"],
                    }
                    if self.summary is not None:   # a verdict that arrived after the summary
                        self.summary = build_summary(self)
                    self.on_change()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Blunder verdict for ply %d failed", ply)
            finally:
                self._verdict_queue.task_done()

    # ---- summary ---------------------------------------------------------------------------

    def _schedule_summary(self):
        if self._summary_task is None:
            self._summary_task = asyncio.create_task(self._summarise())

    async def _summarise(self):
        """Show the summary quickly, then complete it once every pending verdict has arrived."""
        drained = asyncio.ensure_future(self._drain())
        done, _ = await asyncio.wait({drained}, timeout=SUMMARY_FIRST_LOOK_SECONDS)
        self.summary = build_summary(self)
        self.on_change()
        if not done:
            try:
                await asyncio.wait_for(drained, timeout=SUMMARY_WAIT_SECONDS)
            except asyncio.TimeoutError:
                log.warning("Some blunder verdicts were still missing when the game was saved")
            self.summary = build_summary(self)
            self.on_change()
        self._save()

    async def _drain(self):
        await self._predict_queue.join()
        await self._verdict_queue.join()

    # ---- output ----------------------------------------------------------------------------

    def result_text(self, names: dict | None = None) -> str:
        if self.stopped and not self.over:
            return "Demo stopped"
        names = names or {"white": self.info.white.name, "black": self.info.black.name}
        text = STATUS_TEXT.get(self.status, "Game over")
        if self.winner in ("white", "black"):
            text += f": {names[self.winner]} wins"
        return text

    def to_dict(self, names: dict | None = None) -> dict:
        """Everything the stage page draws. `names` replaces the Lichess names on screen."""
        board = self.live.board
        running = self._running_color()

        predictions = []
        for ply in sorted(self.predictions):
            item = dict(self.predictions[ply])
            if ply <= len(self.sans):
                item["san"] = self.sans[ply - 1]
            predictions.append(item)

        players = {"white": asdict(self.info.white), "black": asdict(self.info.black)}
        for color, player in players.items():
            player["lichessName"] = player["name"]
            if names and names.get(color):
                player["name"] = names[color]
        shown = {color: player["name"] for color, player in players.items()}

        scored_as = self.live.scored_as
        return {
            "id": self.info.game_id,
            "url": self.info.url,
            "source": self.info.source,
            "timeControl": display_time_control(self.info.time_control),
            "scoredAs": display_time_control(scored_as) if scored_as != self.info.time_control else None,
            "white": players["white"],
            "black": players["black"],
            "fen": board.fen(),
            "lastMove": self.moves[-1].uci() if self.moves else None,
            "turn": "white" if board.turn == chess.WHITE else "black",
            "check": board.is_check(),
            "ply": len(self.moves),
            "status": self.status,
            "winner": self.winner,
            "over": self.over,
            "stopped": self.stopped,
            "resultText": self.result_text(shown) if (self.over or self.stopped) else None,
            # sides whose next move is not predicted because the dashboard missed part of the game
            "catchingUp": sorted("white" if side == chess.WHITE else "black" for side in self._catching_up),
            "clock": {
                "white": self.clock_ms["white"],
                "black": self.clock_ms["black"],
                "running": running,
                "asOf": int(self.clock_as_of * 1000),
            },
            "predictions": predictions,
            # Verdicts stay off the stage during the game; they appear with the summary.
            "verdicts": {str(ply): v["y"] for ply, v in self.verdicts.items()} if self.summary else {},
            "summary": self.summary,
        }


def build_summary(session: GameSession) -> dict:
    """Compare what the model predicted before each move with what Stockfish says happened."""
    rows = []
    for ply in sorted(session.predictions):
        verdict = session.verdicts.get(ply)
        if verdict is None or verdict["y"] is None:
            continue
        prediction = session.predictions[ply]
        rows.append({
            "ply": ply,
            "color": prediction["color"],
            "moveNumber": prediction["moveNumber"],
            "san": session.sans[ply - 1] if ply <= len(session.sans) else None,
            "p": prediction["p"],
            "y": verdict["y"],
        })

    def mean(values):
        values = list(values)
        return round(sum(values) / len(values), 4) if values else None

    blunders = [row for row in rows if row["y"] == 1]
    others = [row for row in rows if row["y"] == 0]
    top_k = min(10, max(1, len(rows) // 2)) if rows else 0
    riskiest = sorted(rows, key=lambda row: row["p"], reverse=True)

    players = {}
    for color in ("white", "black"):
        own = [row for row in rows if row["color"] == color]
        players[color] = {
            "moves": len(own),
            "blunders": sum(row["y"] for row in own),
            "meanRisk": mean(row["p"] for row in own),
        }

    return {
        "moves": len(rows),
        "blunders": len(blunders),
        "expectedBlunders": round(sum(row["p"] for row in rows), 2),
        "meanRiskBeforeBlunders": mean(row["p"] for row in blunders),
        "meanRiskBeforeOtherMoves": mean(row["p"] for row in others),
        "topK": top_k,
        "topKBlunders": sum(row["y"] for row in riskiest[:top_k]),
        "topKByChance": round(top_k * len(blunders) / len(rows), 2) if rows else None,
        "players": players,
        "riskiest": riskiest[:5],
    }
