"""Build a small labelled dataset for the stand-in model, using the team's own code.

Step 1 samples rated 1+0, 5+0 and 10+0 games from the same Lichess archive the team used, with
the team's filters (PullLichessData.usable_headers / check_game). Step 2 runs the team's
Complexity.process_pgn on them, one Stockfish 19 process per worker, which produces raw position
CSVs in exactly the team's format. demo/standin/train.py then cleans them and fits the model.

    python -m demo.standin.build_dataset --games-per-control 800 --workers 14

Everything is written to data/standin/, which Git ignores. The run can be interrupted and
restarted: finished chunks are kept.
"""
import argparse
import contextlib
import io
import os
import time
from multiprocessing import Pool
from pathlib import Path

from ..config import PROJECT_DIR, stockfish_path

OUT_DIR = PROJECT_DIR / "data" / "standin"
CHUNK_GAMES = 20
EXTRA_SAMPLE_CONTROL = "180+0"   # a few public 3+0 games, saved as replay samples for the demo
SAMPLE_GAMES_WANTED = 6


def collect(games_per_control: int, skip_games: int, scan_limit: int) -> dict:
    """Take the first valid games of each time control from the archive stream."""
    import requests
    import zstandard

    from ..team_code import pull_lichess_data

    pull = pull_lichess_data()
    kept = {control: [] for control in pull.TIME_CONTROLS}
    samples_3plus0 = []
    seen_ids = set()
    scanned = 0
    started = time.time()

    response = requests.get(pull.SOURCE_URL, stream=True, timeout=(30, 120),
                            headers={"Accept-Encoding": "identity"})
    response.raise_for_status()
    try:
        with zstandard.ZstdDecompressor().stream_reader(response.raw, read_across_frames=True) as reader:
            with io.TextIOWrapper(reader, encoding="utf-8") as text:
                for pgn in pull.read_games(text):
                    scanned += 1
                    if scanned <= skip_games:
                        continue
                    headers = pull.read_headers(pgn)
                    control = headers.get("TimeControl")

                    if (control == EXTRA_SAMPLE_CONTROL and len(samples_3plus0) < SAMPLE_GAMES_WANTED
                            and _good_replay_sample(headers) and pull.check_game(pgn) is not None):
                        samples_3plus0.append(pgn)

                    if pull.usable_headers(headers) and len(kept[control]) < games_per_control:
                        game_id = headers["Site"].rstrip("/").split("/")[-1]
                        if game_id not in seen_ids and pull.check_game(pgn) is not None:
                            seen_ids.add(game_id)
                            kept[control].append(pgn)

                    if scanned % 5000 == 0:
                        counts = {c: len(g) for c, g in kept.items()}
                        print(f"scanned {scanned:,} games in {time.time() - started:.0f}s; kept {counts}", flush=True)
                    if all(len(games) >= games_per_control for games in kept.values()):
                        break
                    if scanned >= scan_limit:
                        print("Scan limit reached before every time control was full.", flush=True)
                        break
    finally:
        response.close()

    print(f"Collected {({c: len(g) for c, g in kept.items()})} after scanning {scanned:,} games.", flush=True)
    return {"kept": kept, "labels": pull.TIME_CONTROLS, "samples_3plus0": samples_3plus0}


def _good_replay_sample(headers: dict) -> bool:
    """A normal-length rated 3+0 game between two club-level players."""
    try:
        white, black = int(headers["WhiteElo"]), int(headers["BlackElo"])
    except (KeyError, ValueError):
        return False
    return (headers.get("Event", "").startswith("Rated ")
            and 1300 <= white <= 1800 and 1300 <= black <= 1800
            and headers.get("Termination") == "Normal"
            and headers.get("WhiteTitle") != "BOT" and headers.get("BlackTitle") != "BOT")


def write_chunks(collected: dict) -> list:
    """Write the games in small PGN files so workers share the load evenly."""
    chunk_dir = OUT_DIR / "chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunk_paths = []
    for control, games in collected["kept"].items():
        label = collected["labels"][control]
        for start in range(0, len(games), CHUNK_GAMES):
            path = chunk_dir / f"games_{label}_{start // CHUNK_GAMES:03d}.pgn"
            path.write_text("".join(game.strip() + "\n\n" for game in games[start:start + CHUNK_GAMES]),
                            encoding="utf-8")
            chunk_paths.append(path)

    if collected["samples_3plus0"]:
        sample_dir = OUT_DIR / "samples_3plus0"
        sample_dir.mkdir(parents=True, exist_ok=True)
        for index, game in enumerate(collected["samples_3plus0"], start=1):
            (sample_dir / f"lichess_3plus0_{index}.pgn").write_text(game.strip() + "\n", encoding="utf-8")
    return chunk_paths


def label_chunk(pgn_path_text: str) -> str:
    """Worker: run the team's process_pgn on one chunk with its own single-thread Stockfish."""
    import chess.engine

    from ..team_code import complexity

    pgn_path = Path(pgn_path_text)
    raw_dir = OUT_DIR / "raw"
    csv_path = raw_dir / (pgn_path.stem + ".csv")
    done_marker = raw_dir / (pgn_path.stem + ".done")
    if done_marker.exists():
        return pgn_path.name
    if csv_path.exists():
        csv_path.unlink()   # a partial file from an interrupted run

    with chess.engine.SimpleEngine.popen_uci(stockfish_path()) as engine:
        engine.configure({"Threads": complexity.THREADS, "Hash": complexity.HASH_MB, "SyzygyPath": ""})
        with open(os.devnull, "w") as devnull, contextlib.redirect_stdout(devnull):
            complexity.process_pgn(pgn_path, csv_path, engine)
    done_marker.touch()
    return pgn_path.name


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--games-per-control", type=int, default=800)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 4))
    parser.add_argument("--skip-games", type=int, default=0, help="archive games to skip before sampling")
    parser.add_argument("--scan-limit", type=int, default=400_000)
    args = parser.parse_args()

    (OUT_DIR / "raw").mkdir(parents=True, exist_ok=True)
    chunk_dir = OUT_DIR / "chunks"
    if chunk_dir.exists() and any(chunk_dir.glob("*.pgn")):
        chunk_paths = sorted(chunk_dir.glob("*.pgn"))
        print(f"Reusing {len(chunk_paths)} existing chunks in {chunk_dir}", flush=True)
    else:
        chunk_paths = write_chunks(collect(args.games_per_control, args.skip_games, args.scan_limit))

    started = time.time()
    print(f"Labelling {len(chunk_paths)} chunks with {args.workers} Stockfish workers...", flush=True)
    with Pool(args.workers) as pool:
        for finished, name in enumerate(pool.imap_unordered(label_chunk, [str(p) for p in chunk_paths]), start=1):
            if finished % 5 == 0 or finished == len(chunk_paths):
                elapsed = time.time() - started
                print(f"{finished}/{len(chunk_paths)} chunks done after {elapsed / 60:.1f} min", flush=True)
    print(f"Finished. Raw position CSVs are in {OUT_DIR / 'raw'}", flush=True)


if __name__ == "__main__":
    main()
