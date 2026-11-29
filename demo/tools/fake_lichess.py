"""A stand-in for lichess.org that plays a recorded game through the real API formats.

It serves the four endpoints the demo uses, in the documented ND-JSON shapes, so the whole
Lichess path can be tested and rehearsed without internet or a second player:

    python -m demo.tools.fake_lichess demo/sample_games/blitz_3plus0_long.pgn --speed 4
    LICHESS_TOKEN=anything python -m demo.server --lichess-url http://127.0.0.1:8765

Endpoints: /api/account, /api/stream/event, /api/board/game/stream/{id}, /api/stream/game/{id}
and /game/export/{id}.
"""
import argparse
import asyncio
import json
from pathlib import Path

import chess
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ..sources.replay import read_replay

KEEP_ALIVE_SECONDS = 1.0
PUBLIC_DELAY_MOVES = 3


class FakeLichess:
    def __init__(self, pgn_path: Path, speed: float = 20.0, board_allowed: bool = True,
                 start_delay: float = 0.3, drop_board_stream_after: int | None = None,
                 game_id: str = "fakeGame", valid_token: str | None = None,
                 fail_board_stream_times: int = 0, drop_public_stream_after: int | None = None,
                 noisy_event_stream: bool = False, thinking_ms_in_game_full: int = 0,
                 event_stream_seconds: float | None = None):
        self.info, self.steps, self.status, self.winner = read_replay(Path(pgn_path))
        self.speed = speed
        self.board_allowed = board_allowed
        self.start_delay = start_delay
        self.drop_board_stream_after = drop_board_stream_after
        self.game_id = game_id
        self.valid_token = valid_token      # None accepts any token
        self.fail_board_stream_times = fail_board_stream_times    # answer 503 this many times first
        self.drop_public_stream_after = drop_public_stream_after  # cut the public feed once after N lines
        self.noisy_event_stream = noisy_event_stream              # send lines a client must survive
        # Real Lichess reports the clock of the side to move as "running" in gameFull: it is
        # already reduced by the time that side has been thinking.
        self.thinking_ms_in_game_full = thinking_ms_in_game_full
        self.event_stream_seconds = event_stream_seconds          # close the event stream after this long
        self.board_stream_requests = 0
        self.public_stream_requests = 0
        self.event_stream_requests = 0

        self.initial_ms = int(self.info.time_control.split("+")[0]) * 1000
        self.played = 0            # moves played so far
        self.finished = False
        self._changed = asyncio.Condition()
        self._runner: asyncio.Task | None = None
        self._dropped_once = False
        self.app = self._build_app()

    # ---- the game itself -------------------------------------------------------------------

    def _ensure_running(self):
        if self._runner is None:
            self._runner = asyncio.create_task(self._play())

    async def _play(self):
        await asyncio.sleep(self.start_delay)
        for _uci, _white, _black, spent in self.steps:
            await asyncio.sleep(min(spent, 20) / self.speed)
            async with self._changed:
                self.played += 1
                self._changed.notify_all()
        await asyncio.sleep(0.5 / self.speed)
        async with self._changed:
            self.finished = True
            self._changed.notify_all()

    async def _wait_for_change(self, seen_moves: int, seen_finished: bool):
        async with self._changed:
            await self._changed.wait_for(lambda: self.played != seen_moves or self.finished != seen_finished)

    def _moves(self, count: int) -> str:
        return " ".join(step[0] for step in self.steps[:count])

    def _clocks(self, count: int):
        white_ms = black_ms = self.initial_ms
        for _uci, white, black, _spent in self.steps[:count]:
            white_ms = white if white is not None else white_ms
            black_ms = black if black is not None else black_ms
        return white_ms, black_ms

    def _state(self, count: int, finished: bool, thinking_ms: int = 0) -> dict:
        white_ms, black_ms = self._clocks(count)
        if thinking_ms and count >= 2 and not finished:
            if count % 2 == 0:
                white_ms = max(0, white_ms - thinking_ms)
            else:
                black_ms = max(0, black_ms - thinking_ms)
        state = {"type": "gameState", "moves": self._moves(count), "wtime": white_ms, "btime": black_ms,
                 "winc": 0, "binc": 0, "status": "started"}
        if finished:
            state["status"] = self.status or "aborted"
            if self.winner:
                state["winner"] = self.winner
        return state

    def _player(self, player, public: bool) -> dict:
        if public:
            return {"user": {"name": player.name, "id": player.name.lower()}, "rating": player.rating}
        return {"id": player.name.lower(), "name": player.name, "title": None, "rating": player.rating}

    # ---- the HTTP API ----------------------------------------------------------------------

    def _build_app(self) -> FastAPI:
        app = FastAPI()
        fake = self

        def ndjson(generator):
            return StreamingResponse(generator, media_type="application/x-ndjson")

        def line(payload: dict) -> str:
            return json.dumps(payload) + "\n"

        @app.get("/api/account")
        async def account(request: Request):
            sent = request.headers.get("authorization", "")
            if not sent.startswith("Bearer ") or (fake.valid_token and sent != f"Bearer {fake.valid_token}"):
                return JSONResponse({"error": "No such token"}, status_code=401)
            return {"id": "tester", "username": "Tester"}

        @app.get("/api/stream/event")
        async def events():
            fake._ensure_running()
            fake.event_stream_requests += 1

            async def stream():
                opened = asyncio.get_running_loop().time()
                if fake.noisy_event_stream:
                    yield "[1, 2, 3]\n"
                    yield "this is not json\n"
                    yield line({"type": "gameStart", "game": "not an object"})
                    yield line({"type": "gameStart", "game": {"gameId": 42, "variant": "standard"}})
                    yield line({"type": "challenge", "challenge": {"id": "abc"}})
                yield line({"type": "gameStart", "game": {
                    "gameId": fake.game_id, "id": fake.game_id, "fullId": fake.game_id + "abcd",
                    "color": "white", "source": "friend", "speed": "blitz", "perf": "blitz", "rated": False,
                    "variant": {"key": "standard", "name": "Standard"},
                    "status": {"id": 20, "name": "started"},
                    "compat": {"bot": False, "board": fake.board_allowed},
                }})
                while True:
                    await asyncio.sleep(min(KEEP_ALIVE_SECONDS, 0.2))
                    if (fake.event_stream_seconds is not None
                            and asyncio.get_running_loop().time() - opened > fake.event_stream_seconds):
                        return   # the client reconnects and is told about the running game again
                    yield "\n"

            return ndjson(stream())

        @app.get("/api/board/game/stream/{game_id}")
        async def board_stream(game_id: str):
            if game_id != fake.game_id:
                return JSONResponse({"error": "No such game"}, status_code=404)
            if not fake.board_allowed:
                return JSONResponse({"error": "This game cannot be played with the Board API."}, status_code=400)
            fake._ensure_running()
            fake.board_stream_requests += 1
            if fake.board_stream_requests <= fake.fail_board_stream_times:
                return JSONResponse({"error": "Service Unavailable"}, status_code=503)

            async def stream():
                seen, seen_finished = fake.played, fake.finished
                yield line({
                    "type": "gameFull", "id": fake.game_id,
                    "variant": {"key": "standard", "name": "Standard", "short": "Std"},
                    "speed": "blitz", "perf": {"name": "Blitz"}, "rated": False,
                    "white": fake._player(fake.info.white, public=False),
                    "black": fake._player(fake.info.black, public=False),
                    "initialFen": "startpos",
                    "clock": {"initial": fake.initial_ms, "increment": 0},
                    "state": fake._state(seen, seen_finished, fake.thinking_ms_in_game_full),
                })
                sent = 0
                while not seen_finished:
                    try:
                        await asyncio.wait_for(fake._wait_for_change(seen, seen_finished), KEEP_ALIVE_SECONDS)
                    except asyncio.TimeoutError:
                        yield "\n"
                        continue
                    # one gameState per move, as Lichess sends them
                    while seen < fake.played:
                        seen += 1
                        last = fake.finished and seen == fake.played
                        yield line(fake._state(seen, last))
                        sent += 1
                        if (fake.drop_board_stream_after is not None and not fake._dropped_once
                                and sent >= fake.drop_board_stream_after):
                            fake._dropped_once = True
                            return   # simulate a dropped connection: the client must reconnect
                        if last:
                            seen_finished = True
                    if fake.finished and not seen_finished:
                        seen_finished = True
                        yield line(fake._state(seen, True))

            return ndjson(stream())

        @app.get("/api/stream/game/{game_id}")
        async def public_stream(game_id: str):
            if game_id != fake.game_id:
                return JSONResponse({"error": "No such game"}, status_code=404)
            fake._ensure_running()

            def description(final: bool) -> dict:
                data = {"id": fake.game_id, "variant": {"key": "standard", "name": "Standard", "short": "Std"},
                        "speed": "blitz", "perf": "blitz", "rated": False,
                        "players": {"white": fake._player(fake.info.white, public=True),
                                    "black": fake._player(fake.info.black, public=True)}}
                if final or fake.finished:   # a finished game is described as finished from the first line
                    data["status"] = {"id": 30, "name": fake.status or "aborted"}
                    if fake.winner:
                        data["winner"] = fake.winner
                return data

            def position(count: int) -> dict:
                board = chess.Board()
                for uci, *_ in fake.steps[:count]:
                    board.push_uci(uci)
                white_ms, black_ms = fake._clocks(count)
                data = {"fen": board.fen(), "wc": white_ms // 1000, "bc": black_ms // 1000}
                if count:
                    data["lm"] = fake.steps[count - 1][0]
                return data

            fake.public_stream_requests += 1
            first_request = fake.public_stream_requests == 1

            async def stream():
                yield line(description(final=False))
                emitted = 0   # positions sent: position k is "after k moves"
                seen, seen_finished = -1, False
                while True:
                    visible = fake.played + 1 if fake.finished else max(0, fake.played + 1 - PUBLIC_DELAY_MOVES)
                    while emitted < visible:
                        yield line(position(emitted))
                        emitted += 1
                        if (first_request and fake.drop_public_stream_after is not None
                                and emitted >= fake.drop_public_stream_after):
                            return   # simulate a dropped connection, once
                    if fake.finished:
                        yield line(description(final=True))
                        return
                    seen, seen_finished = fake.played, fake.finished
                    try:
                        await asyncio.wait_for(fake._wait_for_change(seen, seen_finished), KEEP_ALIVE_SECONDS)
                    except asyncio.TimeoutError:
                        yield "\n"

            return ndjson(stream())

        @app.get("/game/export/{game_id}")
        async def export(game_id: str):
            return {"id": game_id, "speed": "blitz",
                    "clock": {"initial": fake.initial_ms // 1000, "increment": 0},
                    "players": {"white": fake._player(fake.info.white, public=True),
                                "black": fake._player(fake.info.black, public=True)}}

        return app


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("pgn", type=Path)
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-board", action="store_true", help="refuse the real-time stream (tests the delayed fallback)")
    parser.add_argument("--start-delay", type=float, default=5.0)
    args = parser.parse_args()
    fake = FakeLichess(args.pgn, speed=args.speed, board_allowed=not args.no_board, start_delay=args.start_delay)
    print(f"Fake Lichess on http://127.0.0.1:{args.port} (game id {fake.game_id})", flush=True)
    uvicorn.run(fake.app, host="127.0.0.1", port=args.port, log_level="warning", timeout_graceful_shutdown=1)


if __name__ == "__main__":
    main()
