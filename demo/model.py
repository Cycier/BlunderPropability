"""Loads the blunder model and turns one feature row into a probability.

The team's real model is used when demo/models/team_model.joblib exists (install it with
`python -m demo.tools.install_model <file>`); otherwise the stand-in trained by
demo/standin/train.py is used. Both are scikit-learn estimators saved with joblib.
"""
import json
import math
from pathlib import Path

import joblib
import pandas as pd

from .config import DEFAULT_BASE_RATE, STANDIN_MODEL_FILE, TEAM_MODEL_FILE
from .features import AVAILABLE_COLUMNS, M3_FEATURES

LAG_COLUMNS = {"opp_prev_blunder", "own_prev_blunder", "own_blunders_so_far", "opp_blunders_so_far"}


class ModelError(Exception):
    """The model file cannot be used by the demo; the message says why."""


class BlunderModel:
    def __init__(self, estimator, feature_names, info: dict):
        self.estimator = estimator
        self.feature_names = list(feature_names)
        self.info = info

    @property
    def base_rate(self) -> float:
        return float(self.info.get("base_rate", DEFAULT_BASE_RATE))

    def predict(self, row: dict) -> float:
        """Probability that the next move is a blunder, for one model_row() dictionary."""
        values = [[row.get(name, math.nan) for name in self.feature_names]]
        frame = pd.DataFrame(values, columns=self.feature_names, dtype=float)
        return float(self.estimator.predict_proba(frame)[0, 1])


def load_model_file(path: Path) -> BlunderModel:
    """Read one joblib/pickle file and check that the demo can feed it."""
    loaded = joblib.load(path)
    estimator = _pick_estimator(loaded)

    names = getattr(estimator, "feature_names_in_", None)
    feature_names = list(names) if names is not None else list(M3_FEATURES)

    expected = getattr(estimator, "n_features_in_", None)
    if expected is not None and expected != len(feature_names):
        raise ModelError(
            f"{path.name} expects {expected} features but stores no feature names, and the "
            f"primary model's list has {len(M3_FEATURES)}. Save it after fitting on a DataFrame."
        )

    missing = [name for name in feature_names if name not in AVAILABLE_COLUMNS]
    if missing:
        hint = ""
        if LAG_COLUMNS & set(missing):
            hint = " This looks like the lag-extension model; the demo uses the primary model without lags."
        raise ModelError(f"{path.name} needs columns the demo does not compute: {missing}.{hint}")

    info = {"name": path.stem, "file": path.name, "stand_in": False}
    sidecar = path.with_suffix(".json")
    if sidecar.exists():
        info.update(json.loads(sidecar.read_text(encoding="utf-8")))
    info["features"] = len(feature_names)
    return BlunderModel(estimator, feature_names, info)


def _pick_estimator(loaded):
    """Accept a fitted estimator, or a dict/list of them (the primary one is chosen)."""
    if hasattr(loaded, "predict_proba"):
        return loaded
    candidates = []
    if isinstance(loaded, dict):
        candidates = list(loaded.items())
    elif isinstance(loaded, (list, tuple)):
        candidates = [(str(index), item) for index, item in enumerate(loaded)]
    usable = [(str(key), item) for key, item in candidates if hasattr(item, "predict_proba")]
    without_lags = [
        (key, item) for key, item in usable
        if not LAG_COLUMNS & set(getattr(item, "feature_names_in_", []))
    ]
    for key, item in without_lags:
        if "lag" not in key.lower():
            return item
    if without_lags:
        return without_lags[0][1]
    raise ModelError("The file holds no fitted model with predict_proba that works without lag features.")


def load_model() -> BlunderModel:
    """The team's model if installed, else the stand-in."""
    if TEAM_MODEL_FILE.exists():
        model = load_model_file(TEAM_MODEL_FILE)
        model.info.setdefault("label", "Team model")
        return model
    if STANDIN_MODEL_FILE.exists():
        model = load_model_file(STANDIN_MODEL_FILE)
        model.info["stand_in"] = True
        model.info.setdefault("label", "Stand-in model")
        return model
    raise ModelError(
        "No model file found. Install the team's model with "
        "'python -m demo.tools.install_model <file>' or build the stand-in with "
        "'python -m demo.standin.build_dataset' and 'python -m demo.standin.train'."
    )
