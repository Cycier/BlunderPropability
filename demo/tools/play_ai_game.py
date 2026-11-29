"""Play a casual game against Lichess's computer through the Board API, with random legal moves.

This exercises the dashboard's real-time Lichess path with a single account: start the dashboard,
run this, and the game appears on the stage. Moves are chosen at random (no engine is consulted),
the game is unrated, and it is resigned after --max-plies.

    python -m demo.tools.play_ai_game --max-plies 40

It uses the token saved by the dashboard (demo/local/lichess_token) or LICHESS_TOKEN, reads the
position from the running dashboard, and at the end reports how long the dashboard took to show
each of its moves.
"""
import argparse
import asyncio
import random
import time

import chess
import httpx

from .. import config
from ..server import read_token


async def play(args):
    token = read_token()
    if not token:
        raise SystemExit("No Lichess token. Save one in the dashboard's setup panel or set LICHESS_TOKEN.")
    headers = {"Authorization": f"Bearer {token}", "User-Agent": config.USER_AGENT}
    rng = random.Random(args.seed)
    sent_at = {}       # ply -> epoch seconds at which Lichess accepted our move

    async with httpx.AsyncClient(base_url=config.LICHESS_URL, headers=headers,
                                 timeout=httpx.Timeout(15.0, read=60.0)) as client:
        response = await client.post("/api/challenge/ai", data={
            "level": args.level, "clock.limit": args.limit, "clock.increment": 0,
            "color": args.color, "variant": "standard"})
        if response.status_code >= 400:
            raise SystemExit(f"Lichess refused the game: {response.status_code} {response.text[:200]}")
        game_id = response.json()["id"]
        print(f"Game started: {config.LICHESS_URL}/{game_id}", flush=True)

        # Lichess keeps one Board API stream per game and account, and the dashboard needs it.
        # So this script reads the position from the dashboard instead of opening its own stream;
        # if the dashboard ever misses a move, the script stalls and the test fails visibly.
        my_color = None
        final_status = None
        handled_ply = -1
        waited = 0.0
        async with httpx.AsyncClient(timeout=5) as local:
            while True:
                await asyncio.sleep(0.15)
                game = (await local.get(f"{args.dashboard}/api/state")).json().get("game") or {}
                if game.get("id") != game_id:
                    waited += 0.15
                    if waited > 30:
                        raise SystemExit("The dashboard did not pick up the game within 30 seconds.")
                    continue
                if my_color is None:
                    my_color = "black" if game["white"]["name"].startswith("Lichess computer") else "white"
                if game["over"]:
                    final_status = game["status"]
                    break
                if game["turn"] != my_color or game["ply"] == handled_ply:
                    continue
                handled_ply = game["ply"]
                if game["ply"] >= args.max_plies:
                    await client.post(f"/api/board/game/{game_id}/resign")
                    continue

                await asyncio.sleep(rng.uniform(args.min_think, args.max_think))
                move = rng.choice(list(chess.Board(game["fen"]).legal_moves))
                answer = await client.post(f"/api/board/game/{game_id}/move/{move.uci()}")
                if answer.status_code >= 400:
                    print(f"move {move.uci()} refused: {answer.status_code} {answer.text[:120]}", flush=True)
                    handled_ply = -1
                    continue
                sent_at[game["ply"] + 1] = time.time()
                print(f"ply {game['ply'] + 1:3d}: played {move.uci()}", flush=True)

        print(f"Game over: {final_status} ({len(sent_at)} moves played by this script)", flush=True)

    await asyncio.sleep(3)   # let the last verdicts and the summary arrive
    async with httpx.AsyncClient(timeout=10) as local:
        state = (await local.get(f"{args.dashboard}/api/state")).json()
    game = state.get("game") or {}
    print(f"\nDashboard shows game {game.get('id')} ({game.get('source')}), status {game.get('status')}, "
          f"{game.get('ply')} moves, {len(game.get('predictions', []))} predictions")
    if game.get("id") != game_id:
        print("The dashboard did not follow this game.")
        return
    arrival, ready = [], []
    for prediction in game["predictions"]:
        played_ply = prediction["ply"] - 1       # the move that produced this position
        if played_ply in sent_at:
            arrival.append(prediction["receivedAt"] / 1000 - sent_at[played_ply])
            ready.append(prediction["computedAt"] / 1000 - sent_at[played_ply])
    if arrival:
        arrival.sort()
        ready.sort()
        middle = len(arrival) // 2
        print(f"Delay from 'Lichess accepted our move' to 'dashboard received it': "
              f"median {arrival[middle] * 1000:.0f} ms, worst {arrival[-1] * 1000:.0f} ms ({len(arrival)} moves)")
        print(f"Delay until the new blunder probability was on screen: "
              f"median {ready[middle] * 1000:.0f} ms, worst {ready[-1] * 1000:.0f} ms")
    summary = game.get("summary")
    if summary:
        print(f"Summary: {summary['blunders']} blunders in {summary['moves']} judged moves; "
              f"model expected {summary['expectedBlunders']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--level", type=int, default=1, help="Lichess computer level 1-8")
    parser.add_argument("--limit", type=int, default=180, help="clock in seconds (180 = 3+0)")
    parser.add_argument("--color", default="white", choices=["white", "black", "random"])
    parser.add_argument("--max-plies", type=int, default=40, help="resign after this many plies")
    parser.add_argument("--min-think", type=float, default=0.4)
    parser.add_argument("--max-think", type=float, default=2.5)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--dashboard", default=f"http://{config.HOST}:{config.PORT}",
                        help="URL of the running dashboard")
    asyncio.run(play(parser.parse_args()))


if __name__ == "__main__":
    main()
