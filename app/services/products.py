from flask import g
from rapidfuzz import fuzz, process
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import Product
from app.services.text import match_key

# Stricter than reconciliation.py's label-to-order-item threshold (88):
# merging two genuinely different products into one catalog entry corrupts
# per-product history permanently, whereas a missed match just creates an
# extra (mergeable-later) catalog row.
#
# Calibrated as a 1-vs-921 retrieval over real Greek products from Open Food
# Facts (ODbL) — a much harder task than reconciliation's 1-vs-12, which is
# why it keeps a higher bar:
#
#                          right entry   WRONG merge   new entry   held-out
#                                                                   merged
#   token_set_ratio @ 85         88.3%         10.1%        1.6%      22.6%
#   WRatio          @ 90         94.3%          3.6%        2.1%      13.8%
#
# Both error columns matter and both improved. "WRONG merge" is a query
# attached to the wrong existing product; "held-out merged" is a genuinely new
# product swallowed into an existing entry rather than getting its own row.
# Under the old setting nearly a quarter of new products were absorbed that
# way, which is exactly the permanent corruption the paragraph above warns of.
#
# token_set_ratio returns 100 whenever one name's tokens are a subset of the
# other's, so "Caprice 115g" and "Caprice 400gr" — genuinely different SKUs —
# were indistinguishable at any threshold. See reconciliation.py for the full
# reasoning.

MATCH_THRESHOLD = 90

# Tables with a product_id foreign key. The migration that adds the unique
# index on normalized_name repoints these before deleting duplicate products.
# A new foreign key to products has to be added here or that delete fails.
_PRODUCT_FK_TABLES = ("order_items", "product_labels", "product_forecasts")


def _catalog() -> dict:
    """Products loaded once per app/request context, oldest first.

    resolve_product used to query every row and score it in Python once per
    order line. Callers in one upload (and scripts that run inside one app
    context) share this list. Newly created rows are appended so the next
    line in the same upload sees them without another query.
    """
    state = g.get("_product_catalog")
    if state is None:
        products = Product.query.order_by(Product.created_at.asc(), Product.id.asc()).all()
        by_key: dict[str, Product] = {}
        choices: dict = {}
        for product in products:
            key = product.normalized_name or match_key(product.canonical_name or "")
            if key and key not in by_key:
                by_key[key] = product
            choices[product.id] = product.canonical_name
        state = {"products": products, "by_key": by_key, "choices": choices}
        g._product_catalog = state
    return state


def _remember(state: dict, product: Product) -> None:
    state["products"].append(product)
    state["choices"][product.id] = product.canonical_name
    key = product.normalized_name or ""
    if key:
        state["by_key"].setdefault(key, product)


def _insert_or_get(name: str, key: str) -> Product:
    """Insert a product, or return the row that won a concurrent insert.

    The unique index on normalized_name makes the race safe: the loser rolls
    back only its savepoint, so the surrounding order/label transaction stays
    intact, and reads the winner. Empty keys are not covered by that index
    (punctuation-only names are not the same product), so an IntegrityError
    there is a real failure and propagates.
    """
    product = Product(canonical_name=name, normalized_name=key)
    try:
        with db.session.begin_nested():
            db.session.add(product)
            db.session.flush()
    except IntegrityError:
        if not key:
            raise
        if product in db.session:
            db.session.expunge(product)
        return Product.query.filter(Product.normalized_name == key).one()
    return product


def resolve_product(product_name: str) -> Product:
    """Fuzzy-matches product_name against the existing catalog, creating a
    new Product if nothing matches closely enough.

    Does not commit — caller is expected to be building a larger transaction
    (e.g. an order + its line items) and commit once at the end. Uses
    session.flush() so the returned Product always has a real id, even when
    newly created, so callers can set a FK to it before that commit.

    The catalog is loaded once per request (see _catalog) and scored with
    rapidfuzz.process.extractOne rather than a Python loop per line. An exact
    normalized-name hit wins before the fuzzy pass, which is also what the
    unique index enforces for concurrent uploads of the same name.
    """
    name = (product_name or "").strip() or "Unknown product"
    key = match_key(name)
    state = _catalog()

    if key:
        existing = state["by_key"].get(key)
        if existing is not None:
            return existing

    if state["choices"]:
        match = process.extractOne(
            name,
            state["choices"],
            scorer=fuzz.WRatio,
            processor=match_key,
            score_cutoff=MATCH_THRESHOLD,
        )
        if match is not None:
            return next(product for product in state["products"] if product.id == match[2])

    product = _insert_or_get(name, key)
    _remember(state, product)
    return product


def merge_duplicate_normalized_names(connection) -> int:
    """Collapse catalog rows that share a normalized name.

    Keeps the oldest row (created_at, then id) and points order items, labels,
    and forecasts at it. Empty normalized names are left alone: the unique
    index does not cover them, and two punctuation-only names are not the
    same product. Returns how many rows were deleted. Safe to run again.
    """
    groups = connection.execute(
        text(
            """
            SELECT normalized_name,
                   array_agg(id ORDER BY created_at ASC, id ASC) AS ids
            FROM products
            WHERE normalized_name <> ''
            GROUP BY normalized_name
            HAVING count(*) > 1
            """
        )
    ).all()

    removed = 0
    for _normalized_name, ids in groups:
        keeper, *duplicates = list(ids)
        for duplicate in duplicates:
            for table in _PRODUCT_FK_TABLES:
                connection.execute(
                    text(f"UPDATE {table} SET product_id = :keeper WHERE product_id = :duplicate"),
                    {"keeper": keeper, "duplicate": duplicate},
                )
            connection.execute(text("DELETE FROM products WHERE id = :duplicate"), {"duplicate": duplicate})
            removed += 1
    return removed


def normalized_name_conflicts(connection) -> list[tuple]:
    """(normalized_name, row count) for names that still belong to more than one product."""
    rows = connection.execute(
        text(
            """
            SELECT normalized_name, count(*) AS n
            FROM products
            WHERE normalized_name <> ''
            GROUP BY normalized_name
            HAVING count(*) > 1
            ORDER BY normalized_name
            """
        )
    ).all()
    return [(row[0], int(row[1])) for row in rows]


def require_unique_normalized_names(connection) -> None:
    """Raise before the unique index is created if any normalized name still collides.

    The message names the groups so an operator can rename or merge them and
    run the migration again, instead of reading a raw unique-violation from
    Postgres with no hint about which catalog rows are involved.
    """
    conflicts = normalized_name_conflicts(connection)
    if not conflicts:
        return
    preview = ", ".join(f"{name!r} ({count})" for name, count in conflicts[:10])
    extra = f" and {len(conflicts) - 10} more" if len(conflicts) > 10 else ""
    raise RuntimeError(
        "Refusing to add a unique index on products.normalized_name: "
        f"{len(conflicts)} normalized name(s) still belong to more than one product "
        f"({preview}{extra}). Merge or rename those catalog rows, then run the migration again."
    )
