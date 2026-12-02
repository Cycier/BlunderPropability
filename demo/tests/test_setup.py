"""The cross-platform setup and start scripts: choosing and unpacking Stockfish, reading the port."""
import importlib.util
import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from demo import config

DEMO = Path(__file__).parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(f"demo_{name}_script", DEMO / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup = load("setup")
run = load("run")


@pytest.mark.parametrize("system, machine, asset", [
    ("Windows", "AMD64", "stockfish-windows-x86-64-universal.zip"),
    ("Windows", "ARM64", "stockfish-windows-arm64-universal.zip"),
    ("Linux", "x86_64", "stockfish-linux-x86-64-universal.tar.gz"),
    ("Linux", "aarch64", "stockfish-linux-arm64-universal.tar.gz"),
    ("Darwin", "arm64", "stockfish-macos-universal.tar.gz"),
    ("Darwin", "x86_64", "stockfish-macos-universal.tar.gz"),
    ("FreeBSD", "amd64", None),
])
def test_the_release_file_matches_the_computer(system, machine, asset):
    assert setup.stockfish_asset(system, machine) == asset


def test_the_engine_is_taken_out_of_a_windows_zip(tmp_path):
    asset = "stockfish-windows-x86-64-universal.zip"
    archive = tmp_path / asset
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("stockfish/README.md", "docs")
        bundle.writestr("stockfish/stockfish-windows-x86-64-universal.exe", b"engine")
    target = setup.extract_binary(archive, asset, tmp_path / "out")
    assert target.name == "stockfish-windows-x86-64-universal.exe" and target.read_bytes() == b"engine"
    assert [path.name for path in (tmp_path / "out").iterdir()] == [target.name]


def test_the_engine_is_taken_out_of_a_linux_tarball(tmp_path):
    asset = "stockfish-linux-arm64-universal.tar.gz"
    archive = tmp_path / asset
    with tarfile.open(archive, "w:gz") as bundle:
        for name, data in (("stockfish/AUTHORS", b"docs"), ("stockfish/stockfish-linux-arm64-universal", b"engine")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
    target = setup.extract_binary(archive, asset, tmp_path / "out")
    assert target.name == "stockfish-linux-arm64-universal" and target.read_bytes() == b"engine"
    assert target.stat().st_mode & 0o111


def test_a_downloaded_engine_is_preferred(tmp_path, monkeypatch):
    monkeypatch.delenv("STOCKFISH_PATH", raising=False)
    monkeypatch.setattr(config, "STOCKFISH_DOWNLOAD_DIR", tmp_path)
    engine = tmp_path / "stockfish-windows-x86-64-universal.exe"
    engine.write_bytes(b"engine")
    assert config.stockfish_path() == str(engine)
    monkeypatch.setenv("STOCKFISH_PATH", str(tmp_path / "elsewhere"))
    assert config.stockfish_candidates()[0] == str(tmp_path / "elsewhere")


def test_the_port_is_read_from_the_arguments(monkeypatch):
    monkeypatch.delenv("BLUNDER_PORT", raising=False)
    assert run.chosen_port([]) == "8000"
    assert run.chosen_port(["--no-lichess", "--port", "8001"]) == "8001"
    assert run.chosen_port(["--port=8002"]) == "8002"
    assert run.without_port(["--no-lichess", "--port", "8001", "--port=8002"]) == ["--no-lichess"]
    monkeypatch.setenv("BLUNDER_PORT", "9000")
    assert run.chosen_port([]) == "9000"
