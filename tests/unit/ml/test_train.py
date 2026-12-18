import importlib.util
import json
import pathlib
import sys

import pandas as pd
import pytest

COMPONENT = pathlib.Path(__file__).resolve().parents[3] / "ml" / "components" / "train" / "train.py"


def load_component():
    spec = importlib.util.spec_from_file_location("train_component", COMPONENT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["train_component"] = module
    spec.loader.exec_module(module)
    return module


train = load_component()

EVALUATE = pathlib.Path(__file__).resolve().parents[3] / "ml" / "components" / "evaluate" / "evaluate.py"


def load_evaluate():
    spec = importlib.util.spec_from_file_location("evaluate_component", EVALUATE)
    module = importlib.util.module_from_spec(spec)
    sys.modules["evaluate_component"] = module
    spec.loader.exec_module(module)
    return module


evaluate = load_evaluate()


def synthetic_history(rows=600, seed=0):
    """Quantities driven by their own lag plus noise, which is the structure
    the real features have.
    """
    rng = pd.Series(range(rows))
    frame = pd.DataFrame(
        {
            "lag_1": 10 + (rng % 17) * 0.7,
            "lag_2": 9 + (rng % 13) * 0.6,
            "rolling_avg_3": 10 + (rng % 11) * 0.5,
            "month": (rng % 12) + 1,
            "day_of_week": rng % 7,
            "supplier_code": rng % 6,
        }
    )
    frame["quantity"] = frame["lag_1"] * 0.8 + frame["rolling_avg_3"] * 0.2 + (rng % 5) * 0.3
    return frame


@pytest.fixture(scope="module")
def fitted():
    data = synthetic_history()
    return train.train_model(data.iloc[:450], data.iloc[450:])


class TestTrainingConfiguration:
    def test_optimises_the_metric_it_is_judged_on(self, fitted):
        """evaluate.py's gate is MAPE, but LightGBM defaults to squared error.
        Training on L2 while being judged on MAPE cost about 2.5pp and left the
        model losing to the baseline on 9 of 10 of the random splits this used
        to be measured with. The gate now holds out each product's latest
        orders (see data_prep.split); the objective still has to be the metric
        it is judged on.
        """
        assert fitted.get_params()["objective"] == "mape"


    def test_early_stopping_actually_consumes_the_validation_split(self, fitted):
        """The validation split was always built and passed in, but without a
        callback nothing used it and all n_estimators trees were built
        regardless — train 17.9% against test 25.4%, textbook overfitting.

        best_iteration_ is only set when early stopping runs, and stopping
        short of n_estimators is what proves the validation scores were
        actually consulted.
        """
        assert fitted.best_iteration_ is not None
        assert fitted.best_iteration_ < fitted.get_params()["n_estimators"]
        assert fitted.booster_.num_trees() == fitted.best_iteration_


    def test_validation_is_scored_on_the_gate_metric(self, fitted):
        """Early stopping has to stop on MAPE. Stopping on the default L2 would
        reintroduce the objective mismatch through the back door.
        """
        assert "mape" in fitted.best_score_["valid_0"]


    def test_leaves_are_not_allowed_to_form_from_a_single_row(self, fitted):
        """min_child_samples=1 let the model memorise individual rows."""
        assert fitted.get_params()["min_child_samples"] >= 20


    def test_uses_the_features_data_prep_produces(self):
        assert train.FEATURE_COLUMNS == [
            "lag_1",
            "lag_2",
            "rolling_avg_3",
            "month",
            "day_of_week",
            "supplier_code",
        ]
        assert train.TARGET_COLUMN == "quantity"
        assert train.CATEGORICAL_COLUMNS == ["supplier_code"]


class TestTrainedModel:
    def test_predicts_one_value_per_row(self, fitted):
        data = synthetic_history(rows=40, seed=1)

        predictions = fitted.predict(data[train.FEATURE_COLUMNS])

        assert len(predictions) == len(data)


    def test_learns_something_from_the_signal(self, fitted):
        """A sanity floor, not an accuracy claim: on data where quantity is a
        deterministic function of the lags, the fit should beat predicting the
        training mean.
        """
        data = synthetic_history(rows=200, seed=2)
        actual = data["quantity"]
        predicted = fitted.predict(data[train.FEATURE_COLUMNS])

        model_error = (actual - predicted).abs().mean()
        mean_error = (actual - actual.mean()).abs().mean()

        assert model_error < mean_error


class TestComponentEntrypoints:
    def test_mains_still_log_to_the_file_store(self, tmp_path, monkeypatch):
        """mlflow 3.18 refuses ./mlruns unless MLFLOW_ALLOW_FILE_STORE is set.
        Azure ML points the tracking URI at the workspace; a local run does
        not, and that is how these components were exercised before.
        """
        data = synthetic_history(rows=80)
        train_dir = tmp_path / "train"
        val_dir = tmp_path / "val"
        test_dir = tmp_path / "test"
        model_dir = tmp_path / "model"
        result_dir = tmp_path / "result"
        for directory in (train_dir, val_dir, test_dir):
            directory.mkdir()
        data.iloc[:60].to_parquet(train_dir / "train.parquet")
        data.iloc[60:].to_parquet(val_dir / "val.parquet")
        data.iloc[60:].to_parquet(test_dir / "test.parquet")
        (train_dir / "supplier_categories.json").write_text('{"Acme": 0}')

        monkeypatch.setenv("MLFLOW_TRACKING_URI", (tmp_path / "mlruns").as_uri())
        monkeypatch.delenv("MLFLOW_ALLOW_FILE_STORE", raising=False)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "train.py",
                "--train-data",
                str(train_dir),
                "--val-data",
                str(val_dir),
                "--model-output",
                str(model_dir),
            ],
        )
        train.main()

        assert (model_dir / "model.txt").exists()
        assert json.loads((model_dir / "supplier_categories.json").read_text()) == {"Acme": 0}

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "evaluate.py",
                "--test-data",
                str(test_dir),
                "--model-input",
                str(model_dir),
                "--result-output",
                str(result_dir),
            ],
        )
        evaluate.main()

        result = json.loads((result_dir / "result.json").read_text())
        assert set(result) == {"model_mape", "baseline_mape", "passed"}
        assert isinstance(result["passed"], bool)
