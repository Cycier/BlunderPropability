"""The stage: the one game currently shown, plus everything the browser needs to draw it.

Every change publishes a complete snapshot, so a browser that connects late or reconnects is
immediately up to date and there is no incremental state to get out of sync.
"""
import asyncio
import json
import logging
import time

from .recorder import save_recording
from .session import GameInfo, GameSession

log = logging.getLogger(__name__)

MIN_MOVES_TO_RECORD = 10   # shorter games (aborted, test clicks) are not worth replaying


class Subscriber:
    """Holds only the newest snapshot: a slow browser skips stale ones instead of falling behind."""

    def __init__(self):
        self._latest: str | None = None
        self._ready = asyncio.Event()

    def offer(self, payload: str):
        self._latest = payload
        self._ready.set()

    async def next(self, timeout: float) -> str | None:
        try:
            await asyncio.wait_for(self._ready.wait(), timeout)
        except asyncio.TimeoutError:
            return None
        self._ready.clear()
        return self._latest


class Stage:
    def __init__(self, model, predict_engine, verdict_engine, record_games: bool = True):
        self.model = model
        self.predict_engine = predict_engine
        self.verdict_engine = verdict_engine
        self.record_games = record_games

        self.session: GameSession | None = None
        self.connection = {"state": "no-token", "user": None, "message": "No Lichess token saved yet"}
        # "ok", "reconnecting" (the game's stream dropped and is being reopened) or "lost"
        self.feed = "ok"
        self.notice: str | None = None
        # Names typed by the presenter, keyed by the lower-case Lichess name so that they follow
        # the person when colours are assigned at random or swap in a rematch.
        self.display_names: dict[str, str] = {}

        self.on_game_start = lambda info: None   # told about every game that takes the stage

        self._subscribers: set[Subscriber] = set()
        self._sequence = 0

    # ---- game control ----------------------------------------------------------------------

    def start_game(self, info: GameInfo) -> GameSession:
        """Put a new game on stage, replacing whatever was there."""
        if self.session is not None:
            self.session.close()
        self.on_game_start(info)
        self.notice = None
        self.feed = "ok"
        self.session = GameSession(info, self.model, self.predict_engine, self.verdict_engine,
                                   on_change=self.publish, on_summary=self._save_game)
        self.session.start()
        log.info("On stage: %s vs %s (%s, %s)", info.white.name, info.black.name,
                 info.time_control, info.source)
        return self.session

    def live_session(self, game_id: str, source: str) -> GameSession | None:
        """The session already on stage for this game, if it can simply be continued."""
        session = self.session
        if (session is not None and session.info.game_id == game_id and session.info.source == source
                and not session.over):
            return session
        return None

    def clear(self):
        if self.session is not None:
            self.session.close()
        self.session = None
        self.notice = None
        self.feed = "ok"
        self.publish()

    def stop_game(self):
        if self.session is not None:
            self.session.stop()

    def resume_game(self):
        if self.session is not None:
            self.session.resume()

    def set_connection(self, state: str, user: str | None = None, message: str | None = None):
        self.connection = {"state": state, "user": user, "message": message}
        self.publish()

    def set_feed(self, state: str):
        if state != self.feed:
            if self.feed == "ok" and self.session is not None:
                self.session.freeze_clock()   # keep showing the time the audience last saw
            self.feed = state
            self.publish()

    def set_notice(self, text: str | None):
        if text != self.notice:
            self.notice = text
            self.publish()

    def set_display_names(self, names: dict[str, str]):
        self.display_names = {player.strip().lower(): shown.strip()
                              for player, shown in names.items() if player.strip() and shown.strip()}
        self.publish()

    def _save_game(self, session: GameSession):
        if (self.record_games and session.info.source != "replay"
                and len(session.moves) >= MIN_MOVES_TO_RECORD):
            path = save_recording(session)
            log.info("Game saved for replay: %s", path)

    # ---- snapshots -------------------------------------------------------------------------

    def _shown_names(self, session: GameSession) -> dict:
        return {color: self.display_names.get(player.name.lower())
                for color, player in (("white", session.info.white), ("black", session.info.black))}

    def snapshot(self) -> dict:
        game = None
        if self.session is not None:
            game = self.session.to_dict(self._shown_names(self.session))
            if self.feed != "ok" and not game["over"]:
                game["clock"]["running"] = None   # do not count down a clock we cannot see
        return {
            "seq": self._sequence,
            "serverTime": int(time.time() * 1000),
            "model": {
                "label": self.model.info.get("label", "Model"),
                "standIn": bool(self.model.info.get("stand_in")),
                "baseRate": self.model.base_rate,
                "description": self.model.info.get("description"),
            },
            "connection": self.connection,
            "feed": self.feed,
            "notice": self.notice,
            "game": game,
        }

    def publish(self):
        self._sequence += 1
        payload = json.dumps(self.snapshot())
        for subscriber in self._subscribers:
            subscriber.offer(payload)

    def subscribe(self) -> Subscriber:
        subscriber = Subscriber()
        subscriber.offer(json.dumps(self.snapshot()))
        self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: Subscriber):
        self._subscribers.discard(subscriber)
