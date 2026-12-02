"""The dashboard server. Start it with `python -m demo.server` and open http://127.0.0.1:8000.

It serves the stage page, streams snapshots to it (server-sent events), and exposes a few
buttons for the presenter: save a Lichess token, follow a game by link, replay a recorded game,
stop or resume the demo, rename the players. It only listens on this computer.
"""
import argparse
import asyncio
import logging
import math
import mimetypes
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .engine import StockfishEngine
from .model import load_model
from .sources.lichess import LichessClient, LichessError, LichessSource, game_id_from_text
from .sources.replay import ReplaySource
from .stage import Stage

log = logging.getLogger("demo")

# Windows takes file types from its registry, where .js is sometimes plain text; browsers then
# refuse to run the page's scripts.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

HEARTBEAT_SECONDS = 15
NO_LICHESS = "The dashboard was started without Lichess (--no-lichess)."


class DemoApp:
    """Owns the stage, the engines and whichever source is feeding the stage."""

    def __init__(self, use_lichess: bool = True, lichess_url: str | None = None):
        self.use_lichess = use_lichess
        self.lichess_url = lichess_url or config.LICHESS_URL
        self.stage: Stage | None = None
        self.lichess: LichessSource | None = None
        self._token: str | None = None
        self._lichess_task: asyncio.Task | None = None
        self._replay_task: asyncio.Task | None = None
        self._engines: list[StockfishEngine] = []

    async def start(self):
        model = load_model()
        self._engines = [StockfishEngine(), StockfishEngine()]
        self.stage = Stage(model, self._engines[0], self._engines[1])
        self.stage.on_game_start = self._game_starting
        log.info("Model: %s | Engine: %s", model.info.get("label"), self._engines[0].name)
        if self.use_lichess:
            await self._start_lichess(read_token())

    async def stop(self):
        for task in (self._lichess_task, self._replay_task):
            if task is not None:
                task.cancel()
        if self.lichess is not None:
            await self.lichess.close()
        if self.stage is not None and self.stage.session is not None:
            self.stage.session.close()   # also saves a live game that was in progress
        for engine in self._engines:
            engine.close()

    async def _start_lichess(self, token: str | None):
        if self._lichess_task is not None:
            self._lichess_task.cancel()
        if self.lichess is not None:
            await self.lichess.close()
        self._token = token
        self.lichess = LichessSource(self.stage, token, self.lichess_url)
        if token:
            self.stage.set_connection("connecting", None, "Connecting to Lichess")
            self._lichess_task = asyncio.create_task(self.lichess.run())
        else:
            self.stage.set_connection("no-token", None, "No Lichess token saved yet")

    async def set_token(self, token: str) -> str:
        """Check the token with Lichess, save it for next time and start watching the account."""
        client = LichessClient(token, self.lichess_url)
        try:
            account = await client.account()
        finally:
            await client.close()
        save_token(token)
        if token != self._token:   # saving the token already in use must not disturb a live game
            await self._start_lichess(token)
        return account.get("username", "")

    async def forget_token(self):
        if config.TOKEN_FILE.exists():
            config.TOKEN_FILE.unlink()
        await self._start_lichess(None)

    def _game_starting(self, info):
        if info.source != "replay":
            self._cancel_replay()   # a live game takes the stage: the replay must not keep feeding it

    def follow(self, game_id: str):
        self._cancel_replay()
        self.lichess.follow(game_id)

    def replay(self, path: Path, speed: float):
        self._cancel_replay()
        if self.lichess is not None:
            self.lichess.unfollow(dismiss=True)
        self._replay_task = asyncio.create_task(ReplaySource(self.stage, path, speed).run())

    def clear(self):
        """Empty the stage. A Lichess game still running can be picked up again by its link."""
        self._cancel_replay()
        if self.lichess is not None:
            self.lichess.unfollow(dismiss=True)
        self.stage.clear()

    def _cancel_replay(self):
        if self._replay_task is not None:
            self._replay_task.cancel()
            self._replay_task = None


def read_token() -> str | None:
    token = os.environ.get("LICHESS_TOKEN")
    if not token and config.TOKEN_FILE.exists():
        token = config.TOKEN_FILE.read_text(encoding="utf-8")
    token = (token or "").strip()
    return token or None


def save_token(token: str):
    config.LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    config.TOKEN_FILE.write_text(token.strip() + "\n", encoding="utf-8")
    config.TOKEN_FILE.chmod(0o600)


def replay_files() -> dict[str, Path]:
    """Recorded live games (newest first) and the sample games shipped with the demo."""
    files = {}
    if config.RECORDINGS_DIR.exists():
        for path in sorted(config.RECORDINGS_DIR.glob("*.pgn"), reverse=True):
            files[f"recording: {path.stem}"] = path
    for path in sorted(config.SAMPLE_GAMES_DIR.glob("*.pgn")):
        files[f"sample: {path.stem}"] = path
    return files


class TokenBody(BaseModel):
    token: str


class FollowBody(BaseModel):
    game: str


class ReplayBody(BaseModel):
    name: str
    speed: float = 1.0


class ShownName(BaseModel):
    player: str     # the Lichess name
    shown: str      # the name to show instead


class NamesBody(BaseModel):
    names: list[ShownName] = []


def create_app(demo: DemoApp | None = None, announce: str | None = None) -> FastAPI:
    demo = demo or DemoApp()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await demo.start()
        if announce:
            print(f"\n  Dashboard: {announce}\n", flush=True)
        yield
        await demo.stop()

    app = FastAPI(title="Blunder probability demo", lifespan=lifespan)
    app.state.demo = demo
    no_cache = {"Cache-Control": "no-store"}

    @app.get("/")
    async def index():
        return FileResponse(config.STATIC_DIR / "index.html", headers=no_cache)

    @app.get("/events")
    async def events():
        async def stream():
            subscriber = demo.stage.subscribe()
            try:
                while True:
                    payload = await subscriber.next(HEARTBEAT_SECONDS)
                    yield f"data: {payload}\n\n" if payload else ": keep-alive\n\n"
            finally:
                demo.stage.unsubscribe(subscriber)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={**no_cache, "X-Accel-Buffering": "no"})

    @app.get("/api/state")
    async def state():
        return demo.stage.snapshot()

    @app.post("/api/token")
    async def set_token(body: TokenBody):
        if not demo.use_lichess:
            raise HTTPException(400, NO_LICHESS)
        token = body.token.strip()
        if not token:
            raise HTTPException(400, "Paste a Lichess API token.")
        try:
            username = await demo.set_token(token)
        except LichessError as error:
            raise HTTPException(400, str(error))
        except Exception:
            raise HTTPException(502, "Could not reach Lichess. Check the internet connection.")
        return {"username": username}

    @app.delete("/api/token")
    async def forget_token():
        if not demo.use_lichess:
            raise HTTPException(400, NO_LICHESS)
        await demo.forget_token()
        return {"ok": True}

    @app.post("/api/follow")
    async def follow(body: FollowBody):
        game_id = game_id_from_text(body.game)
        if game_id is None:
            raise HTTPException(400, "That is not a Lichess game link or game id.")
        if demo.lichess is None:
            raise HTTPException(400, NO_LICHESS)
        demo.follow(game_id)
        return {"gameId": game_id}

    @app.get("/api/replays")
    async def replays():
        return {"replays": list(replay_files())}

    @app.post("/api/replay")
    async def replay(body: ReplayBody):
        path = replay_files().get(body.name)
        if path is None:
            raise HTTPException(404, "No such recorded game.")
        speed = body.speed if math.isfinite(body.speed) else 1.0
        demo.replay(path, min(max(speed, 0.25), 50))
        return {"ok": True}

    @app.post("/api/stop")
    async def stop():
        demo.stage.stop_game()
        return {"ok": True}

    @app.post("/api/resume")
    async def resume():
        demo.stage.resume_game()
        return {"ok": True}

    @app.post("/api/clear")
    async def clear():
        demo.clear()
        return {"ok": True}

    @app.post("/api/names")
    async def names(body: NamesBody):
        demo.stage.set_display_names({item.player: item.shown for item in body.names})
        return {"ok": True}

    app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
    return app


def main():
    parser = argparse.ArgumentParser(description="Run the blunder probability dashboard.")
    parser.add_argument("--host", default=config.HOST)
    parser.add_argument("--port", type=int, default=config.PORT)
    parser.add_argument("--no-lichess", action="store_true", help="do not connect to Lichess (replays only)")
    parser.add_argument("--lichess-url", default=None, help="another Lichess server (used by the tests)")
    args = parser.parse_args()

    with socket.socket() as probe:   # fail clearly before starting engines if the port is taken
        if os.name != "nt":   # on Windows this option would let the probe share a port in use
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((args.host, args.port))
        except OSError:
            raise SystemExit(f"Port {args.port} is already in use. Is the dashboard already running? "
                             "Close that one, or choose another port with --port.")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    demo = DemoApp(use_lichess=not args.no_lichess, lichess_url=args.lichess_url)
    app = create_app(demo, announce=f"http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
