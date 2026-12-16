import importlib.util
import pathlib
import sys

import pandas as pd

COMPONENT = pathlib.Path(__file__).resolve().parents[3] / "ml" / "components" / "data_prep" / "data_prep.py"


def load_component():
    spec = importlib.util.spec_from_file_location("data_prep_component", COMPONENT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["data_prep_component"] = module
    spec.loader.exec_module(module)
    return module


data_prep = load_component()


def orders(specs):
    """specs is (product_id, n_orders, start). Quantities are unique so a lag
    that picked up a later order's target cannot hide as a coincidence.
    """
    rows = []
    quantity = 1.0
    for product_id, n_orders, start in specs:
        for order_date in pd.date_range(start, periods=n_orders, freq="W"):
            rows.append(
                {
                    "product_id": product_id,
                    "order_date": order_date,
                    "supplier_name": "Acme",
                    "quantity": quantity,
                }
            )
            quantity += 1.0
    return pd.DataFrame(rows)


def prepared(specs):
    features, mapping = data_prep.build_features(orders(specs))
    return features, mapping, data_prep.split(features, seed=1)


class TestChronologicalSplit:
    def test_lags_are_the_previous_orders_only(self):
        history = orders([("only", 6, "2024-01-01")])
        features, _ = data_prep.build_features(history)
        quantities = history.sort_values("order_date")["quantity"].tolist()

        assert features["quantity"].tolist() == quantities[1:]
        assert features["lag_1"].tolist() == quantities[:-1]
        assert pd.isna(features["lag_2"].iloc[0])
        assert features["lag_2"].iloc[1:].tolist() == quantities[:-2]

    def test_cuts_each_product_on_its_own_timeline(self):
        """A global time cut would put every 'early' row in train and every
        'later' row in test, because early's last week is still before later's
        first. Each product needs its own history in train and its own later
        points held out.
        """
        features, _, (train, val, test) = prepared(
            [
                ("early", 10, "2024-01-01"),  # 9 feature rows -> 6/1/2
                ("later", 10, "2024-06-03"),
                ("three", 4, "2024-01-01"),  # 3 feature rows -> 1/1/1
                ("short", 3, "2024-01-01"),  # 2 feature rows -> train only
                ("tiny", 2, "2024-03-01"),  # 1 feature row -> train only
            ]
        )

        assert len(train) + len(val) + len(test) == len(features)

        def sizes(product_id):
            return (
                len(train[train.product_id == product_id]),
                len(val[val.product_id == product_id]),
                len(test[test.product_id == product_id]),
            )

        assert sizes("early") == (6, 1, 2)
        assert sizes("later") == (6, 1, 2)
        assert sizes("three") == (1, 1, 1)
        assert sizes("short") == (2, 0, 0)
        assert sizes("tiny") == (1, 0, 0)

        for product_id in ("early", "later", "three"):
            product_train = train[train.product_id == product_id]
            product_val = val[val.product_id == product_id]
            product_test = test[test.product_id == product_id]
            assert product_train.order_date.max() < product_val.order_date.min()
            assert product_val.order_date.max() < product_test.order_date.min()

        assert test[test.product_id == "early"].order_date.max() < train[train.product_id == "later"].order_date.min()

    def test_long_product_keeps_the_seventy_fifteen_fifteen_floors(self):
        _, _, (train, val, test) = prepared([("long", 21, "2024-01-01")])  # 20 feature rows

        assert (len(train), len(val), len(test)) == (14, 3, 3)

    def test_input_order_and_seed_do_not_change_the_cut(self):
        features, _ = data_prep.build_features(
            orders([("b", 12, "2024-02-01"), ("a", 8, "2024-01-01"), ("short", 2, "2024-05-01")])
        )
        first = data_prep.split(features, seed=1)
        second = data_prep.split(features.sample(frac=1, random_state=0), seed=99)

        for left, right in zip(first, second, strict=True):
            pd.testing.assert_frame_equal(left, right)

    def test_training_features_do_not_contain_later_quantities(self):
        """The failure mode of the shuffle: a training lag equalled a test
        target, so the fit had already seen the answer. Poisoning every
        holdout quantity must leave the training lags and rolling averages
        unchanged, and those lags must not equal a holdout target.
        """
        features, _, (train, val, test) = prepared([("early", 10, "2024-01-01"), ("later", 12, "2024-04-01")])
        held_out = pd.concat([val, test], ignore_index=True)
        later_quantities = set(held_out["quantity"])
        train_lags = set(train["lag_1"].dropna()) | set(train["lag_2"].dropna())
        assert train_lags.isdisjoint(later_quantities)

        history = orders([("early", 10, "2024-01-01"), ("later", 12, "2024-04-01")])
        history["order_date"] = pd.to_datetime(history["order_date"])
        keys = set(zip(held_out["product_id"], held_out["order_date"], strict=True))
        mask = [(pid, ts) in keys for pid, ts in zip(history["product_id"], history["order_date"], strict=True)]
        assert any(mask)
        history.loc[mask, "quantity"] = 1_000_000.0
        poisoned, _ = data_prep.build_features(history)
        poisoned_train, _, _ = data_prep.split(poisoned)

        pd.testing.assert_frame_equal(
            train[["lag_1", "lag_2", "rolling_avg_3"]].reset_index(drop=True),
            poisoned_train[["lag_1", "lag_2", "rolling_avg_3"]].reset_index(drop=True),
        )

    def test_holdout_rows_still_lag_the_preceding_order(self):
        """Scoring uses the orders that already happened, including ones that
        fell in an earlier slice. The first test row's lag_1 is that previous
        order, not a lag recomputed inside the test slice.
        """
        _, _, (train, val, test) = prepared([("early", 10, "2024-01-01")])
        previous = pd.concat([train, val]).sort_values("order_date").iloc[-1]
        first_test = test.sort_values("order_date").iloc[0]

        assert first_test.lag_1 == previous.quantity
        assert first_test.order_date > previous.order_date

    def test_empty_frame_stays_empty(self):
        empty = pd.DataFrame(columns=["product_id", "order_date", "quantity", "lag_1"])
        train, val, test = data_prep.split(empty)

        assert train.empty and val.empty and test.empty
        assert list(train.columns) == list(empty.columns)

    def test_splits_round_trip_through_parquet(self, tmp_path):
        features, mapping, (train, val, test) = prepared([("early", 10, "2024-01-01"), ("short", 2, "2024-01-01")])
        assert mapping == {"Acme": 0}

        for name, frame in ("train", train), ("val", val), ("test", test):
            path = tmp_path / f"{name}.parquet"
            frame.to_parquet(path)
            loaded = pd.read_parquet(path)
            pd.testing.assert_frame_equal(loaded, frame, check_dtype=False)
