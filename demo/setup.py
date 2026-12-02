"""One-time setup of the live demo on Windows, Linux or macOS.

    python demo/setup.py          (Windows:  py -3.12 demo\\setup.py)

It creates the project's .venv, installs the packages and makes sure Stockfish 19 is there,
downloading the official build if it is not. It uses only the standard library, so it runs with a
bare Python 3.12. Running it again is safe.
"""
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import venv
import zipfile
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent
PROJECT_DIR = DEMO_DIR.parent
VENV_DIR = PROJECT_DIR / ".venv"
DOWNLOAD_DIR = DEMO_DIR / "local" / "stockfish"

# The engine version the training labels were made with.
STOCKFISH_VERSION = "Stockfish 19"
STOCKFISH_RELEASE = "https://github.com/official-stockfish/Stockfish/releases/download/sf_19/"


def venv_python(venv_dir: Path = VENV_DIR) -> Path:
    if sys.platform == "win32":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def stockfish_asset(system: str, machine: str):
    """The official release file for this kind of computer, or None if there is none."""
    machine = machine.lower()
    intel = machine in ("x86_64", "amd64")
    arm = machine in ("arm64", "aarch64")
    if system == "Windows" and intel:
        return "stockfish-windows-x86-64-universal.zip"
    if system == "Windows" and arm:
        return "stockfish-windows-arm64-universal.zip"
    if system == "Linux" and intel:
        return "stockfish-linux-x86-64-universal.tar.gz"
    if system == "Linux" and arm:
        return "stockfish-linux-arm64-universal.tar.gz"
    if system == "Darwin":
        return "stockfish-macos-universal.tar.gz"
    return None


def binary_name(asset: str) -> str:
    """The engine's file name inside the release archive and in the download folder."""
    if asset.endswith(".zip"):
        return asset[: -len(".zip")] + ".exe"
    return asset[: -len(".tar.gz")]


def extract_binary(archive: Path, asset: str, target_dir: Path) -> Path:
    """Take only the engine out of a release archive (the rest is source code and documentation)."""
    name = binary_name(asset)
    member = f"stockfish/{name}"
    target = target_dir / name
    target_dir.mkdir(parents=True, exist_ok=True)
    if asset.endswith(".zip"):
        with zipfile.ZipFile(archive) as bundle, bundle.open(member) as source, open(target, "wb") as out:
            shutil.copyfileobj(source, out)
    else:
        with tarfile.open(archive) as bundle:
            source = bundle.extractfile(member)
            if source is None:
                raise KeyError(member)
            with source, open(target, "wb") as out:
                shutil.copyfileobj(source, out)
    target.chmod(0o755)
    return target


def download(url: str, target: Path):
    shown = [-1]

    def progress(blocks, block_size, total):
        megabytes = int(min(blocks * block_size, total) / 1e6)
        if total > 0 and megabytes != shown[0]:
            shown[0] = megabytes
            print(f"\r  {megabytes:3d} of {total / 1e6:.0f} MB", end="", flush=True)

    urllib.request.urlretrieve(url, target, progress)
    print()


def engine_version(path) -> str:
    """The engine's first line, such as 'Stockfish 19 by the Stockfish developers'."""
    try:
        result = subprocess.run([str(path)], input="quit\n", capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = result.stdout.splitlines()
    return lines[0].strip() if lines else ""


def find_stockfish(python: Path) -> str:
    """The engine the dashboard would use, as demo/config.py decides it ('' if none)."""
    result = subprocess.run(
        [str(python), "-c", "from demo.config import stockfish_path; print(stockfish_path())"],
        cwd=PROJECT_DIR, capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ""


def ensure_stockfish(python: Path) -> str:
    path = find_stockfish(python)
    version = engine_version(path) if path else ""
    if version.startswith(STOCKFISH_VERSION):
        return path

    asset = stockfish_asset(platform.system(), platform.machine())
    if asset is None:
        print(f"No official {STOCKFISH_VERSION} build for {platform.system()} {platform.machine()}.")
        print("Install it yourself and set the environment variable STOCKFISH_PATH to the program.")
        return path
    print(f"Downloading {STOCKFISH_VERSION} ({asset}, about 80 MB) ...")
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    archive = DOWNLOAD_DIR / f"download-{asset}"
    try:
        download(STOCKFISH_RELEASE + asset, archive)
        extract_binary(archive, asset, DOWNLOAD_DIR)
    except Exception as error:   # no internet, a blocked download, a damaged file
        print(f"The download failed: {error}")
        print(f"Download {STOCKFISH_RELEASE}{asset} in a browser, unpack it and set the environment")
        print("variable STOCKFISH_PATH to the program inside.")
        return path
    finally:
        archive.unlink(missing_ok=True)
    return find_stockfish(python)


def main():
    if sys.version_info[:2] != (3, 12):
        found = ".".join(str(part) for part in sys.version_info[:3])
        print(f"This needs Python 3.12 (the model was saved with it); this is Python {found}.")
        print("Install 3.12 from https://www.python.org/downloads/ and run the setup with it:")
        print("  Windows:  py -3.12 demo\\setup.py")
        print("  Linux:    python3.12 demo/setup.py")
        return 1

    python = venv_python()
    if not python.exists():
        print("Creating .venv ...")
        try:
            venv.create(VENV_DIR, with_pip=True)
        except Exception as error:
            print(f"Could not create the virtual environment: {error}")
            print("On Debian or Ubuntu, install it first:  sudo apt install python3.12-venv")
            return 1

    print("Installing the packages (a few minutes the first time) ...")
    for command in (["install", "--quiet", "--upgrade", "pip"],
                    ["install", "--quiet", "-r", str(DEMO_DIR / "requirements.txt")]):
        if subprocess.run([str(python), "-m", "pip", *command], cwd=PROJECT_DIR).returncode != 0:
            print("Installing the packages failed. The messages above say why.")
            return 1

    engine = ensure_stockfish(python)
    version = engine_version(engine) if engine else ""

    print()
    print(f"Engine:  {version or 'not found'}")
    if not version.startswith(STOCKFISH_VERSION):
        print(f"WARNING: the training labels were made with {STOCKFISH_VERSION}. Without it the dashboard")
        print("         does not start, and with another version the numbers differ slightly.")
    print(f"Python:  {platform.python_version()}")
    if (DEMO_DIR / "models" / "team_model.joblib").exists():
        print("Model:   the team's model is installed")
    else:
        print("Model:   stand-in (the team's model file is missing)")
    print()
    if not version:
        return 1
    print("Setup finished. Start the dashboard with:  python demo/run.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
