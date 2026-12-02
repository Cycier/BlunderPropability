"""The game session: moves in, predictions, verdicts and a summary out (with fake engine and model)."""
import math

import chess
import chess.pgn
import pytest

from demo.session import GameInfo, GameSession, Player, display_time_control
from demo.sources.replay import ReplaySource, read_replay
from demo.stage import Stage

from .conftest import SAMPLES, FakeEngine, FakeModel, wait_until

SHORT_GAME = SAMPLES / "blitz_3plus0_short.pgn"      # 43 plies, ends in checkmate


def make_session(fake_model, fake_engine, time_control="180+0"):
    info = GameInfo("testgame", Player("Alice", 1500), Player("Bob", 1600), time_control, "lichess")
    return GameSession(info, fake_model, fake_engine, fake_engine)


def begin(session):
    """Start a session the way a source does for a game at move 1: workers, then the empty position."""
    session.start()
    session.apply_state([], 180000, 180000)


def game_steps():
    _info, steps, _status, _winner = read_replay(SHORT_GAME)
    return steps


def feed(session, steps, upto, start=0):
    """Deliver moves one message at a time, as a live stream does."""
    moves = [step[0] for step in steps]
    for count in range(start + 1, upto + 1):
        session.apply_state(moves[:count], steps[count - 1][1], steps[count - 1][2])


async def settle(session):
    await session._drain()


def same_row(a, b):
    return a.keys() == b.keys() and all(
        (math.isnan(a[k]) and math.isnan(b[k])) or a[k] == b[k] for k in a)


@pytest.mark.asyncio
async def test_a_replayed_game_gets_a_prediction_and_a_verdict_for_every_move(fake_model, fake_engine):
    stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
    await ReplaySource(stage, SHORT_GAME, speed=2000).run()
    session = stage.session
    await wait_until(lambda: session.summary is not None and len(session.verdicts) == 43)

    assert session.over and session.status == "mate" and session.winner == "white"
    assert sorted(session.predictions) == list(range(1, 44))     # no prediction after the mating move
    assert sorted(session.verdicts) == list(range(1, 44))
    snapshot = session.to_dict()
    assert [p["color"] for p in snapshot["predictions"][:4]] == ["white", "black", "white", "black"]
    assert snapshot["predictions"][0]["moveNumber"] == 1
    assert snapshot["predictions"][42]["moveNumber"] == 22
    assert snapshot["resultText"] == "Checkmate: Player A wins"
    assert snapshot["catchingUp"] == []

    summary = session.summary
    assert summary["moves"] == 43
    assert summary["blunders"] == sum(v["y"] for v in session.verdicts.values())
    assert summary["players"]["white"]["moves"] == 22 and summary["players"]["black"]["moves"] == 21
    assert summary["expectedBlunders"] == pytest.approx(sum(p["p"] for p in session.predictions.values()), abs=0.01)
    stage.clear()


@pytest.mark.asyncio
async def test_predictions_use_the_clock_known_before_the_move(fake_model, fake_engine):
    session = make_session(fake_model, fake_engine)
    begin(session)
    session.apply_state(["e2e4"], 180000, 180000)
    session.apply_state(["e2e4", "e7e5"], 180000, 180000)
    session.apply_state(["e2e4", "e7e5", "g1f3"], 120000, 180000)      # White used a minute
    session.apply_state(["e2e4", "e7e5", "g1f3", "b8c6"], 120000, 178000)
    await settle(session)

    rows = fake_model.rows
    assert len(rows) == 5
    assert math.isnan(rows[0]["time_left_seconds"])     # no clock before move 1, as in training
    assert rows[2]["time_left_seconds"] == 180          # White's 2nd move: clock after their 1st
    assert rows[4]["time_left_seconds"] == 120          # White's 3rd move sees the minute gone
    assert rows[4]["last_move_seconds"] == 60
    assert rows[4]["opponent_time_left_seconds"] == 178
    assert rows[4]["time_left_fraction"] == pytest.approx(120 / 300)     # scored as a 5+0 game
    assert session.predictions[5]["p"] > session.predictions[3]["p"]
    session.close()


@pytest.mark.asyncio
async def test_verdicts_are_shown_as_they_arrive(fake_model, fake_engine):
    session = make_session(fake_model, fake_engine)
    begin(session)
    session.apply_state(["e2e4"], 180000, 180000)
    session.apply_state(["e2e4", "e7e5"], 180000, 180000)
    await settle(session)
    assert len(session.verdicts) == 2
    assert set(session.to_dict()["verdicts"]) == {"1", "2"}
    assert session.to_dict()["clock"]["running"] == "white"

    session.finish("resign", "black")
    await wait_until(lambda: session.summary is not None)
    snapshot = session.to_dict()
    assert set(snapshot["verdicts"]) == {"1", "2"}
    assert snapshot["over"] and snapshot["resultText"] == "Resignation: Bob wins"
    assert session.to_dict({"white": "Anna", "black": "Ben"})["resultText"] == "Resignation: Ben wins"
    assert snapshot["clock"]["running"] is None
    assert 3 in session.predictions and 3 not in session.verdicts    # the position nobody moved from
    assert session.summary["moves"] == 2
    session.close()


@pytest.mark.asyncio
async def test_joining_a_game_in_progress_waits_until_the_clock_history_is_complete():
    steps = game_steps()
    moves = [step[0] for step in steps]

    # Reference: a session that saw every move.
    full_model = FakeModel()
    full = make_session(full_model, FakeEngine())
    begin(full)
    feed(full, steps, 16)
    await settle(full)

    # The same game joined after 10 moves: one message with all ten.
    joined_model = FakeModel()
    joined = make_session(joined_model, FakeEngine())
    joined.start()
    joined.apply_state(moves[:10], steps[9][1], steps[9][2])
    await settle(joined)
    assert joined.to_dict()["ply"] == 10
    assert joined.to_dict()["catchingUp"] == ["black", "white"]
    assert joined.predictions == {}                       # nothing is guessed, not even for move 1

    feed(joined, steps, 16, start=10)
    await settle(joined)
    # Each side sits out its first move after the join; from then on everything is predicted.
    assert sorted(joined.predictions) == [13, 14, 15, 16, 17]
    assert joined.to_dict()["catchingUp"] == []
    for ply in (13, 14, 15, 16, 17):
        assert same_row(joined_model.rows[sorted(joined.predictions).index(ply)], full_model.rows[ply - 1]), ply
        assert joined.predictions[ply]["p"] == full.predictions[ply]["p"]
    assert sorted(joined.verdicts) == [13, 14, 15, 16]
    full.close()
    joined.close()


@pytest.mark.asyncio
async def test_a_clock_read_while_a_player_was_thinking_is_never_used_for_a_prediction():
    steps = game_steps()
    moves = [step[0] for step in steps]

    full_model = FakeModel()
    full = make_session(full_model, FakeEngine())
    begin(full)
    feed(full, steps, 20)
    await settle(full)

    # Lichess's gameFull on (re)connecting: 12 moves played, White has been thinking for 7 seconds,
    # so White's clock in the message is 7 s lower than it was when Black's move was played.
    joined_model = FakeModel()
    joined = make_session(joined_model, FakeEngine())
    joined.start()
    joined.apply_state(moves[:12], steps[11][1] - 7000, steps[11][2], clocks_exact=False)
    feed(joined, steps, 20, start=12)
    await settle(joined)

    # White sits out two moves (13 and 15), Black one (14); every prediction made matches the
    # uninterrupted run, so the 7 seconds never reached the model.
    assert sorted(joined.predictions) == [16, 17, 18, 19, 20, 21]
    for ply in sorted(joined.predictions):
        assert same_row(joined_model.rows[sorted(joined.predictions).index(ply)], full_model.rows[ply - 1]), ply
    assert joined.move_clocks[10] is None and joined.move_clocks[11] == full.move_clocks[11]
    assert joined.to_dict()["catchingUp"] == []
    full.close()
    joined.close()


@pytest.mark.asyncio
async def test_a_takeback_delivered_together_with_new_moves_does_not_invent_a_move_time(fake_model, fake_engine):
    steps = game_steps()
    moves = [step[0] for step in steps]
    session = make_session(fake_model, fake_engine)
    begin(session)
    feed(session, steps, 9)
    # After a reconnect the list shows: the last move taken back and two other moves played.
    changed = moves[:8] + ["a2a3", "a7a6"]
    session.apply_state(changed, steps[9][1] - 3000, steps[9][2] - 2000)
    await settle(session)

    assert session.to_dict()["ply"] == 10 and session.sans[-2:] == ["a3", "a6"]
    assert session.live.last_spent == {chess.WHITE: None, chess.BLACK: None}     # unknown, not zero
    assert session.to_dict()["catchingUp"] == ["black", "white"]
    assert max(session.predictions) == 9                                        # nothing predicted in the hole
    session.close()


@pytest.mark.asyncio
async def test_a_message_without_clocks_makes_the_side_sit_out(fake_model, fake_engine):
    steps = game_steps()
    moves = [step[0] for step in steps]
    session = make_session(fake_model, fake_engine)
    begin(session)
    feed(session, steps, 8)
    session.apply_state(moves[:9], None, None)            # White's 5th move arrives without clocks
    await settle(session)
    assert session.to_dict()["catchingUp"] == ["white"]
    feed(session, steps, 14, start=9)
    await settle(session)
    assert session.to_dict()["catchingUp"] == []
    assert 11 not in session.predictions and 13 not in session.predictions and 15 in session.predictions
    assert not any(math.isnan(row["time_left_seconds"]) for row in fake_model.rows[2:])
    session.close()


@pytest.mark.asyncio
async def test_two_moves_in_one_message_lose_nothing():
    steps = game_steps()
    moves = [step[0] for step in steps]

    full_model = FakeModel()
    full = make_session(full_model, FakeEngine())
    begin(full)
    feed(full, steps, 20)
    await settle(full)

    # Moves 13 and 14 arrive together (a short connection gap). Both clocks in the message are
    # the players' clocks after those moves, so the time spent can be reconstructed exactly.
    gap_model = FakeModel()
    gap = make_session(gap_model, FakeEngine())
    begin(gap)
    feed(gap, steps, 12)
    gap.apply_state(moves[:14], steps[13][1], steps[13][2])
    feed(gap, steps, 20, start=14)
    await settle(gap)

    assert gap.to_dict()["catchingUp"] == []
    assert sorted(gap.predictions) == [ply for ply in range(1, 22) if ply != 14]   # 14 was never on screen
    assert sorted(gap.verdicts) == [ply for ply in range(1, 21) if ply != 14]
    for ply in range(15, 22):
        assert same_row(gap_model.rows[sorted(gap.predictions).index(ply)], full_model.rows[ply - 1]), ply
    assert gap.move_clocks == full.move_clocks
    full.close()
    gap.close()


@pytest.mark.asyncio
async def test_a_takeback_rewinds_the_game(fake_model, fake_engine):
    session = make_session(fake_model, fake_engine)
    begin(session)
    session.apply_state(["e2e4"], 180000, 180000)
    session.apply_state(["e2e4", "e7e5"], 180000, 180000)
    session.apply_state(["e2e4", "e7e5", "g1f3"], 170000, 180000)
    await settle(session)
    assert sorted(session.predictions) == [1, 2, 3, 4]

    session.apply_state(["e2e4", "e7e5"], 170000, 180000)                 # White takes Nf3 back
    await settle(session)
    assert session.to_dict()["ply"] == 2 and session.live.board.turn == chess.WHITE
    assert sorted(session.predictions) == [1, 2, 3]
    assert sorted(session.verdicts) == [1, 2]
    assert session.live.clocks[chess.WHITE] == 170                        # the clock in the message counts

    session.apply_state(["e2e4", "e7e5", "f1c4"], 165000, 180000)         # and plays Bc4 instead
    await settle(session)
    assert session.sans == ["e4", "e5", "Bc4"]
    assert sorted(session.predictions) == [1, 2, 3, 4]
    assert sorted(session.verdicts) == [1, 2, 3]
    assert session.live.last_spent[chess.WHITE] == 5
    session.close()


@pytest.mark.asyncio
async def test_stopping_shows_a_summary_and_resuming_catches_up(fake_model, fake_engine):
    steps = game_steps()
    moves = [step[0] for step in steps]
    session = make_session(fake_model, fake_engine)
    begin(session)
    feed(session, steps, 6)
    session.stop()
    feed(session, steps, 9, start=6)                                     # played while stopped
    await wait_until(lambda: session.summary is not None)

    snapshot = session.to_dict()
    assert snapshot["ply"] == 6 and snapshot["stopped"] and not snapshot["over"]
    assert snapshot["resultText"] == "Demo stopped" and snapshot["clock"]["running"] is None
    assert session.summary["moves"] == 6

    session.resume()
    await settle(session)
    snapshot = session.to_dict()
    assert snapshot["ply"] == 9 and not snapshot["stopped"] and snapshot["summary"] is None
    assert snapshot["resultText"] is None and set(snapshot["verdicts"]) <= {str(n) for n in range(1, 10)}
    assert [m.uci() for m in session.moves] == moves[:9]

    feed(session, steps, 14, start=9)
    await settle(session)
    assert session.to_dict()["catchingUp"] == [] and 15 in session.predictions
    session.close()


@pytest.mark.asyncio
async def test_a_game_that_ends_while_stopped_is_shown_as_stopped_until_resumed(fake_model, fake_engine):
    session = make_session(fake_model, fake_engine)
    begin(session)
    session.apply_state(["e2e4"], 180000, 180000)
    session.stop()
    session.apply_state(["e2e4", "e7e5"], 180000, 180000)
    session.finish("resign", "white")
    assert not session.over and session.source_finished
    assert session.to_dict()["resultText"] == "Demo stopped" and session.to_dict()["ply"] == 1

    session.resume()
    await wait_until(lambda: session.summary is not None)
    assert session.over and session.to_dict()["ply"] == 2
    assert session.to_dict()["resultText"] == "Resignation: Alice wins"
    session.close()


@pytest.mark.asyncio
async def test_an_illegal_move_does_not_crash_the_session(fake_model, fake_engine):
    session = make_session(fake_model, fake_engine)
    begin(session)
    session.apply_state(["e2e4"], 180000, 180000)
    session.apply_state(["e2e4", "e2e4"], 180000, 180000)
    await settle(session)
    assert session.to_dict()["ply"] == 1
    session.close()


@pytest.mark.asyncio
async def test_castling_from_lichess_in_king_takes_rook_notation(fake_model, fake_engine):
    session = make_session(fake_model, fake_engine)
    begin(session)
    opening = ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5"]
    for count in range(1, 7):
        session.apply_state(opening[:count], 175000, 175000)
    session.apply_state(opening + ["e1h1"], 170000, 175000)
    session.apply_state(opening + ["e1h1", "g8f6"], 170000, 168000)       # must still count as an extension
    await settle(session)
    assert session.sans[-2:] == ["O-O", "Nf6"]
    assert session.to_dict()["ply"] == 8 and session.to_dict()["lastMove"] == "g8f6"
    assert sorted(session.predictions) == list(range(1, 10))
    session.close()


@pytest.mark.asyncio
async def test_a_repeated_message_changes_nothing(fake_model, fake_engine):
    # Lichess sends the same move list again for draw offers and similar events.
    session = make_session(fake_model, fake_engine)
    begin(session)
    session.apply_state(["e2e4"], 180000, 180000)
    session.apply_state(["e2e4"], 180000, 180000)
    session.apply_state(["e2e4"], 180000, 180000)
    await settle(session)
    assert sorted(session.predictions) == [1, 2] and len(fake_model.rows) == 2
    session.close()


def test_time_controls_are_shown_the_way_players_say_them():
    assert display_time_control("180+0") == "3+0"
    assert display_time_control("300+0") == "5+0"
    assert display_time_control("90+2") == "1.5+2"
    assert display_time_control("odd") == "odd"


def test_replay_reads_clocks_and_result():
    info, steps, status, winner = read_replay(SHORT_GAME)
    assert info.time_control == "180+0" and info.source == "replay"
    assert info.white.rating == 1548 and info.black.rating == 1499
    assert len(steps) == 43 and status == "mate" and winner == "white"
    assert steps[0][1:3] == (180000, 180000)
    assert steps[-1][1] == 98000        # White's clock after the mating move


def test_replay_of_a_recording_joined_part_way_keeps_unknown_clocks_unknown(tmp_path):
    with open(SHORT_GAME, encoding="utf-8") as handle:
        game = chess.pgn.read_game(handle)
    for index, node in enumerate(game.mainline()):
        if index < 9:
            node.comment = ""            # as recorded when the dashboard joined at move 10
    path = tmp_path / "joined.pgn"
    path.write_text(str(game) + "\n", encoding="utf-8")

    _info, steps, _status, _winner = read_replay(path)
    assert all(step[1] is None and step[2] is None for step in steps[2:8])
    assert steps[9][2] is not None and steps[9][1] is None     # Black's clock known, White's not yet
    assert steps[10][1] is not None and steps[10][2] is not None
    assert steps[10][3] == 1.5                                # no fake 20-second pause


@pytest.mark.asyncio
async def test_replaying_a_recording_joined_part_way_behaves_like_the_original_join(tmp_path, fake_model, fake_engine):
    with open(SHORT_GAME, encoding="utf-8") as handle:
        game = chess.pgn.read_game(handle)
    for index, node in enumerate(game.mainline()):
        if index < 8 or index == 8:      # joined at move 10: Black's clock known from ply 10, White's from 11
            node.comment = ""
    path = tmp_path / "joined.pgn"
    path.write_text(str(game) + "\n", encoding="utf-8")

    stage = Stage(fake_model, fake_engine, fake_engine, record_games=False)
    await ReplaySource(stage, path, speed=2000).run()
    session = stage.session
    await wait_until(lambda: session.summary is not None)
    await settle(session)
    assert len(session.moves) == 43 and session.status == "mate"
    assert 1 not in session.predictions and min(session.predictions) >= 12    # nothing before the join
    assert max(session.predictions) == 43
    assert not any(math.isnan(row["time_left_seconds"]) for row in fake_model.rows)
    stage.clear()
