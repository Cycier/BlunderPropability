#!/bin/bash
# One-time setup of the live demo on a Mac. Run from anywhere:  bash demo/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v brew >/dev/null; then
  echo "Homebrew is needed (https://brew.sh). Install it and run this script again." >&2
  exit 1
fi

# Stockfish 19 is the engine version the training labels were made with; the notebooks use Python 3.12.
command -v stockfish >/dev/null || brew install stockfish
[ -x "$(brew --prefix)/bin/python3.12" ] || brew install python@3.12

if [ ! -x .venv/bin/python ]; then
  "$(brew --prefix)/bin/python3.12" -m venv .venv
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r demo/requirements.txt

echo
stockfish_version="$(echo quit | stockfish | head -1)"
echo "Engine:  $stockfish_version"
case "$stockfish_version" in
  "Stockfish 19"*) ;;
  *) echo "WARNING: the training labels were made with Stockfish 19. A different version gives"
     echo "         slightly different evaluations. Install version 19 or set STOCKFISH_PATH to it." ;;
esac
echo "Python:  $(.venv/bin/python --version)"
if [ -f demo/models/team_model.joblib ]; then
  echo "Model:   the team's model is installed"
elif [ -f demo/models/standin_model.joblib ]; then
  echo "Model:   stand-in (install the team's model with: .venv/bin/python -m demo.tools.install_model <file>)"
else
  echo "Model:   none yet. See 'The model' in demo/README.md."
fi
echo
echo "Setup finished. Start the dashboard with:  bash demo/run.sh"
