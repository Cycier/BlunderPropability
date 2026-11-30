# Provides tools for reading and writing CSV files.
import csv
# Provides in-memory text and binary streams.
import io
# Provides reproducible random sampling.
import random
# Provides timing functions for progress reporting.
import time
# Provides convenient filesystem path handling.
from pathlib import Path

# Parses chess games stored in PGN format.
import chess.pgn
# Needed for downloading the remote Lichess archive.
import requests
# Decompresses the Zstandard archive.
import zstandard

# Selects the month of games to process.
MONTH = "2026-10"
# Sets the target number of games for each time control.
GAMES_PER_CONTROL = 30000   
# Limits how many games the pilot run scans.
MAX_GAMES = 1000000           # 10m took 20 Minutes, limit to 1 million, we only pick 90k here anyways
# Makes random sampling reproducible between runs.
SEED = 2026
# Sets the folder where output files will be saved.
PROJECT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_DIR / "data/90kGames"
# Uses a download unless a local archive path is provided.
LOCAL_ARCHIVE = None         # Or Path("lichess_db_standard_rated_2026-10.pgn.zst")

# Maps each accepted time control to a filename label.
TIME_CONTROLS = {"60+0": "1m", "300+0": "5m", "600+0": "10m"}
#Download URL for the selected month
SOURCE_URL = f"https://database.lichess.org/standard/lichess_db_standard_rated_{MONTH}.pgn.zst"
# Keeps extra candidates so validation can replace rejected games.
POOL_SIZE = int(GAMES_PER_CONTROL * 1.2)  # Keep 20% extra in case some games fail checks.

# Format of Lichess.pgn.zxt: one huge PGN file with all games concatenated. Each game starts with an [Event ...] line and ends with a blank line. Each game has a [TimeControl ...] header, and the clock for each move is stored in a [%clk ...] comment.

# 2. Read the text one game at a time, in the official archive, each game starts with an [Event ...] line.
def read_games(lines):
    game_line = []
# yields each game as a single string
    for line in lines:
        if line.startswith('[Event "') and game_line:
            yield "".join(game_line)
            game_line = []
        game_line.append(line)
# yields last game line because there is not event line after it
    if game_line:
        yield "".join(game_line)

# converts the PGN headers into a Python dictionary
def read_headers(pgn):
    headers = {}
#.strip removes spaces at the start and end, .splitline splits between enters ("\n")
    for line in pgn.strip().splitlines():
# ifnot line.strip() means that if the line is empty we stop. this seperates the headers from the game moves
        if not line.strip():
            break
# line[1:-1] removes the first and last character of the line, which is [] 
# .split(" ", 1) splits each header after the first word. 
        key, value = line[1:-1].split(" ", 1)
#  stores the value in the dictionary headers without the quotation marks due to value[1:-1]
        headers[key] = value[1:-1]  
    return headers


# 3. Decide which games are relevant
def usable_headers(headers):
# only 1+0, 5+0 and 10+0
    if headers.get("TimeControl") not in TIME_CONTROLS:
        return False
# only rated
    if not headers.get("Event", "").startswith("Rated "):
        return False
#only standard games, no variants or FENs
    if headers.get("Variant", "Standard") != "Standard" or "FEN" in headers:
        return False
# no identified bots
    if headers.get("WhiteTitle") == "BOT" or headers.get("BlackTitle") == "BOT":
        return False
# only completed games
    if headers.get("Result") not in ["1-0", "0-1", "1/2-1/2"]:
        return False
# only games from the month
    if not headers.get("UTCDate", "").startswith(MONTH.replace("-", ".")):
        return False
# return the gameid, e.g. https://lichess.org/Ab12Cd34/ -> Ab12Cd34
    game_id = headers.get("Site", "").rstrip("/").split("/")[-1]
# gameid needs to be 8 char and alphanumeric
    if len(game_id) != 8 or not game_id.isalnum():
        return False
# only games with valid Elo ratings, if the header cannot be converted to int or is missing, the game is rejected
    try:
        return int(headers["WhiteElo"]) > 0 and int(headers["BlackElo"]) > 0
    except (KeyError, ValueError):
        return False


# 4. Keep a random sample while reading the archive
def sample_games(lines):
    rng = random.Random(SEED)
# Each time control has its own empty list for storing games
    samples = {control: [] for control in TIME_CONTROLS}
# antoher dictionary that counts # eligable games for each time control
    eligible_seen = {control: 0 for control in TIME_CONTROLS}
# counts total # examined
    scanned = 0
# we intially assume the script will reach the end of the archive
    reached_end = True
# records time in seconds so we can calc how long processing takes
    started = time.time()

    for pgn in read_games(lines):
        scanned += 1
        headers = read_headers(pgn)
        if usable_headers(headers):
# increases individual counters for time controls
            control = headers["TimeControl"]
            eligible_seen[control] += 1
            pool = samples[control]
# fill sample pool if it is not full yet
            if len(pool) < POOL_SIZE:
                pool.append(pgn)
# if full, randomly replace games
            else:
                # For the nth eligible game, choose a number from 0 to n-1.
                # Replace a saved game only if that number is inside the pool.
                # This gives every eligible game the same chance of being kept int this iteraton.
                position = rng.randrange(eligible_seen[control])
                if position < POOL_SIZE:
                    pool[position] = pgn
# returns progress after 10k scans
        if scanned % 10_000 == 0:
            print(f"Read {scanned:,} games in {time.time() - started:.0f}s; eligible: {eligible_seen}", flush=True)
# stops scanning if the max number of games is reached, reached_end is now false because we stopped after MAX_GAMES
        if MAX_GAMES is not None and scanned >= MAX_GAMES:
            reached_end = False
            break

    return samples, eligible_seen, scanned, reached_end


# 5. Check legal moves and clock values and that result matches.
def check_game(pgn):
# uses chees.pgn to read the game from the PGN string
    game = chess.pgn.read_game(io.StringIO(pgn))
# throw unreadable or illegal games
    if game is None or game.errors:
        return None
#check if result in the PGN matches (last entry is 1-0 or 0-1 or 1/2-1/2) result in the headers, if not throw
    if pgn.strip().split()[-1] != game.headers.get("Result"):
        return None
# counts # moves
    moves = 0
# for each node (move) in the mainline, check that the clock exists and is not negatvie
    for node in game.mainline():
        clock = node.clock()
        if clock is None or clock < 0:
            return None
        moves += 1
# rejects games with fewer than 2 moves and cases where the number of moves in not equal to # [%clk ...] comments in the PGN
    if moves < 2 or pgn.count("[%clk ") != moves:
        return None
# outcome is the final node, .board reconstructes and python chess checks if the final position has a recognizable chess outcome, resignations would lead to outcome returning none
    outcome = game.end().board().outcome()
# checks if outcome disagress with result in pgn header, so resignations are kept but invalid none results are thrown
    if outcome is not None and outcome.result() != game.headers["Result"]:
        return None
# if all checks pass, we get the number of moves back, otherwise we get none
    return moves


# 6. Save PGNs and one CSV row per game
def save_games(samples):
    rng = random.Random(SEED)
    counts = {control: 0 for control in TIME_CONTROLS}
    rejected = {control: 0 for control in TIME_CONTROLS}
# creates a set for all saved ids
    saved_ids = set()
# defines csv columns, please is total individual moves so 1. e4 1. e5 is 2 plies or 1 full move
    fields = ["game_id", "utc_date", "utc_time", "white", "black", "white_elo", "black_elo", "time_control", "result", "termination", "plies", "pgn_file"]
# opens csv, w opens for writing and overwriting, newline prevents extra blank lines, encoding is utf , opens the csv as a csv
    with (OUTPUT_DIR / "games_metadata.csv").open("w", newline="", encoding="utf-8") as csv_file:
# csv.dictwriter lets us write csv rows from dictionaries, writer.writeheader writes the first row containing column names
        writer = csv.DictWriter(csv_file, fieldnames=fields)
        writer.writeheader()
# loops through the three time controls, shuffles the pool of games
        for control, label in TIME_CONTROLS.items():
            pool = samples[control]
            rng.shuffle(pool)
# fstring creates the filename using the current label (time control)
            filename = f"games_{label}.pgn"
# open the file
            with (OUTPUT_DIR / filename).open("w", encoding="utf-8") as pgn_file:
                for pgn in pool:
# stop when we have enough games
                    if counts[control] == GAMES_PER_CONTROL:
                        break
# extract headers from function, gameid from URL and moves from function, reject invalid/duplicate games and increase counter
                    headers = read_headers(pgn)
                    game_id = headers["Site"].rstrip("/").split("/")[-1]
                    moves = check_game(pgn)
                    if moves is None or game_id in saved_ids:
                        rejected[control] += 1
                        continue
# save accepted pgn and add two newlines after game which means there is one empty line between games
                    pgn_file.write(pgn.strip() + "\n\n")
# function that takes a dictionary and writes the values into the corresponding csv columns
                    writer.writerow({
                        "game_id": game_id, "utc_date": headers["UTCDate"],
                        "utc_time": headers.get("UTCTime", ""),
                        "white": headers.get("White", ""), "black": headers.get("Black", ""),
                        "white_elo": headers["WhiteElo"], "black_elo": headers["BlackElo"],
                        "time_control": control, "result": headers["Result"],
                        "termination": headers.get("Termination", ""),
                        "plies": moves, "pgn_file": filename,
                    })
# add games to the set of saved ids, increase counter
                    saved_ids.add(game_id)
                    counts[control] += 1
# After loop is done, print the # of saved games for each time-control game
            print(f"Saved {counts[control]:,} games for {control}")
# return the two dictionaries as a tuple
    return counts, rejected


# 7. Open the compressed archive and run the steps above
def run():
    # Refuse an existing output folder so earlier PGNs are never overwritten.
    OUTPUT_DIR.mkdir(parents=True, exist_ok=False)
    response = None
    source = None

    try:
        # Use either the online archive or an already downloaded .pgn.zst file.
        if LOCAL_ARCHIVE is None:
            response = requests.get(SOURCE_URL, stream=True, timeout=(30, 120),
                                    headers={"Accept-Encoding": "identity"})
            response.raise_for_status()
            source = response.raw
        else:
            source = LOCAL_ARCHIVE.open("rb")

        # Decompress the stream and sample games without loading the whole month.
        with zstandard.ZstdDecompressor().stream_reader(source, read_across_frames=True) as reader:
            with io.TextIOWrapper(reader, encoding="utf-8") as text:
                samples, eligible, scanned, reached_end = sample_games(text)
                if reached_end and response is not None:
                    expected_size = response.headers.get("Content-Length")
                    if expected_size and source.tell() != int(expected_size):
                        raise ValueError("Download ended early. Use a new output folder and retry.")

        counts, rejected = save_games(samples)
        print(f"Scanned {scanned:,} games. Saved: {counts}")
        print(f"Rejected during final checks: {rejected}")
        if not all(count == GAMES_PER_CONTROL for count in counts.values()):
            print("Not enough valid games: increase the pool size or scan limit.")
        print(f"Finished. PGNs and game metadata are in {OUTPUT_DIR}")
        return counts
    finally:
        # Close the local file or HTTP connection even if reading fails.
        if source is not None:
            source.close()
        if response is not None:
            response.close()

# execute the script if it is run as the main program, not when imported as a module
if __name__ == "__main__":
    run()
