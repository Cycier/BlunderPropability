"""Start the dashboard and open it in the browser, on Windows, Linux or macOS.

    python demo/run.py                         (any Python; it hands over to the project's .venv)
    python demo/run.py --no-lichess --port 8001

Extra arguments go to the server. Stop it with Ctrl+C.
"""
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent
PROJECT_DIR = DEMO_DIR.parent


def venv_python() -> Path:
    if sys.platform == "win32":
        return PROJECT_DIR / ".venv" / "Scripts" / "python.exe"
    return PROJECT_DIR / ".venv" / "bin" / "python"


def chosen_port(arguments) -> str:
    """The port is 8000 unless BLUNDER_PORT or --port says otherwise."""
    port = os.environ.get("BLUNDER_PORT", "8000")
    for index, argument in enumerate(arguments):
        if argument.startswith("--port="):
            port = argument.split("=", 1)[1]
        elif argument == "--port" and index + 1 < len(arguments):
            port = arguments[index + 1]
    return port


def without_port(arguments) -> list:
    kept, skip = [], False
    for argument in arguments:
        if skip:
            skip = False
        elif argument == "--port":
            skip = True
        elif not argument.startswith("--port="):
            kept.append(argument)
    return kept


def is_running(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/state", timeout=2) as response:
            return b'"baseRate"' in response.read()
    except (OSError, ValueError):
        return False


def open_when_ready(url: str):
    """The server needs a few seconds to start Stockfish."""
    for _ in range(120):
        if is_running(url):
            webbrowser.open(url)
            return
        time.sleep(0.5)


def main():
    python = venv_python()
    if not python.exists():
        print("Run the setup first:  python demo/setup.py")
        return 1

    arguments = sys.argv[1:]
    port = chosen_port(arguments)
    url = f"http://127.0.0.1:{port}"
    if is_running(url):
        print(f"The dashboard is already running at {url}. Opening that one.")
        webbrowser.open(url)
        return 0

    threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    command = [str(python), "-m", "demo.server", *without_port(arguments), "--port", port]
    try:
        return subprocess.call(command, cwd=PROJECT_DIR)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
