# Try the live dashboard in ten minutes

The dashboard follows a chess game and shows, for each player, the model's probability that
their next move is a blunder. This page gets it running on your own Mac. The full reference is
[README.md](README.md).

You need a Mac with [Homebrew](https://brew.sh). The page was checked in Chrome. The setup script
does not support Windows or Linux.

## 1. Get the code

In the project folder:

```bash
git fetch
git checkout frontend
```

## 2. Set it up (once)

```bash
bash demo/setup.sh
```

This installs Stockfish 19 and Python 3.12 through Homebrew and creates a `.venv` with the
packages. It takes a few minutes. It is finished when it prints:

```
Engine:  Stockfish 19
Model:   the team's model is installed
Setup finished.
```

## 3. Start it

```bash
bash demo/run.sh
```

The dashboard opens in the browser at `http://127.0.0.1:8000`. To stop it, press `Ctrl`+`C` in
the terminal.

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
| `Run 'bash demo/setup.sh' first.` | Step 2 was skipped or failed. Run it again and read its last lines. |
| `Homebrew is needed` | Install Homebrew from brew.sh, then run the setup again. |
| A warning that Stockfish is not version 19 | The dashboard still runs, but the numbers differ slightly from the report. Run `brew upgrade stockfish`. |
| "The dashboard is already running" | One is still open from before. Use that one, or stop it in its terminal with `Ctrl`+`C`. |
| The game does not appear | Check that the top right says "Connected as …" with the name of one of the two players. Otherwise paste the game's link under "Start the game". |
| The bars stay near zero | That is normal for the first ten moves or so. Opening moves get 1–3%. |
