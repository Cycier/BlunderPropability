# Live demo: blunder probability during a real game

Two people play a casual game on lichess.org. A dashboard on one Mac follows the game in real
time and shows the board, each player's name with a bar for the probability that their next move
is a blunder, a timeline of that risk, and a summary when the game ends.

Everything for the demo is in this folder. None of the team's scripts or notebooks were changed.

**Trying it for the first time? Follow [QUICKSTART.md](QUICKSTART.md).** This file is the reference.

## Start it

On Windows, Linux or Mac, with Python 3.12 installed:

```bash
python3.12 demo/setup.py   # once: a .venv with the packages, and Stockfish 19 (downloaded if missing)
python3 demo/run.py        # starts the dashboard and opens http://127.0.0.1:8000
```

On Windows the commands are `py -3.12 demo\setup.py` and `py demo\run.py`. On a Mac with
Homebrew, `bash demo/setup.sh` and `bash demo/run.sh` do the same and install Python and
Stockfish through Homebrew.

The engine is looked for in this order: the environment variable `STOCKFISH_PATH`, a download in
`demo/local/stockfish/`, the Linux build in the repository's `stockfish/` folder (Linux on x86-64
only), then `stockfish` on the system.

## Demo-day checklist

1. **One player creates a Lichess API token** at
   `https://lichess.org/account/oauth/token/create?scopes[]=board:play&description=Blunder+demo`
   and pastes it into the dashboard: press `S`, step 1 "Connect Lichess", paste, "Connect". The top right then says
   "Connected as … Waiting for a game". The token is stored in `demo/local/` and is never
   committed, so every computer needs its own.
2. **The two players start the game by direct challenge**: on Lichess, open the opponent's
   profile, "Challenge to a game", **3+0**, **Casual**. A lobby or quick-pairing game does not
   work in real time (see "What Lichess allows").
3. The game appears on the dashboard by itself as soon as it starts. Press `F` for full screen.
4. To end after four minutes, press `Shift`+`E`: the stage freezes and shows the digest.
   `Shift`+`R` goes back to the live game.
5. Bring a phone hotspot. If there is no internet at all, press `S` and replay a recorded game.

Use a casual game, and seat the players so they cannot read the screen: it shows numbers derived
from an engine, and Lichess forbids outside help during a game.

Run only one dashboard per Lichess account. Lichess keeps a single stream per account, so a
second dashboard with the same token takes the game away from the first.

### Keys

| Key | Action |
|---|---|
| `S` | Presenter panel: a checklist before the game (token, names, start, replay), controls during it |
| `Shift`+`E` | Stop and show the digest |
| `Shift`+`R` | Back to the live game |
| `Z` | Bar and chart scale: 50% or 100% (it widens by itself if a value exceeds 50%) |
| `D` | Dark or light |
| `T` | Table instead of chart |
| `F` | Full screen |

## What is on screen

- **The bars**: for the player to move, the model's probability that the move they are about to
  play is a blunder, computed before they play it. The other player's bar holds the value from
  their last move, dimmed. The vertical tick marks the average blunder rate (about 12%).
- **The timeline**: one line per player with the risk before each of their moves. A red dot marks
  a move that turned out to be a blunder, placed on the risk the model gave just before it. The
  dot appears a moment after the move, once Stockfish has judged it.
- **The digest** (at the end, or after `Shift`+`E`): the board makes way for the result, the
  timeline and four figures: how many blunders were played, how many the model expected (its
  probabilities added up), the average predicted risk before blunders compared with all other
  moves, and how many of the ten riskiest moves were blunders. "Blunder" is the project's
  definition: a loss of more than 200 centipawns, or a missed or allowed forced mate, judged by
  Stockfish 19 at 100,000 nodes.

Expect low numbers early on. The model gives opening moves a risk of 1–3%, so the bars are nearly
empty for the first ten moves or so and rise as the position gets complicated and the clocks run
down. Most values stay between 5% and 35%; a blunder at 20% is not a model failure.

## The model

The dashboard loads `demo/models/team_model.joblib` if it exists, otherwise the stand-in.

**The team's model is installed and comes with the repository.** It is `best_model.joblib` from
the completed run of 28 November 2026 (`data/FullResult/`, the primary model without lags). Fed
three games from the team's test set, the dashboard gives exactly the probabilities saved in
`test_predictions.csv` (131 positions, no difference).

To install another fitted model:

```bash
.venv/bin/python -m demo.tools.install_model path/to/model.joblib
```

The installer loads the file, checks that the demo can supply every feature the model expects,
runs a test prediction, and only then copies it into place. It refuses the lag-extension model.
The file must be saved with the scikit-learn version in `requirements.txt`. Restart the dashboard
afterwards; the presenter panel (`S`) names the model in use during a game.

**The stand-in** is a small replica built with the team's own code. It was used before the real
file arrived and is only loaded if `team_model.joblib` is missing. `demo/standin/build_dataset.py` samples 2,400 rated games (800 each
of 1+0, 5+0 and 10+0) from the same Lichess archive with the team's filters and labels them with
`Complexity.process_pgn`; `demo/standin/train.py` applies the cleaning and preprocessing of the
notebooks and fits histogram gradient boosting with the hyperparameters the team's search chose.

| Held-out games | Log loss | ROC AUC | Average precision | Brier |
|---|---:|---:|---:|---:|
| Stand-in (2,400 games, 158,537 positions) | 0.2993 | 0.7906 | 0.3119 | 0.0900 |
| Team's primary model, as reported in the README | 0.2980 | 0.7903 | 0.3145 | 0.0894 |

Rebuilding it took 85 minutes here with 14 Stockfish workers while other work was running (the
labelled games go to `data/standin/`, which Git ignores):

```bash
.venv/bin/python -m demo.standin.build_dataset --games-per-control 800
.venv/bin/python -m demo.standin.train
```

### The 3+0 game and a model trained on 1+0, 5+0 and 10+0

A game with any other time control is scored as a 5+0 game: both time-control dummies are zero
and `time_left_fraction` is the clock divided by 300 seconds. The real clock seconds still go
into the model, so time pressure shows. Change the
choice with the environment variable `BLUNDER_SCORE_AS` (`60+0`, `300+0` or `600+0`).

## How it works

```
Lichess  ──►  sources/lichess.py  ──►  session.py  ──►  stage.py  ──►  browser (static/)
recorded PGN ► sources/replay.py  ──►      │
                                           ├─ features.py   the team's Complexity.get_all_features
                                           ├─ engine.py     Stockfish 19 via Complexity.analyse_position
                                           └─ model.py      predict_proba of the loaded model
```

For every new position the session computes the team's 59 pre-move features, runs one Stockfish
search for `pre_eval_cp`, and asks the model for the probability. Once the move is played it
labels the move with the team's rule (a second search with the played move forced), which feeds
the summary. Features, engine settings and the label all come from the team's unmodified
`Python Scripts/Complexity.py`, and the clock bookkeeping copies its `process_pgn` loop. A test
runs both pipelines on the same game and requires identical values for all 60 predictors and
every label.

Each change sends the browser one complete snapshot, so a page that is reloaded or connects late
is up to date at once.

### What Lichess allows

- **Real time** needs the Board API game stream, which Lichess gives only to a player of the
  game (hence the token) and only for rapid or slower games, or blitz games started by direct
  challenge. 3+0 is the fastest game that qualifies; 1+0 and 2+0 are bullet and are refused.
- **Any other game** can be read from the public stream without a token, but Lichess delays it
  by three moves. The dashboard falls back to it automatically and says so on screen.

Measured on this Mac against real Lichess in three games: the dashboard receives a move a median
of 7 to 18 ms after Lichess accepts it, and the new probability is on screen after a median of
250 ms (worst case 450 ms).

### If something goes wrong

| Situation | What the dashboard does |
|---|---|
| The connection drops mid-game | The top bar says "Connection lost. Reconnecting", the clocks stop, the stream is reopened (retrying every 2 seconds for as long as it takes) and the game continues with its history. |
| Moves were missed during the gap, or the dashboard joins a game in progress | No prediction is made from an incomplete clock history: the player to move sits out two moves and the other player one, shown as "catching up after joining" and as a gap in the timeline. Every value shown after that is exact. |
| Lichess refuses the real-time stream for the game (a lobby game, bullet, someone else's game) | The delayed public feed is used, with a notice. Temporary errors never cause this; they are retried. |
| A takeback | The game is rewound and continues. |
| No internet at all | `S`, "Replay a recorded game". Every live game of at least ten half-moves is saved in `demo/local/recordings/`. |

`Clear the stage` (in the presenter panel) and starting a replay stop following the current game.
It does not come back by itself; paste its link under "Start the game" to pick it up again.

## Rehearsing without a second player

```bash
# 1. a fake Lichess that plays a recorded game through the real stream formats
.venv/bin/python -m demo.tools.fake_lichess demo/sample_games/blitz_3plus0_long.pgn
LICHESS_TOKEN=x BLUNDER_LOCAL_DIR=/tmp/blunder-rehearsal .venv/bin/python -m demo.server --lichess-url http://127.0.0.1:8765

# 2. a real game against Lichess's computer with random moves (needs the saved token and a running dashboard)
.venv/bin/python -m demo.tools.play_ai_game --max-plies 40
```

The second one measures the delay between Lichess and the screen. Its games are casual and tell
nothing about the model: nobody rated 1500 plays random moves.

## Tests

```bash
.venv/bin/python -m pytest demo/tests -m "not slow"    # 65 tests, about 50 seconds
.venv/bin/python -m pytest demo/tests -m slow          # 3 tests with real Stockfish, about 40 seconds
```

They cover: live features against the team's `process_pgn` bookkeeping on six games; the full
pipeline against `process_pgn` with real Stockfish; joining mid-game, connection gaps, clocks read
while a player was thinking, takebacks, stop and resume; the Lichess streams against a local fake
(real time, delayed fallback, dropped connections, outages, rejected token, malformed lines, a
cleared game staying cleared); model loading and installation; and the server end to end.

## Known limits

- A human-against-human game by direct challenge has not been run through the dashboard yet: it
  needs two accounts. Games against Lichess's computer use the same stream and were followed in
  real time. **Rehearse one real game between the two players before the 9th.**
- A provisional Lichess rating (shown with a `?`) is a guess, usually 1500. The model uses the
  ratings, so a few rated blitz games beforehand make the numbers better.
- The model has never seen a 3+0 game; see above for how it is scored.
- One game is a small sample. The summary can look unimpressive even when the model is well
  calibrated; the test-set results in the report are the evidence, the demo is the illustration.
- The stage page is checked in Chrome at 1920×1080, 1440×900 and 1280×720.
- Everything was run on a Mac. `setup.py` and `run.py` are written for Windows and Linux too, and
  the Stockfish download and unpacking were tested with the real Windows and Mac files, but the
  dashboard itself has not been started on Windows or Linux yet.

## Files

| Path | Purpose |
|---|---|
| `server.py`, `stage.py`, `session.py`, `recorder.py` | Web server, snapshot publishing, one game's logic, saving games |
| `features.py`, `engine.py`, `model.py`, `team_code.py`, `config.py` | Features, Stockfish, model loading, access to the team's scripts, settings |
| `sources/` | Lichess and replay inputs |
| `static/` | The stage page; `static/vendor/chessground` is Lichess's board component (GPL-3.0) |
| `standin/` | Builds and trains the stand-in model |
| `setup.py`, `run.py` | Setup and start on any system; `setup.sh` and `run.sh` are the Homebrew versions for a Mac |
| `tools/` | `install_model`, `fake_lichess`, `play_ai_game`, `screenshot` |
| `models/` | The team's model (`team_model.joblib`) and the stand-in |
| `sample_games/` | Three anonymised rated 3+0 games from the Lichess open database, for replay |
| `local/` | Token, recordings and a downloaded Stockfish; private to this computer, ignored by Git |
