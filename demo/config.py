"""Paths and settings for the live demo. Every setting can be overridden by an environment variable."""
import os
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


def stockfish_path() -> str:
    """The Stockfish 19 binary for this machine (the repo's own binary is Linux-only)."""
    candidates = [
        os.environ.get("STOCKFISH_PATH"),
        shutil.which("stockfish"),
        "/opt/homebrew/bin/stockfish",
        "/usr/local/bin/stockfish",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return str(candidate)
    raise FileNotFoundError(
        "Stockfish not found. Install it with 'brew install stockfish' or set STOCKFISH_PATH."
    )
