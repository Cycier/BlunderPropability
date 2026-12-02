# Try the live dashboard in ten minutes

The dashboard follows a chess game and shows, for each player, the model's probability that
their next move is a blunder. This page gets it running on your own computer: Windows, Linux or
Mac. The full reference is [README.md](README.md).

You need **Python 3.12** (exactly 3.12: the model file was saved with it) and Git. Get Python
from [python.org/downloads](https://www.python.org/downloads/), or on a Mac with
`brew install python@3.12`. The page was checked in Chrome.

## 1. Get the code

In the project folder:

```bash
git fetch
git checkout demo
```

## 2. Set it up (once)

| | Command |
|---|---|
| Windows | `py -3.12 demo\setup.py` |
| Linux | `python3.12 demo/setup.py` |
| Mac | `python3.12 demo/setup.py` |

This creates a `.venv` folder with the packages and makes sure Stockfish 19 is there. If it is
not, the script downloads the official build (about 80 MB) into `demo/local/`. It takes a few
minutes. It is finished when it prints:

```
Engine:  Stockfish 19 by the Stockfish developers (see AUTHORS file)
Python:  3.12.x
Model:   the team's model is installed

Setup finished. Start the dashboard with:  python demo/run.py
```

## 3. Start it

| | Command |
|---|---|
| Windows | `py demo\run.py` |
| Linux, Mac | `python3 demo/run.py` |

The dashboard opens in the browser at `http://127.0.0.1:8000` after a few seconds. To stop it,
press `Ctrl`+`C` in the terminal.

## 4. Watch a recorded game (no Lichess account needed)

1. Press `S` to open the panel on the right.
2. Open "Replay a recorded game", pick a game and press "Start the replay".
3. Close the panel with `Esc`.

The bars fill as the game gets complicated, and each blunder gets a red dot on the chart shortly
after it is played. When the game ends, the board makes way for the digest.

## 5. Follow a real game

Two people with Lichess accounts play; one of them runs the dashboard.

1. **Connect Lichess.** The player at the dashboard creates a token at
   `https://lichess.org/account/oauth/token/create?scopes[]=board:play&description=Blunder+demo`,
   then presses `S`, opens "Connect Lichess", pastes it and presses "Connect". The token stays on
   that Mac and is not part of the repository.
2. **Name the players** (optional). Enter each Lichess name and the name to show on screen.
3. **Start the game.** On Lichess, open your opponent's profile and choose "Challenge to a
   game": **3+0**, **Casual**. The game appears on the dashboard by itself.

It has to be a direct challenge at 3+0 or slower. Lichess does not send other games in real
time, and the dashboard then runs three moves behind and says so.

## During a game

| Key | Action |
|---|---|
| `S` | Open the panel (`Esc` closes it) |
| `Shift`+`E` | End and show the digest |
| `Shift`+`R` | Back to the live game |
| `F` | Full screen |
| `D` | Dark or light |

## If something does not work

| What you see | What to do |
|---|---|
| `This needs Python 3.12` | Install Python 3.12 and run the setup with it, as in step 2. A newer Python cannot load the model file. |
| `py` or `python3.12` is not found | Python 3.12 is not installed, or on Windows it was installed without the "py launcher". Reinstall it from python.org with the default options. |
| `Could not create the virtual environment` (Linux) | Run `sudo apt install python3.12-venv`, then the setup again. |
| `The download failed` | The script prints the link. Download the file in a browser, unpack it, and set the environment variable `STOCKFISH_PATH` to the program inside. Then run the setup again. |
| `Run the setup first` | Step 2 was skipped or failed. Run it again and read its last lines. |
| "The dashboard is already running" | One is still open from before. Use that one, or stop it in its terminal with `Ctrl`+`C`. |
| The game does not appear | Check that the top right says "Connected as …" with the name of one of the two players. Otherwise paste the game's link under "Start the game". |
| The bars stay near zero | That is normal for the first ten moves or so. Opening moves get 1–3%. |

The setup was run on a Mac. On Windows and Linux it has not been tried yet, so if a step fails,
send the group what the terminal printed.
