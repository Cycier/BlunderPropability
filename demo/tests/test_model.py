"""Loading models: the stand-in, the team's file, and files the demo must refuse."""
import joblib
import numpy as np
import pandas as pd
import pytest
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

from demo import model as model_module
from demo.features import M3_FEATURES, LiveGame, model_row
from demo.tools import install_model


def tiny_model(columns, as_frame=True):
    rng = np.random.default_rng(0)
    X = pd.DataFrame(rng.normal(size=(300, len(columns))), columns=columns)
    y = (X.iloc[:, 0] + rng.normal(size=300) > 0.8).astype(int)
    estimator = HistGradientBoostingClassifier(max_iter=5, random_state=0)
    return estimator.fit(X if as_frame else X.to_numpy(), y)


@pytest.fixture
def model_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(model_module, "TEAM_MODEL_FILE", tmp_path / "team_model.joblib")
    monkeypatch.setattr(model_module, "STANDIN_MODEL_FILE", tmp_path / "standin_model.joblib")
    return tmp_path


def start_row():
    game = LiveGame(1500, 1600, "180+0")
    return model_row(game.feature_row(), 30, game.scored_as)


def test_a_model_fitted_on_named_columns_is_fed_by_name(tmp_path):
    # The columns are deliberately shuffled: the loader must follow the model's own order.
    columns = list(reversed(M3_FEATURES))
    path = tmp_path / "model.joblib"
    joblib.dump(tiny_model(columns), path)
    model = model_module.load_model_file(path)
    assert model.feature_names == columns
    assert 0.0 <= model.predict(start_row()) <= 1.0


def test_a_model_without_column_names_is_assumed_to_use_the_primary_feature_order(tmp_path):
    path = tmp_path / "model.joblib"
    joblib.dump(tiny_model(M3_FEATURES, as_frame=False), path)
    assert model_module.load_model_file(path).feature_names == M3_FEATURES


def test_a_dictionary_of_models_yields_the_one_without_lags(tmp_path):
    lag_columns = M3_FEATURES + sorted(model_module.LAG_COLUMNS)
    path = tmp_path / "both.joblib"
    joblib.dump({"lag_extension": tiny_model(lag_columns), "primary": tiny_model(M3_FEATURES)}, path)
    assert model_module.load_model_file(path).feature_names == M3_FEATURES


def test_the_lag_model_is_refused_with_an_explanation(tmp_path):
    path = tmp_path / "lag.joblib"
    joblib.dump(tiny_model(M3_FEATURES + sorted(model_module.LAG_COLUMNS)), path)
    with pytest.raises(model_module.ModelError, match="lag-extension"):
        model_module.load_model_file(path)


def test_a_model_with_the_wrong_number_of_unnamed_features_is_refused(tmp_path):
    path = tmp_path / "odd.joblib"
    joblib.dump(tiny_model(M3_FEATURES[:10], as_frame=False), path)
    with pytest.raises(model_module.ModelError, match="expects 10 features"):
        model_module.load_model_file(path)


def test_the_team_model_takes_priority_over_the_stand_in(model_dir, tmp_path):
    with pytest.raises(model_module.ModelError, match="No model file found"):
        model_module.load_model()

    joblib.dump(tiny_model(M3_FEATURES), model_module.STANDIN_MODEL_FILE)
    stand_in = model_module.load_model()
    assert stand_in.info["stand_in"] is True and stand_in.info["label"] == "Stand-in model"

    source = tmp_path / "from_the_team.joblib"
    joblib.dump(tiny_model(M3_FEATURES), source)
    result = install_model.check_and_install(source, base_rate=0.1148)
    assert result["features"] == 49 and len(result["test_predictions"]) == 2

    team = model_module.load_model()
    assert team.info["stand_in"] is False and team.info["label"] == "Team model"
    assert team.base_rate == pytest.approx(0.1148)

    assert install_model.remove() is True
    assert model_module.load_model().info["stand_in"] is True


def test_installing_rejects_files_that_are_not_models(model_dir, tmp_path):
    not_a_model = tmp_path / "notes.joblib"
    not_a_model.write_text("this is not a model")
    with pytest.raises(model_module.ModelError, match="could not be loaded"):
        install_model.check_and_install(not_a_model)
    with pytest.raises(model_module.ModelError, match="does not exist"):
        install_model.check_and_install(tmp_path / "missing.joblib")
    assert not model_module.TEAM_MODEL_FILE.exists()


def test_a_scikit_learn_pipeline_works_too(tmp_path):
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    rng = np.random.default_rng(1)
    X = pd.DataFrame(rng.normal(size=(200, len(M3_FEATURES))), columns=M3_FEATURES)
    y = (X["legal_move_count"] > 0).astype(int)
    pipeline = make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler(),
                             LogisticRegression()).fit(X, y)
    path = tmp_path / "pipeline.joblib"
    joblib.dump(pipeline, path)
    model = model_module.load_model_file(path)
    assert model.feature_names == M3_FEATURES
    assert 0.0 <= model.predict(start_row()) <= 1.0     # NaN clocks are imputed by the pipeline
