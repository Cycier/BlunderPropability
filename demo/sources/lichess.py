"""Follows a game on Lichess.

Real time: with a player's API token the Board API streams every move the moment it is played
(GET /api/board/game/stream/{id}). Lichess only allows that for rapid and slower games, and for
blitz games started by direct challenge, so the demo game must be a challenge between friends.

Fallback: any game can be read from the public stream (GET /api/stream/game/{id}) without a
token, but Lichess delays it by 3 moves to stop cheat bots. The stage shows a notice in that case.

New games are picked up automatically from the account's event stream (GET /api/stream/event).
Every stream is reopened when it drops; the stage shows "reconnecting" in the meantime.
"""
import asyncio
import json
import logging
import re
import time

import httpx

from ..config import LICHESS_URL, USER_AGENT
from ..session import LIVE_STATUSES, GameInfo, Player

log = logging.getLogger(__name__)

# Lichess sends an empty keep-alive line every few seconds on an open stream, so a silent stream
# is a dead one. Reopening a game stream is harmless: Lichess resends the whole game state.
EVENT_READ_TIMEOUT = 20
GAME_READ_TIMEOUT = 12
RETRY_SECONDS_MAX = 2         # pause between attempts to reopen a stream during a game
RATE_LIMIT_SECONDS = 60       # after a 429 Lichess asks clients to wait a full minute
# Answers that mean "you will not get the real-time stream for this game": not allowed for this
# game, the token cannot do it, or the game is not the token owner's. Anything else is retried.
NO_REAL_TIME_STATUSES = (400, 401, 403, 404)

DELAYED_NOTICE = ("Lichess does not give real-time access to this game. "
                  "Showing the public feed, which runs 3 moves behind.")
NOT_ANSWERING_NOTICE = "Lichess is not answering for this game. Trying again."
RATE_LIMIT_NOTICE = "Lichess is limiting requests. Trying again in a minute."
UNKNOWN_GAME_NOTICE = "Lichess does not know that game. Check the link."


class LichessError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class LichessClient:
    def __init__(self, token: str | None, base_url: str = LICHESS_URL):
        self.base_url = base_url
        headers = {"User-Agent": USER_AGENT}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.AsyncClient(base_url=base_url, headers=headers, timeout=httpx.Timeout(10.0))

    async def close(self):
        await self._http.aclose()

    async def account(self) -> dict:
        response = await self._http.get("/api/account")
        if response.status_code in (401, 403):
            raise LichessError("Lichess rejected the token", response.status_code)
        if response.status_code >= 400:
            raise LichessError(f"Lichess answered {response.status_code}", response.status_code)
        return response.json()

    async def game_export(self, game_id: str) -> dict:
        response = await self._http.get(
            f"/game/export/{game_id}",
            params={"moves": "false", "clocks": "false", "evals": "false", "opening": "false"},
            headers={"Accept": "application/json"},
        )
        if response.status_code >= 400:
            raise LichessError(f"Lichess answered {response.status_code}", response.status_code)
        return response.json()

    async def stream(self, path: str, read_timeout: float):
        """Yield one dict per ND-JSON line; None for keep-alive lines and anything that is not an object."""
        timeout = httpx.Timeout(10.0, read=read_timeout)
        async with self._http.stream("GET", path, headers={"Accept": "application/x-ndjson"},
                                     timeout=timeout) as response:
            if response.status_code >= 400:
                body = (await response.aread()).decode(errors="replace")[:200]
                raise LichessError(f"{response.status_code} {body}".strip(), response.status_code)
            async for line in response.aiter_lines():
                line = line.strip()
                if not line:
                    yield None
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    log.warning("Ignored a line from Lichess that is not JSON")
                    continue
                yield data if isinstance(data, dict) else None


def game_id_from_text(text: str) -> str | None:
    """Accept a game id or any Lichess game URL (lichess.org/abcdefgh, .../abcdefgh/black, 12-char ids)."""
    text = text.strip()
    match = re.search(r"lichess\.org/([A-Za-z0-9]{8})", text) or re.fullmatch(r"([A-Za-z0-9]{8})[A-Za-z0-9]{0,4}", text)
    return match.group(1) if match else None


def _is_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


class LichessSource:
    def __init__(self, stage, token: str | None, base_url: str = LICHESS_URL):
        self.stage = stage
        self.has_token = bool(token)
        self.client = LichessClient(token, base_url)
        self.username: str | None = None
        self._follow_task: asyncio.Task | None = None
        self._following: str | None = None
        self._dismissed: str | None = None   # a game the presenter took off the stage

    async def close(self):
        self.unfollow()
        await self.client.close()

    # ---- the account's event stream --------------------------------------------------------

    async def run(self):
        """Watch the token owner's events and follow every game they start. Reconnects forever."""
        delay = 1
        while True:
            try:
                account = await self.client.account()
                self.username = account.get("username")
                self.stage.set_connection("connected", self.username, "Waiting for a game to start")
                async for event in self.client.stream("/api/stream/event", EVENT_READ_TIMEOUT):
                    delay = 1
                    if event is not None and event.get("type") == "gameStart":
                        try:
                            self._game_started(_is_dict(event.get("game")))
                        except Exception:
                            log.exception("Could not handle a gameStart event")
                self.stage.set_connection("reconnecting", self.username, "Reconnecting to Lichess")
            except asyncio.CancelledError:
                raise
            except LichessError as error:
                if error.status in (401, 403):
                    self.stage.set_connection("error", None, "Lichess rejected the token. Enter a new one.")
                    return
                if error.status == 429:
                    delay = 60   # rate limited: Lichess asks for a full minute
                log.warning("Event stream: %s", error)
                self.stage.set_connection("reconnecting", self.username, "Reconnecting to Lichess")
            except httpx.HTTPError as error:
                log.warning("Event stream interrupted (%s)", type(error).__name__)
                self.stage.set_connection("reconnecting", self.username, "No connection to Lichess. Trying again")
            except Exception:
                log.exception("Unexpected error while watching Lichess; reconnecting")
                self.stage.set_connection("reconnecting", self.username, "Reconnecting to Lichess")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15)

    def _game_started(self, game: dict):
        game_id = game.get("gameId") or game.get("id")
        if not isinstance(game_id, str) or not game_id:
            return
        if _is_dict(game.get("variant")).get("key", "standard") != "standard":
            self.stage.set_notice("A chess variant was started on Lichess; the model only covers standard chess.")
            return
        if game.get("speed") == "correspondence":
            return
        if game_id == self._following and self._follow_task is not None and not self._follow_task.done():
            return
        if game_id == self._dismissed:
            return   # Lichess announces running games again on every reconnect; this one was cleared
        compatible = _is_dict(game.get("compat")).get("board", True)
        self.follow(game_id, try_board=bool(compatible))

    # ---- following one game ----------------------------------------------------------------

    def follow(self, game_id: str, try_board: bool = True):
        """Switch the stage to this game."""
        if self._follow_task is not None and not self._follow_task.done():
            self._follow_task.cancel()
        self._following = game_id
        self._dismissed = None
        self._follow_task = asyncio.create_task(self._follow(game_id, try_board))

    def unfollow(self, dismiss: bool = False):
        """Stop following. A game still on stage is marked as no longer updated.

        dismiss=True (the presenter cleared the stage or started a replay) also keeps the game
        from coming back by itself; following it by link brings it back.
        """
        if dismiss and self._following is not None:
            self._dismissed = self._following
        if self._follow_task is not None and not self._follow_task.done():
            self._follow_task.cancel()
            session = self.stage.session
            if (session is not None and session.info.game_id == self._following
                    and not session.over and not session.stopped):
                self.stage.set_feed("lost")
        self._follow_task = None
        self._following = None

    async def _follow(self, game_id: str, try_board: bool):
        try:
            if try_board and self.has_token:
                try:
                    await self._follow_board(game_id)
                    return
                except LichessError as error:
                    log.warning("No real-time stream for %s (%s); using the public feed", game_id, error)
            await self._follow_public(game_id)
        except asyncio.CancelledError:
            raise
        except LichessError as error:
            log.warning("Following %s ended: %s", game_id, error)
            self.stage.set_notice(UNKNOWN_GAME_NOTICE if error.status == 404 else NOT_ANSWERING_NOTICE)
        except Exception:
            log.exception("Following game %s failed", game_id)
            self.stage.set_notice(NOT_ANSWERING_NOTICE)

    def _dropped(self, session):
        if session is not None and not session.source_finished:
            self.stage.set_feed("reconnecting")

    async def _follow_board(self, game_id: str):
        """The real-time stream. Raises LichessError only if Lichess will not give it for this game;
        temporary trouble (no network, 5xx, rate limiting) is retried for as long as it lasts."""
        session = None
        failures = 0
        keep_alives = 0
        opened = time.monotonic()
        while True:
            pause = None
            try:
                async for event in self.client.stream(f"/api/board/game/stream/{game_id}", GAME_READ_TIMEOUT):
                    failures = 0
                    if session is not None:
                        self.stage.set_feed("ok")
                    if event is None:
                        keep_alives += 1
                        continue
                    if event.get("type") == "gameFull":
                        if session is None:
                            session = (self.stage.live_session(game_id, "lichess")
                                       or self.stage.start_game(self._info_from_game_full(event)))
                            self.stage.set_feed("ok")
                            self.stage.set_notice(None)
                        # gameFull is sent on connecting, at any moment: the clock of the side to
                        # move has been running. gameState is sent when a move is played.
                        self._apply_state(session, _is_dict(event.get("state")), clocks_exact=False)
                    elif event.get("type") == "gameState" and session is not None:
                        self._apply_state(session, event, clocks_exact=True)
                if session is not None and session.source_finished:
                    log.info("Game stream for %s closed after %.0f s (%d keep-alive lines)",
                             game_id, time.monotonic() - opened, keep_alives)
                    return
            except LichessError as error:
                if session is None and error.status in NO_REAL_TIME_STATUSES:
                    raise
                log.warning("Game stream error for %s: %s", game_id, error)
                if error.status == 429:
                    pause = RATE_LIMIT_SECONDS
                    self.stage.set_notice(RATE_LIMIT_NOTICE)
            except httpx.HTTPError as error:
                log.warning("Game stream interrupted (%s); reconnecting", type(error).__name__)
            self._dropped(session)
            failures += 1
            if session is None and failures >= 2 and pause is None:
                self.stage.set_notice(NOT_ANSWERING_NOTICE)
            await asyncio.sleep(pause or (0.2 if failures == 1 else min(failures, RETRY_SECONDS_MAX)))

    def _apply_state(self, session, state: dict, clocks_exact: bool):
        moves = state.get("moves")
        session.apply_state(moves.split() if isinstance(moves, str) else [], state.get("wtime"),
                            state.get("btime"), state.get("status", "started"), state.get("winner"),
                            clocks_exact=clocks_exact)

    def _info_from_game_full(self, event: dict) -> GameInfo:
        clock = _is_dict(event.get("clock"))
        if not clock:
            raise LichessError("this game has no clock", 400)
        time_control = f"{int(clock.get('initial', 0)) // 1000}+{int(clock.get('increment', 0)) // 1000}"
        return GameInfo(
            game_id=event["id"],
            white=_board_player(_is_dict(event.get("white")), "White"),
            black=_board_player(_is_dict(event.get("black")), "Black"),
            time_control=time_control,
            source="lichess",
            url=f"{self.client.base_url}/{event['id']}",
        )

    async def _follow_public(self, game_id: str):
        """The delayed public feed: a game description, one line per position, a final description.

        Reopening it replays the game from the first position, which the session treats as moves
        it already knows, so a dropped connection costs nothing but time.
        """
        export = None
        session = None
        failures = 0
        while True:
            try:
                if export is None:
                    try:
                        export = await self.client.game_export(game_id)
                    except LichessError as error:
                        if error.status == 404:
                            raise
                        export = {}
                description: dict = {}
                moves: list[str] = []
                final = None   # (status, winner) once a description reports the game as over
                async for line in self.client.stream(f"/api/stream/game/{game_id}", GAME_READ_TIMEOUT):
                    failures = 0
                    if session is not None:
                        self.stage.set_feed("ok")
                    if line is None:
                        continue
                    if "id" in line:   # only the game descriptions carry an id; position lines never do
                        description = description or line
                        status = _is_dict(line.get("status")).get("name")
                        if status and status not in LIVE_STATUSES:
                            final = (status, line.get("winner"))   # applied after the last position
                        continue
                    if "fen" not in line:
                        continue
                    if session is None:
                        session = self.stage.live_session(game_id, "lichess-delayed")
                        if session is None:
                            session = self.stage.start_game(
                                self._info_from_public(game_id, description, export or {}, line))
                        self.stage.set_feed("ok")
                        self.stage.set_notice(DELAYED_NOTICE)
                    if isinstance(line.get("lm"), str):
                        moves.append(line["lm"])
                    if len(moves) < len(session.moves):
                        continue   # a reopened feed replays the game from the start: skip what is known
                    white_ms = line["wc"] * 1000 if isinstance(line.get("wc"), (int, float)) else None
                    black_ms = line["bc"] * 1000 if isinstance(line.get("bc"), (int, float)) else None
                    session.apply_state(list(moves), white_ms, black_ms)
                if session is not None and final is not None:
                    session.finish(*final)
                if session is not None and session.source_finished:
                    return
            except LichessError as error:
                if error.status == 404:
                    raise
                log.warning("Public feed error for %s: %s", game_id, error)
            except httpx.HTTPError as error:
                log.warning("Public feed interrupted (%s); reconnecting", type(error).__name__)
            self._dropped(session)
            if session is None:
                self.stage.set_notice(NOT_ANSWERING_NOTICE)
            failures += 1
            await asyncio.sleep(0.3 if failures == 1 else min(failures, RETRY_SECONDS_MAX))

    def _info_from_public(self, game_id: str, description: dict, export: dict, first_position: dict) -> GameInfo:
        clock = _is_dict(export.get("clock"))
        initial = clock.get("initial")
        if not isinstance(initial, (int, float)):
            initial = first_position.get("wc") or 0   # the first line carries the starting clocks
        players = _is_dict(description.get("players")) or _is_dict(export.get("players"))
        return GameInfo(
            game_id=game_id,
            white=_public_player(_is_dict(players.get("white")), "White"),
            black=_public_player(_is_dict(players.get("black")), "Black"),
            time_control=f"{int(initial)}+{int(clock.get('increment') or 0)}",
            source="lichess-delayed",
            url=f"{self.client.base_url}/{game_id}",
        )


def _rating(value):
    return int(value) if isinstance(value, (int, float)) else None


def _board_player(data: dict, fallback: str) -> Player:
    if data.get("aiLevel") is not None:
        return Player(name=f"Lichess computer (level {data['aiLevel']})")
    return Player(name=str(data.get("name") or data.get("id") or fallback), rating=_rating(data.get("rating")),
                  provisional=bool(data.get("provisional")), title=data.get("title"))


def _public_player(data: dict, fallback: str) -> Player:
    if data.get("aiLevel") is not None:
        return Player(name=f"Lichess computer (level {data['aiLevel']})")
    user = _is_dict(data.get("user"))
    return Player(name=str(user.get("name") or user.get("id") or fallback), rating=_rating(data.get("rating")),
                  provisional=bool(data.get("provisional")), title=user.get("title"))
