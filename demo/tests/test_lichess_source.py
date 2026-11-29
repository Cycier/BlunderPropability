"""The Lichess source, run against a local server that speaks Lichess's documented stream formats."""
import asyncio

import httpx
import pytest

from demo.session import GameInfo, GameSession, Player
from demo.sources.lichess import DELAYED_NOTICE, LichessSource, game_id_from_text
from demo.sources.replay import read_replay
from demo.stage import Stage
from demo.tools.fake_lichess import FakeLichess

from .conftest import SAMPLES, FakeEngine, FakeModel, ServerThread, wait_until

SHORT_GAME = SAMPLES / "blitz_3plus0_short.pgn"      # 43 plies, White mates


async def uninterrupted_predictions():
    """What a session that saw every move of SHORT_GAME predicts, per ply."""
    _info, steps, _status, _winner = read_replay(SHORT_GAME)
    info = GameInfo("reference", Player("Player A", 1548), Player("Player B", 1499), "180+0", "lichess")
    session = GameSession(info, FakeModel(), FakeEngine(), FakeEngine())
    session.start()
    session.apply_state([], 180000, 180000)
    moves = [step[0] for step in steps]
    for count in range(1, len(steps) + 1):
        session.apply_state(moves[:count], steps[count - 1][1], steps[count - 1][2])
    await session._drain()
    session.close()
    return {ply: p["p"] for ply, p in session.predictions.items()}


async def follow_to_the_end(fake, fake_model, fake_engine, token="test-token", manual_game=None,
                            every_move_seen_live=True):
    with ServerThread(fake.app) as server:
        stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
        source = LichessSource(stage, token, server.url)
        task = asyncio.create_task(source.run()) if manual_game is None else None
        if manual_game is not None:
            source.follow(manual_game)
        try:
            await wait_until(lambda: stage.session is not None and stage.session.summary is not None, timeout=30)
            if every_move_seen_live:
                await wait_until(lambda: len(stage.session.verdicts) == 43, timeout=30)
        finally:
            if task is not None:
                task.cancel()
            await source.close()
        session = stage.session
        session.close()
        return stage, session


@pytest.mark.asyncio
async def test_the_real_time_stream_is_followed_from_first_move_to_mate(fake_model, fake_engine):
    fake = FakeLichess(SHORT_GAME, speed=300, start_delay=0.6)
    stage, session = await follow_to_the_end(fake, fake_model, fake_engine)

    assert stage.connection["state"] == "connected" and stage.connection["user"] == "Tester"
    assert session.info.source == "lichess" and stage.notice is None
    assert session.info.game_id == "fakeGame" and session.info.url.endswith("/fakeGame")
    assert (session.info.white.name, session.info.white.rating) == ("Player A", 1548)
    assert (session.info.black.name, session.info.black.rating) == ("Player B", 1499)
    assert session.info.time_control == "180+0" and session.live.scored_as == "300+0"
    assert len(session.moves) == 43 and session.status == "mate" and session.winner == "white"
    assert sorted(session.predictions) == list(range(1, 44))     # every move arrived on its own
    assert session.move_clocks[-1] == 98                         # White's clock after the mating move
    assert session.clock_ms == {"white": 98000, "black": 115000}


@pytest.mark.asyncio
async def test_a_dropped_game_stream_is_reconnected(fake_model, fake_engine):
    # The stream drops after 5 moves. On reconnecting, Lichess reports the clock of the side to
    # move as already reduced by 4 s of thinking, as the real server does.
    fake = FakeLichess(SHORT_GAME, speed=25, start_delay=0.6, drop_board_stream_after=5,
                       thinking_ms_in_game_full=4000)
    _stage, session = await follow_to_the_end(fake, fake_model, fake_engine, every_move_seen_live=False)
    assert fake._dropped_once and fake.board_stream_requests == 2
    assert len(session.moves) == 43 and session.status == "mate" and session.winner == "white"
    assert _stage.feed == "ok"

    # Predictions stop for the moves in the gap and come back; every one of them equals what an
    # uninterrupted session predicts, so neither the gap nor the 4 seconds reached the model.
    reference = await uninterrupted_predictions()
    predicted = sorted(session.predictions)
    assert predicted[:6] == [1, 2, 3, 4, 5, 6] and predicted[-1] == 43
    assert 30 <= len(predicted) < 43
    assert all(session.predictions[ply]["p"] == reference[ply] for ply in predicted)


@pytest.mark.asyncio
async def test_a_temporary_error_does_not_cost_the_real_time_stream(fake_model, fake_engine):
    # Lichess answers 503 twice before the stream opens: the demo must retry, not settle for the delayed feed.
    fake = FakeLichess(SHORT_GAME, speed=300, start_delay=2.0, fail_board_stream_times=2)
    stage, session = await follow_to_the_end(fake, fake_model, fake_engine, every_move_seen_live=False)
    assert fake.board_stream_requests >= 3
    assert session.info.source == "lichess" and stage.notice is None and stage.feed == "ok"
    assert len(session.moves) == 43 and session.status == "mate"


@pytest.mark.asyncio
async def test_a_longer_outage_at_the_start_still_ends_on_the_real_time_stream(fake_model, fake_engine):
    # Six errors in a row (about nine seconds): no settling for the delayed feed.
    fake = FakeLichess(SHORT_GAME, speed=4, start_delay=0.5, fail_board_stream_times=6)
    with ServerThread(fake.app) as server:
        stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
        source = LichessSource(stage, "test-token", server.url)
        task = asyncio.create_task(source.run())
        try:
            await wait_until(lambda: fake.board_stream_requests >= 3, timeout=20)
            assert stage.session is None and "not answering" in stage.notice    # the presenter is told
            await wait_until(lambda: stage.session is not None, timeout=30)
            assert stage.session.info.source == "lichess" and stage.notice is None
            assert fake.public_stream_requests == 0
        finally:
            task.cancel()
            await source.close()
        stage.session.close()


@pytest.mark.asyncio
async def test_a_dropped_public_feed_is_reopened(fake_model, fake_engine):
    fake = FakeLichess(SHORT_GAME, speed=25, start_delay=0.5, board_allowed=False, drop_public_stream_after=12)
    with ServerThread(fake.app) as server:
        stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
        source = LichessSource(stage, "test-token", server.url)
        task = asyncio.create_task(source.run())
        try:
            # Watch the stage through the reconnect: what was predicted must never disappear.
            peak = 0
            while stage.session is None or stage.session.summary is None:
                await asyncio.sleep(0.01)
                if stage.session is not None:
                    count = len(stage.session.predictions)
                    assert count >= peak, "the reconnect wiped predictions already on stage"
                    peak = count
        finally:
            task.cancel()
            await source.close()
        session = stage.session
        session.close()
    assert fake.public_stream_requests >= 2
    assert session.info.source == "lichess-delayed" and stage.feed == "ok"
    assert len(session.moves) == 43 and session.status == "mate" and session.winner == "white"
    assert sorted(session.predictions) == list(range(1, 44))


@pytest.mark.asyncio
async def test_a_finished_game_followed_by_link_shows_every_move_before_it_ends(fake_model, fake_engine):
    # For a game that is already over, the first line of the public feed already says so.
    fake = FakeLichess(SHORT_GAME, speed=2000, start_delay=0.0)
    with ServerThread(fake.app) as server:
        async with httpx.AsyncClient() as http:      # let the fake play the game to its end
            await http.get(f"{server.url}/game/export/fakeGame")
            await http.get(f"{server.url}/api/stream/game/fakeGame")
        assert fake.finished
        stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
        source = LichessSource(stage, None, server.url)
        source.follow("fakeGame")
        try:
            await wait_until(lambda: stage.session is not None and stage.session.summary is not None, timeout=20)
        finally:
            await source.close()
        session = stage.session
        session.close()
    assert len(session.moves) == 43 and session.status == "mate" and session.winner == "white"


@pytest.mark.asyncio
async def test_a_game_cleared_from_the_stage_does_not_come_back_by_itself(fake_model, fake_engine):
    # Lichess announces a running game again every time the event stream reconnects.
    fake = FakeLichess(SHORT_GAME, speed=3, start_delay=0.3, event_stream_seconds=1.0)
    with ServerThread(fake.app) as server:
        stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
        source = LichessSource(stage, "test-token", server.url)
        task = asyncio.create_task(source.run())
        try:
            await wait_until(lambda: stage.session is not None and len(stage.session.moves) >= 2, timeout=20)
            source.unfollow(dismiss=True)       # what "Clear the stage" and "Replay" do
            stage.clear()
            seen = fake.event_stream_requests
            await wait_until(lambda: fake.event_stream_requests >= seen + 2, timeout=20)   # two re-announcements
            assert stage.session is None

            source.follow("fakeGame")           # following by link brings it back
            await wait_until(lambda: stage.session is not None and len(stage.session.moves) >= 4, timeout=20)
            assert stage.session.info.source == "lichess"
        finally:
            task.cancel()
            await source.close()
        stage.session.close()


@pytest.mark.asyncio
async def test_an_unexpected_error_while_watching_lichess_is_survived(fake_model, fake_engine, monkeypatch):
    fake = FakeLichess(SHORT_GAME, speed=300, start_delay=1.5)
    with ServerThread(fake.app) as server:
        stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
        source = LichessSource(stage, "test-token", server.url)
        real_account = source.client.account
        calls = {"count": 0}

        async def flaky_account():
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("something nobody planned for")
            return await real_account()

        monkeypatch.setattr(source.client, "account", flaky_account)
        task = asyncio.create_task(source.run())
        try:
            await wait_until(lambda: stage.session is not None and stage.session.summary is not None, timeout=30)
        finally:
            task.cancel()
            await source.close()
        assert calls["count"] >= 2 and stage.connection["state"] == "connected"
        assert len(stage.session.moves) == 43
        stage.session.close()


@pytest.mark.asyncio
async def test_malformed_lines_in_the_event_stream_are_survived(fake_model, fake_engine):
    fake = FakeLichess(SHORT_GAME, speed=300, start_delay=0.6, noisy_event_stream=True)
    stage, session = await follow_to_the_end(fake, fake_model, fake_engine)
    assert stage.connection["state"] == "connected"
    assert session.info.source == "lichess" and len(session.moves) == 43


@pytest.mark.asyncio
async def test_following_the_game_already_on_stage_keeps_its_history(fake_model, fake_engine):
    fake = FakeLichess(SHORT_GAME, speed=40, start_delay=0.4)
    with ServerThread(fake.app) as server:
        stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
        source = LichessSource(stage, "test-token", server.url)
        task = asyncio.create_task(source.run())
        try:
            await wait_until(lambda: stage.session is not None and len(stage.session.moves) >= 8, timeout=20)
            first = stage.session
            source.follow("fakeGame")                       # the presenter pastes the link of the same game
            await wait_until(lambda: stage.session.summary is not None, timeout=30)
        finally:
            task.cancel()
            await source.close()
        assert stage.session is first                       # same session: the timeline was not lost
        assert len(first.moves) == 43 and 1 in first.predictions and 2 in first.predictions
        first.close()


@pytest.mark.asyncio
async def test_unfollowing_a_live_game_is_shown_on_stage(fake_model, fake_engine):
    fake = FakeLichess(SHORT_GAME, speed=10, start_delay=0.3)
    with ServerThread(fake.app) as server:
        stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
        source = LichessSource(stage, "test-token", server.url)
        task = asyncio.create_task(source.run())
        try:
            await wait_until(lambda: stage.session is not None and len(stage.session.moves) >= 3, timeout=20)
            assert stage.snapshot()["feed"] == "ok" and stage.snapshot()["game"]["clock"]["running"] is not None
            source.unfollow()
            snapshot = stage.snapshot()
            assert snapshot["feed"] == "lost" and snapshot["game"]["clock"]["running"] is None
        finally:
            task.cancel()
            await source.close()
        stage.session.close()


@pytest.mark.asyncio
async def test_a_game_lichess_marks_as_not_real_time_uses_the_delayed_public_feed(fake_model, fake_engine):
    fake = FakeLichess(SHORT_GAME, speed=300, start_delay=0.6, board_allowed=False)
    stage, session = await follow_to_the_end(fake, fake_model, fake_engine)

    assert session.info.source == "lichess-delayed" and stage.notice == DELAYED_NOTICE
    assert (session.info.white.name, session.info.white.rating) == ("Player A", 1548)
    assert session.info.time_control == "180+0"
    assert len(session.moves) == 43 and session.status == "mate" and session.winner == "white"
    assert session.move_clocks[-1] == 98


@pytest.mark.asyncio
async def test_a_refused_real_time_stream_falls_back_to_the_public_feed(fake_model, fake_engine):
    # Following by link tries the real-time stream first; Lichess answers 400 for this game.
    fake = FakeLichess(SHORT_GAME, speed=300, start_delay=0.3, board_allowed=False)
    stage, session = await follow_to_the_end(fake, fake_model, fake_engine, manual_game="fakeGame")
    assert session.info.source == "lichess-delayed" and stage.notice == DELAYED_NOTICE
    assert len(session.moves) == 43


@pytest.mark.asyncio
async def test_a_game_can_be_followed_without_any_token(fake_model, fake_engine):
    fake = FakeLichess(SHORT_GAME, speed=300, start_delay=0.3)
    _stage, session = await follow_to_the_end(fake, fake_model, fake_engine, token=None, manual_game="fakeGame")
    assert session.info.source == "lichess-delayed" and len(session.moves) == 43


@pytest.mark.asyncio
async def test_a_rejected_token_is_reported_and_not_retried(fake_model, fake_engine):
    fake = FakeLichess(SHORT_GAME, valid_token="the-right-one")
    with ServerThread(fake.app) as server:
        stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
        source = LichessSource(stage, "a-wrong-one", server.url)
        await asyncio.wait_for(source.run(), timeout=10)     # returns instead of retrying forever
        await source.close()
    assert stage.connection["state"] == "error" and "token" in stage.connection["message"]
    assert stage.session is None


def test_game_links_and_ids_are_recognised():
    assert game_id_from_text("https://lichess.org/abcdefgh") == "abcdefgh"
    assert game_id_from_text("https://lichess.org/abcdefgh/black") == "abcdefgh"
    assert game_id_from_text("https://lichess.org/abcdefghijkl") == "abcdefgh"     # a player's own link
    assert game_id_from_text("lichess.org/AbCd1234#12") == "AbCd1234"
    assert game_id_from_text(" abcdefgh ") == "abcdefgh"
    assert game_id_from_text("abcdefghijkl") == "abcdefgh"
    assert game_id_from_text("not a game") is None
    assert game_id_from_text("") is None
