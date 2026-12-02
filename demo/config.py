"""Paths and settings for the live demo. Every setting can be overridden by an environment variable."""
import os
import platform
import shutil
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent
PROJECT_DIR = DEMO_DIR.parent
TEAM_SCRIPTS_DIR = PROJECT_DIR / "Python Scripts"

STATIC_DIR = DEMO_DIR / "static"
MODELS_DIR = DEMO_DIR / "models"
SAMPLE_GAMES_DIR = DEMO_DIR / "sample_games"

# Private, machine-specific files (token, recordings). Never committed: see demo/.gitignore.
LOCAL_DIR = Path(os.environ.get("BLUNDER_LOCAL_DIR", DEMO_DIR / "local"))
TOKEN_FILE = LOCAL_DIR / "lichess_token"
RECORDINGS_DIR = LOCAL_DIR / "recordings"

# The team's real model goes here (see demo/tools/install_model.py). Until then the stand-in is used.
TEAM_MODEL_FILE = MODELS_DIR / "team_model.joblib"
STANDIN_MODEL_FILE = MODELS_DIR / "standin_model.joblib"

LICHESS_URL = os.environ.get("LICHESS_URL", "https://lichess.org").rstrip("/")
USER_AGENT = "blunder-probability-demo/1.0"

HOST = os.environ.get("BLUNDER_HOST", "127.0.0.1")
PORT = int(os.environ.get("BLUNDER_PORT", "8000"))

# The model was trained on 1+0, 5+0 and 10+0 games only. A game with any other time control is
# scored as if it were this one (team decision for the 3+0 demo game: both are blitz).
TRAINED_TIME_CONTROLS = ("60+0", "300+0", "600+0")
SCORE_UNTRAINED_AS = os.environ.get("BLUNDER_SCORE_AS", "300+0")

# Blunder share among all labelled positions in the team's data. Drawn as the "average" marker.
DEFAULT_BASE_RATE = 0.115


# Where demo/setup.py puts a downloaded Stockfish 19 (Windows, and wherever none is installed).
STOCKFISH_DOWNLOAD_DIR = LOCAL_DIR / "stockfish"
# The team's repository ships the official Stockfish 19 build for Linux on x86-64.
REPO_LINUX_STOCKFISH = PROJECT_DIR / "stockfish" / "stockfish-linux-x86-64-universal"


def stockfish_candidates() -> list:
    """Places to look for the Stockfish binary, best first."""
    candidates = [os.environ.get("STOCKFISH_PATH")]
    if STOCKFISH_DOWNLOAD_DIR.is_dir():
        candidates += sorted(str(path) for path in STOCKFISH_DOWNLOAD_DIR.glob("stockfish*") if path.is_file())
    if platform.system() == "Linux" and platform.machine().lower() in ("x86_64", "amd64"):
        candidates.append(str(REPO_LINUX_STOCKFISH))   # ahead of a system package, which is often older
    candidates += [shutil.which("stockfish"), "/opt/homebrew/bin/stockfish", "/usr/local/bin/stockfish"]
    return [candidate for candidate in candidates if candidate]


def stockfish_path() -> str:
    """The Stockfish 19 binary for this machine."""
    for candidate in stockfish_candidates():
        if Path(candidate).is_file():
            return str(candidate)
    raise FileNotFoundError(
        "Stockfish not found. Run the setup again (see demo/QUICKSTART.md) or set STOCKFISH_PATH."
    )
