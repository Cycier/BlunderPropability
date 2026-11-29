"""Loads the team's scripts from "Python Scripts/" without modifying them.

The demo calls the same functions that built the training data, so live features and labels
are computed by exactly the code the model was trained on.
"""
import importlib.util
import sys

from .config import TEAM_SCRIPTS_DIR


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    path = TEAM_SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


complexity = _load("Complexity")


def pull_lichess_data():
    """The game collector; loaded on demand because only the stand-in builder needs it."""
    return _load("PullLichessData")
