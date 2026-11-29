"""Fit the stand-in model on the positions labelled by demo/standin/build_dataset.py.

It follows the team's notebooks step by step on a smaller sample:
  01_cleaning       drop unusable rows, drop each game from its first suspicious clock, drop rows
                    without a label, add pre_eval_cp_missing;
  02_preprocessing  time control as dummies with 5+0 as the reference, 80/20 split of whole games;
  03_pipeline       the primary model: histogram gradient boosting on the 49 M3 features, with the
                    hyperparameters the team's search selected.

    python -m demo.standin.train

The stand-in exists so the demo can run before the team's fitted model is on this computer. It is
replaced by `python -m demo.tools.install_model <team model file>`.
"""
import datetime as dt
import json

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.model_selection import train_test_split

from ..config import MODELS_DIR, PROJECT_DIR, STANDIN_MODEL_FILE
from ..features import M3_FEATURES

RAW_DIR = PROJECT_DIR / "data" / "standin" / "raw"

# "Best settings" of the boosted-trees search in notebooks/03_pipeline_models.ipynb.
TEAM_HYPERPARAMETERS = {
    "max_iter": 500,
    "learning_rate": 0.02833275591366852,
    "max_leaf_nodes": 60,
    "min_samples_leaf": 215,
    "l2_regularization": 0.6896666575137503,
    "early_stopping": False,
    "random_state": 42,
}


def read_raw() -> pd.DataFrame:
    """All finished chunks, stacked so that every game stays one block of rows in move order."""
    finished = sorted(RAW_DIR.glob("*.done"))
    if not finished:
        raise SystemExit(f"No labelled chunks in {RAW_DIR}. Run demo.standin.build_dataset first.")
    parts = [pd.read_csv(marker.with_suffix(".csv"), dtype={"game_id": str}) for marker in finished]
    return pd.concat(parts, ignore_index=True)


def clean(master: pd.DataFrame) -> pd.DataFrame:
    """The rules of notebooks/01_cleaning.ipynb, in the same order."""
    master = master.loc[master["label_status"] != "pgn_error"]
    invalid = (master["game_id"].isna() | master["ply"].isna()
               | ~master["player_to_move"].isin(["white", "black"]))
    master = master.loc[~invalid]
    master = master.loc[~master.duplicated(subset=["game_id", "ply"], keep="first")]
    master = master.drop(columns=" ")
    master = master.replace([np.inf, -np.inf], np.nan)

    assert (master["game_id"] != master["game_id"].shift()).sum() == master["game_id"].nunique()

    # Suspicious clocks: exclude a game's positions from the first suspicious one onward.
    white_to_move = master["player_to_move"] == "white"
    clocks = {
        "white": master["time_left_seconds"].where(white_to_move, master["opponent_time_left_seconds"]),
        "black": master["opponent_time_left_seconds"].where(white_to_move, master["time_left_seconds"]),
    }
    games = master["game_id"]
    start = master["initial_seconds"]
    reasons = pd.DataFrame(index=master.index)
    for color, clock in clocks.items():
        previous = clock.groupby(games).ffill().groupby(games).shift(1)
        opening_missing = master["ply"] <= (1 if color == "white" else 2)
        mover = master["player_to_move"] == color
        reasons[color + "_negative_clock"] = clock < 0
        reasons[color + "_above_start"] = clock > start
        reasons[color + "_no_start_time"] = clock.notna() & start.isna()
        reasons[color + "_clock_went_up"] = clock > previous
        reasons[color + "_unexpected_missing_clock"] = clock.isna() & ~opening_missing
        reasons[color + "_negative_move_time"] = mover & (master["last_move_seconds"] < 0)
        reasons[color + "_unexpected_missing_move_time"] = (
            mover & (master["ply"] > 4) & master["last_move_seconds"].isna()
        )
    clock_dropped = reasons.any(axis=1).groupby(games).cummax()
    master = master.loc[~clock_dropped].copy()

    master = master.dropna(subset=["y"])
    master["y"] = master["y"].astype(int)
    master["pre_eval_cp_missing"] = master["pre_eval_cp"].isna().astype(int)
    return master


def add_time_control_dummies(master: pd.DataFrame) -> pd.DataFrame:
    """02_preprocessing: pd.get_dummies(drop_first=True) leaves '300+0' as the reference."""
    master = master.copy()
    master["tc_60+0"] = (master["time_control"] == "60+0").astype(int)
    master["tc_600+0"] = (master["time_control"] == "600+0").astype(int)
    return master


def metrics(y, p) -> dict:
    return {
        "log_loss": round(float(log_loss(y, p, labels=[0, 1])), 4),
        "roc_auc": round(float(roc_auc_score(y, p)), 4),
        "average_precision": round(float(average_precision_score(y, p)), 4),
        "brier": round(float(brier_score_loss(y, p)), 4),
    }


def main():
    raw = read_raw()
    master = add_time_control_dummies(clean(raw))
    print(f"{raw['game_id'].nunique():,} games, {len(raw):,} raw positions; "
          f"{len(master):,} positions after cleaning, blunder rate {master['y'].mean():.3f}")
    print(master.groupby("time_control")["y"].agg(["size", "mean"]).round(3).to_string())

    games = master[["game_id", "time_control"]].drop_duplicates()
    train_games, test_games = train_test_split(games["game_id"], test_size=0.2,
                                               stratify=games["time_control"], random_state=72)
    train = master[master["game_id"].isin(train_games)]
    test = master[master["game_id"].isin(test_games)]

    model = HistGradientBoostingClassifier(**TEAM_HYPERPARAMETERS).fit(train[M3_FEATURES], train["y"])
    p_test = model.predict_proba(test[M3_FEATURES])[:, 1]
    held_out = metrics(test["y"], p_test)
    baseline = metrics(test["y"], np.full(len(test), train["y"].mean()))
    print("\nHeld-out games (20%), model fitted on the other 80%:")
    print(f"  model     {held_out}")
    print(f"  constant  {baseline}")

    bins = [0.0, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 1.0]
    calibration = (pd.DataFrame({"bin": pd.cut(p_test, bins, include_lowest=True),
                                 "predicted": p_test, "actual": test["y"].to_numpy()})
                   .groupby("bin", observed=True)
                   .agg(n=("actual", "size"), predicted=("predicted", "mean"), actual=("actual", "mean")))
    print("\nCalibration on the held-out games:")
    print(calibration.round(3).to_string())

    # The file used by the demo is fitted on every game, for the best stand-in the sample allows.
    final = HistGradientBoostingClassifier(**TEAM_HYPERPARAMETERS).fit(master[M3_FEATURES], master["y"])
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(final, STANDIN_MODEL_FILE, compress=3)

    n_games = int(master["game_id"].nunique())
    info = {
        "label": "Stand-in model",
        "stand_in": True,
        "description": (f"Boosted trees with the team's tuned settings, fitted on {n_games:,} Lichess games "
                        f"({len(master):,} positions) labelled with the team's own pipeline. "
                        "Replace it with the team's fitted model."),
        "base_rate": round(float(master["y"].mean()), 4),
        "games": n_games,
        "positions": int(len(master)),
        "held_out_metrics": held_out,
        "held_out_constant_baseline": baseline,
        "hyperparameters": TEAM_HYPERPARAMETERS,
        "feature_names": M3_FEATURES,
        "scikit_learn": sklearn.__version__,
        "trained": dt.date.today().isoformat(),
    }
    STANDIN_MODEL_FILE.with_suffix(".json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    size_mb = STANDIN_MODEL_FILE.stat().st_size / 1e6
    print(f"\nSaved {STANDIN_MODEL_FILE} ({size_mb:.1f} MB) and its .json description.")


if __name__ == "__main__":
    main()
