"""Install the team's fitted model so the dashboard uses it instead of the stand-in.

    python -m demo.tools.install_model "data/FullResult/<the primary model file>"
    python -m demo.tools.install_model --remove        # go back to the stand-in

The file must be a scikit-learn model saved with joblib or pickle (the primary model, without lag
features). The tool loads it, checks that the demo can supply every feature it expects, runs a
test prediction, and only then copies it to demo/models/team_model.joblib.
"""
import argparse
import datetime as dt
import json
import shutil
import warnings
from pathlib import Path

from .. import model as model_module
from ..config import DEFAULT_BASE_RATE
from ..features import LiveGame, model_row


def check_and_install(source: Path, base_rate: float = DEFAULT_BASE_RATE) -> dict:
    """Validate the file and copy it into place. Raises ModelError with a plain explanation."""
    if not source.exists():
        raise model_module.ModelError(f"{source} does not exist.")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            model = model_module.load_model_file(source)
        except model_module.ModelError:
            raise
        except Exception as error:
            raise model_module.ModelError(
                f"{source.name} could not be loaded ({type(error).__name__}: {error}). It must be saved with "
                "joblib or pickle from the same scikit-learn version as in requirements.txt."
            ) from error
    version_notes = [str(w.message) for w in caught if "version" in str(w.message).lower()]

    # A test prediction on real feature rows: the start position and a position a few moves in.
    game = LiveGame(1500, 1500, "300+0")
    probabilities = [model.predict(model_row(game.feature_row(), 35, game.scored_as))]
    for uci, clock in [("e2e4", 300), ("e7e5", 300), ("g1f3", 296), ("b8c6", 293)]:
        game.push(game.board.parse_uci(uci), clock)
    probabilities.append(model.predict(model_row(game.feature_row(), 20, game.scored_as)))
    if not all(0.0 <= p <= 1.0 for p in probabilities):
        raise model_module.ModelError(f"The test predictions are not probabilities: {probabilities}")

    target = model_module.TEAM_MODEL_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    info = {
        "label": "Team model",
        "stand_in": False,
        "description": f"The team's fitted model, installed from {source.name}.",
        "base_rate": base_rate,
        "source_file": source.name,
        "installed": dt.date.today().isoformat(),
        "feature_names": model.feature_names,
    }
    target.with_suffix(".json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return {"features": len(model.feature_names), "test_predictions": probabilities,
            "version_notes": version_notes, "target": target}


def remove() -> bool:
    target = model_module.TEAM_MODEL_FILE
    existed = target.exists()
    for path in (target, target.with_suffix(".json")):
        if path.exists():
            path.unlink()
    return existed


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("model_file", nargs="?", type=Path)
    parser.add_argument("--remove", action="store_true", help="remove the team model and use the stand-in again")
    parser.add_argument("--base-rate", type=float, default=DEFAULT_BASE_RATE,
                        help="blunder share in the training data, drawn as the 'average' marker")
    args = parser.parse_args()

    if args.remove:
        print("Team model removed; the stand-in is used again." if remove() else "No team model was installed.")
        return
    if args.model_file is None:
        parser.error("give the path of the model file, or --remove")
    try:
        result = check_and_install(args.model_file, args.base_rate)
    except model_module.ModelError as error:
        raise SystemExit(f"Not installed: {error}")

    print(f"Installed {args.model_file.name} as {result['target']}")
    print(f"  features: {result['features']}")
    print(f"  test predictions (start position, after 4 moves): "
          f"{', '.join(f'{p:.3f}' for p in result['test_predictions'])}")
    for note in result["version_notes"]:
        print(f"  WARNING: {note}")
    print("Restart the dashboard to use it.")


if __name__ == "__main__":
    main()
