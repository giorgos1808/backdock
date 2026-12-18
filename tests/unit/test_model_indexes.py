"""The Index() declarations are the source of truth the migrations copy.

Kept here, with no database, so a model change that forgets its index fails
even when migrations have not been applied.
"""

from app.models import OrderItem, Product, ProductForecast, ProductLabel, Scan, SupplierOrder

HOT_INDEXES = {
    "ix_order_items_order_id",
    "ix_order_items_product_id",
    "ix_product_labels_order_id",
    "ix_product_labels_product_id",
    "ix_product_labels_match_status",
    "ix_product_labels_created_at",
    "ix_product_forecasts_product_id_predicted_at",
    "ix_product_forecasts_predicted_at",
    "ix_supplier_orders_created_at",
    "ix_supplier_orders_supplier_name",
    "ix_scans_created_at",
    "uq_products_normalized_name",
}


def test_hot_indexes_are_declared_on_the_models():
    declared = set()
    for model in (OrderItem, Product, ProductForecast, ProductLabel, Scan, SupplierOrder):
        declared.update(index.name for index in model.__table__.indexes)

    assert HOT_INDEXES <= declared


def test_normalized_name_index_is_unique_and_skips_empty_keys():
    index = next(index for index in Product.__table__.indexes if index.name == "uq_products_normalized_name")

    assert index.unique is True
    assert "normalized_name" in str(index.dialect_options["postgresql"]["where"])
