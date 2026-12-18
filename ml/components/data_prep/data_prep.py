import argparse
import json
import os

import pandas as pd
from azure.identity import ManagedIdentityCredential
from azure.keyvault.secrets import SecretClient
from sqlalchemy import create_engine, text

HISTORY_QUERY = """
    SELECT
        p.id AS product_id,
        so.order_date,
        so.supplier_name,
        oi.quantity
    FROM order_items oi
    JOIN supplier_orders so ON so.id = oi.order_id
    JOIN products p ON p.id = oi.product_id
    WHERE oi.quantity IS NOT NULL
    ORDER BY p.id, so.order_date ASC NULLS FIRST
"""


def build_features(history: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """One row per (product, order) with lag/rolling/seasonality features,
    plus the supplier_name -> supplier_code mapping used to build them.

    Pure function (no I/O) so it can be unit-tested directly against a
    synthetic DataFrame without a database or Azure credentials.

    The mapping must travel with the trained model (see main() below,
    written to supplier_categories.json) — pandas assigns codes by sorting
    category names alphabetically, and that sort order shifts whenever a
    new supplier name enters the mix, so "Acme" being code 0 today doesn't
    mean it's code 0 in the next training run. Whatever scores with this
    model later needs *this exact* mapping, not a freshly recomputed one.
    """
    history = history.copy()
    history["order_date"] = pd.to_datetime(history["order_date"])
    history = history.sort_values(["product_id", "order_date"])

    grouped = history.groupby("product_id")["quantity"]
    history["lag_1"] = grouped.shift(1)
    history["lag_2"] = grouped.shift(2)
    history["rolling_avg_3"] = grouped.transform(lambda s: s.shift(1).rolling(3, min_periods=1).mean())
    history["month"] = history["order_date"].dt.month
    history["day_of_week"] = history["order_date"].dt.day_of_week

    supplier_categorical = history["supplier_name"].astype("category")
    history["supplier_code"] = supplier_categorical.cat.codes
    category_mapping = {name: code for code, name in enumerate(supplier_categorical.cat.categories)}

    features = history.dropna(subset=["lag_1"]).reset_index(drop=True)
    return features, category_mapping


def _holdout_bounds(n: int) -> tuple[int, int] | None:
    """Exclusive (train_end, val_end) for one product's `n` feature rows.

    None means the product stays entirely in train. Fewer than three feature
    rows cannot put history in train and a later point in both validation and
    test; holding them out would score a product the model never saw, or leave
    validation empty for early stopping.
    """
    if n < 3:
        return None
    # Same 70/15/15 fractions the shuffled split used, so slice sizes stay
    # comparable. Floors, not a shuffle.
    train_end = int(n * 0.7)
    val_end = int(n * 0.85)
    # At n == 3 the floors are train 2 / val 0 / test 1. Force one row into
    # val and one into test so a short-but-usable product still has a later
    # holdout, and the rest stays in train where the history is.
    if train_end < 1 or val_end <= train_end or val_end >= n:
        train_end = n - 2
        val_end = n - 1
    return train_end, val_end


def _assemble(parts: list[pd.DataFrame], columns: pd.Index) -> pd.DataFrame:
    if not parts:
        return pd.DataFrame(columns=columns)
    return pd.concat(parts, ignore_index=True)


def split(features: pd.DataFrame, seed: int = 42) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Chronological, per-product split. Train on earlier orders, test on later ones.

    `seed` is accepted so callers that used to request a reproducible shuffle
    keep working. The cut follows order_date, so the seed does not change it.

    Feature rows are built first, with lag and rolling columns that only look
    backward (see build_features). Cutting each product into a time prefix
    then means a training row cannot contain a validation or test quantity.
    The shuffled split could: a later order landed in train and its lag was
    an earlier order that landed in test, so test MAPE was optimistic and the
    gate in evaluate.py could register a model that loses on future orders.

    The first validation and test rows do still use the preceding orders as
    lags, including orders from an earlier slice. That is the history scoring
    has at that date, not a leak of the future into the fit. A purge gap the
    length of the lookback (lag_2 is 2, rolling_avg_3 reaches back 3) would
    erase validation and test on the ~12-period series this pipeline trains on.

    A product with fewer than three feature rows is left in train. It has no
    later point to score without giving up the history the model would learn
    from.
    """
    del seed  # chronological; kept so split(features, seed=...) does not break

    columns = features.columns
    train_parts: list[pd.DataFrame] = []
    val_parts: list[pd.DataFrame] = []
    test_parts: list[pd.DataFrame] = []

    # sort=True so the same rows always come out in the same product order,
    # independent of the order the query happened to return.
    for _, group in features.groupby("product_id", sort=True):
        ordered = group.sort_values("order_date", kind="mergesort")
        bounds = _holdout_bounds(len(ordered))
        if bounds is None:
            train_parts.append(ordered)
            continue
        train_end, val_end = bounds
        train_parts.append(ordered.iloc[:train_end])
        val_parts.append(ordered.iloc[train_end:val_end])
        test_parts.append(ordered.iloc[val_end:])

    return _assemble(train_parts, columns), _assemble(val_parts, columns), _assemble(test_parts, columns)


def fetch_database_url(key_vault_url: str, managed_identity_client_id: str | None) -> str:
    credential = (
        ManagedIdentityCredential(client_id=managed_identity_client_id)
        if managed_identity_client_id
        else ManagedIdentityCredential()
    )
    client = SecretClient(vault_url=key_vault_url, credential=credential)
    return client.get_secret("database-url").value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--key-vault-url", required=True)
    parser.add_argument("--managed-identity-client-id", default=None)
    parser.add_argument("--train-output", required=True)
    parser.add_argument("--val-output", required=True)
    parser.add_argument("--test-output", required=True)
    args = parser.parse_args()

    database_url = fetch_database_url(args.key_vault_url, args.managed_identity_client_id)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        history = pd.read_sql(text(HISTORY_QUERY), conn)

    history["product_id"] = history["product_id"].astype(str)

    features, category_mapping = build_features(history)
    train_df, val_df, test_df = split(features)

    for output_dir, df, filename in (
        (args.train_output, train_df, "train.parquet"),
        (args.val_output, val_df, "val.parquet"),
        (args.test_output, test_df, "test.parquet"),
    ):
        os.makedirs(output_dir, exist_ok=True)
        df.to_parquet(os.path.join(output_dir, filename))

        with open(os.path.join(output_dir, "supplier_categories.json"), "w") as f:
            json.dump(category_mapping, f)

    print(f"data_prep: {len(features)} total rows -> train={len(train_df)} val={len(val_df)} test={len(test_df)}")


if __name__ == "__main__":
    main()
