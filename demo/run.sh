#!/bin/bash
# Start the dashboard and open it in the browser:  bash demo/run.sh
# Extra arguments go to the server, for example:   bash demo/run.sh --no-lichess --port 8001
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -x .venv/bin/python ]; then
  echo "Run 'bash demo/setup.sh' first." >&2
  exit 1
fi

# The port is 8000 unless BLUNDER_PORT or --port says otherwise.
PORT="${BLUNDER_PORT:-8000}"
previous=""
for argument in "$@"; do
  case "$argument" in
    --port=*) PORT="${argument#--port=}" ;;
  esac
  if [ "$previous" = "--port" ]; then PORT="$argument"; fi
  previous="$argument"
done
URL="http://127.0.0.1:${PORT}"

if curl -s -m 2 "$URL/api/state" | grep -q '"baseRate"'; then
  echo "The dashboard is already running at $URL. Opening that one."
  open "$URL"
  exit 0
fi

# Open the browser once the server answers (it needs a few seconds to start Stockfish).
(
  for _ in $(seq 1 60); do
    if curl -s -m 1 "$URL/api/state" | grep -q '"baseRate"'; then open "$URL"; exit 0; fi
    sleep 0.5
  done
) &

exec .venv/bin/python -m demo.server "$@" --port "$PORT"
