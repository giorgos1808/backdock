"""Upload failures, catalogue matching, and the indexes behind them.

Needs the migrated database:

    docker compose -f deploy/docker-compose.yml up -d postgres
    flask db upgrade
    pytest -m integration tests/integration/test_medium_fixes.py
"""

import io
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from azure.core.exceptions import HttpResponseError, ServiceRequestError
from flask import g
from sqlalchemy import event, text

from app.extensions import db
from app.models import OrderItem, Product, ProductForecast, ProductLabel, Scan, SupplierOrder
from app.services.products import (
    merge_duplicate_normalized_names,
    require_unique_normalized_names,
    resolve_product,
)
from app.services.text import match_key
from tests.unit.test_model_indexes import HOT_INDEXES

pytestmark = pytest.mark.integration

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PDF = b"%PDF-1.7\n" + b"\x00" * 32


def _invoice(vendor="Acme", number="PO-1", code="C1", description="Milk 1L"):
    return {
        "documents": [
            {
                "fields": {
                    "VendorName": {"valueString": vendor},
                    "InvoiceId": {"valueString": number},
                    "Items": {
                        "valueArray": [
                            {
                                "valueObject": {
                                    "Description": {"valueString": description},
                                    "ProductCode": {"valueString": code},
                                    "Quantity": {"valueNumber": 2},
                                    "UnitPrice": {"valueNumber": 1.5},
                                }
                            }
                        ]
                    },
                }
            }
        ]
    }


def _label_result(product_name, lot):
    return {"pages": [{"lines": [{"content": product_name}, {"content": f"LOT {lot}"}]}]}


@pytest.fixture
def order_id(app):
    with app.app_context():
        order = SupplierOrder(
            blob_name="order.pdf",
            blob_url="https://example/order.pdf",
            raw_result={},
            supplier_name="Test supplier",
        )
        db.session.add(order)
        db.session.commit()
        order_id = order.id
    yield order_id
    with app.app_context():
        ProductLabel.query.filter_by(order_id=order_id).delete()
        OrderItem.query.filter_by(order_id=order_id).delete()
        SupplierOrder.query.filter_by(id=order_id).delete()
        db.session.commit()


def _delete_order(app, order_id):
    with app.app_context():
        product_ids = [row[0] for row in db.session.query(OrderItem.product_id).filter_by(order_id=order_id)]
        ProductLabel.query.filter_by(order_id=order_id).delete()
        OrderItem.query.filter_by(order_id=order_id).delete()
        SupplierOrder.query.filter_by(id=order_id).delete()
        if product_ids:
            Product.query.filter(Product.id.in_(product_ids)).delete(synchronize_session=False)
        db.session.commit()


def _delete_named_products(app, names):
    with app.app_context():
        products = Product.query.filter(Product.canonical_name.in_(names)).all()
        ids = [product.id for product in products]
        if not ids:
            return
        OrderItem.query.filter(OrderItem.product_id.in_(ids)).update(
            {OrderItem.product_id: None}, synchronize_session=False
        )
        ProductLabel.query.filter(ProductLabel.product_id.in_(ids)).update(
            {ProductLabel.product_id: None}, synchronize_session=False
        )
        ProductForecast.query.filter(ProductForecast.product_id.in_(ids)).delete(synchronize_session=False)
        Product.query.filter(Product.id.in_(ids)).delete(synchronize_session=False)
        db.session.commit()


class TestUploadFailures:
    def test_long_order_fields_are_stored(self, app, client, monkeypatch):
        description = f"zztest-order-{uuid.uuid4().hex}"
        analyzer, storage = Mock(), Mock()
        analyzer.analyze_invoice.return_value = _invoice(
            vendor="  " + "S" * 300,
            number="N" * 150,
            code="C" * 150,
            description=description,
        )
        storage.upload.return_value = ("order-blob", "https://example/order")
        monkeypatch.setattr(app, "document_intelligence", analyzer)
        monkeypatch.setattr(app, "order_blob_storage", storage)

        response = client.post(
            "/orders/scan",
            data={"document": (io.BytesIO(PDF), "order.pdf")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        body = response.get_json()
        assert body["supplier_name"] == "S" * 255
        assert body["order_number"] == "N" * 100
        assert body["items"][0]["product_code"] == "C" * 100
        assert body["items"][0]["product_name"] == description
        _delete_order(app, uuid.UUID(body["id"]))
        _delete_named_products(app, [description])

    def test_long_lot_number_is_stored(self, app, client, monkeypatch, order_id):
        product_name = f"zztest-label-{uuid.uuid4().hex}"
        analyzer, storage = Mock(), Mock()
        analyzer.analyze_label.return_value = _label_result(product_name, "B" * 150)
        storage.upload.return_value = ("label-blob", "https://example/label")
        monkeypatch.setattr(app, "document_intelligence", analyzer)
        monkeypatch.setattr(app, "label_blob_storage", storage)

        response = client.post(
            f"/orders/{order_id}/labels/scan",
            data={"image": (io.BytesIO(PNG), "label.png")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        body = response.get_json()
        assert body["lot_number"] == "B" * 100
        assert body["product_name"] == product_name
        _delete_named_products(app, [product_name])

    def test_long_scan_filename_is_stored_and_the_blob_keeps_the_original(self, app, client, monkeypatch):
        long_name = "a" * 300 + ".png"
        analyzer, storage = Mock(), Mock()
        analyzer.analyze.return_value = {}
        storage.upload.return_value = ("scan-blob", "https://example/scan")
        monkeypatch.setattr(app, "vision_analyzer", analyzer)
        monkeypatch.setattr(app, "blob_storage", storage)

        response = client.post(
            "/scan",
            data={"image": (io.BytesIO(PNG), long_name)},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        scan_id = uuid.UUID(response.get_json()["id"])
        with app.app_context():
            scan = db.session.get(Scan, scan_id)
            assert scan.source_filename == long_name[:255]
            Scan.query.filter_by(id=scan_id).delete()
            db.session.commit()
        assert storage.upload.call_args.args[1] == long_name

    def test_order_commit_failure_rolls_back_and_deletes_the_blob(self, app, client, monkeypatch):
        description = f"zztest-fail-{uuid.uuid4().hex}"
        analyzer, storage = Mock(), Mock()
        analyzer.analyze_invoice.return_value = _invoice(description=description)
        storage.upload.return_value = ("orphan-order", "https://example/" + "u" * 2000)
        monkeypatch.setattr(app, "document_intelligence", analyzer)
        monkeypatch.setattr(app, "order_blob_storage", storage)

        response = client.post(
            "/orders/scan",
            data={"document": (io.BytesIO(PDF), "order.pdf")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 500
        assert response.is_json
        assert response.get_json()["error"] == "Could not save the order"
        assert "<html" not in response.get_data(as_text=True).lower()
        storage.delete.assert_called_once_with("orphan-order")
        with app.app_context():
            assert SupplierOrder.query.filter_by(blob_name="orphan-order").count() == 0
            assert Product.query.filter_by(canonical_name=description).count() == 0
        assert client.get("/readyz").status_code == 200

    def test_label_commit_failure_deletes_the_blob(self, app, client, monkeypatch, order_id):
        analyzer, storage = Mock(), Mock()
        analyzer.analyze_label.return_value = _label_result("zztest-label-fail", "LOT1")
        storage.upload.return_value = ("orphan-label", "https://example/" + "u" * 2000)
        monkeypatch.setattr(app, "document_intelligence", analyzer)
        monkeypatch.setattr(app, "label_blob_storage", storage)

        response = client.post(
            f"/orders/{order_id}/labels/scan",
            data={"image": (io.BytesIO(PNG), "label.png")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 500
        assert response.is_json
        assert response.get_json()["error"] == "Could not save the label"
        storage.delete.assert_called_once_with("orphan-label")
        with app.app_context():
            assert ProductLabel.query.filter_by(blob_name="orphan-label").count() == 0

    def test_scan_commit_failure_deletes_the_blob(self, app, client, monkeypatch):
        analyzer, storage = Mock(), Mock()
        analyzer.analyze.return_value = {}
        storage.upload.return_value = ("orphan-scan", "https://example/" + "u" * 2000)
        monkeypatch.setattr(app, "vision_analyzer", analyzer)
        monkeypatch.setattr(app, "blob_storage", storage)

        response = client.post(
            "/scan",
            data={"image": (io.BytesIO(PNG), "scan.png")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 500
        assert response.is_json
        assert response.get_json()["error"] == "Could not save the scan"
        storage.delete.assert_called_once_with("orphan-scan")
        with app.app_context():
            assert Scan.query.filter_by(blob_name="orphan-scan").count() == 0
        assert client.get("/readyz").status_code == 200

    def test_storage_errors_are_json_and_leave_no_row(self, app, client, monkeypatch):
        analyzer, storage = Mock(), Mock()
        analyzer.analyze_invoice.return_value = _invoice()
        storage.upload.side_effect = ServiceRequestError("storage down")
        monkeypatch.setattr(app, "document_intelligence", analyzer)
        monkeypatch.setattr(app, "order_blob_storage", storage)

        response = client.post(
            "/orders/scan",
            data={"document": (io.BytesIO(PDF), "order.pdf")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 502
        assert response.is_json
        assert response.get_json()["error"] == "Azure Storage request failed"
        assert "<html" not in response.get_data(as_text=True).lower()
        storage.delete.assert_not_called()

    def test_v2_storage_error_is_json_when_asked(self, app, client, monkeypatch):
        analyzer, storage = Mock(), Mock()
        analyzer.analyze_invoice.return_value = _invoice()
        storage.upload.side_effect = ServiceRequestError("storage down")
        monkeypatch.setattr(app, "document_intelligence", analyzer)
        monkeypatch.setattr(app, "order_blob_storage", storage)

        response = client.post(
            "/v2/orders/scan",
            data={"document": (io.BytesIO(PDF), "order.pdf")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 502
        assert response.is_json
        assert response.get_json()["error"] == "Azure Storage request failed"

    def test_document_intelligence_failure_is_not_reported_as_storage(self, app, client, monkeypatch):
        analyzer, storage = Mock(), Mock()
        analyzer.analyze_invoice.side_effect = HttpResponseError(message="nope")
        monkeypatch.setattr(app, "document_intelligence", analyzer)
        monkeypatch.setattr(app, "order_blob_storage", storage)

        response = client.post(
            "/orders/scan",
            data={"document": (io.BytesIO(PDF), "order.pdf")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 502
        assert response.get_json()["error"] == "Azure Document Intelligence request failed"
        storage.upload.assert_not_called()

    def test_a_delete_failure_still_returns_the_database_error(self, app, client, monkeypatch):
        analyzer, storage = Mock(), Mock()
        analyzer.analyze.return_value = {}
        storage.upload.return_value = ("stuck-blob", "https://example/" + "u" * 2000)
        storage.delete.side_effect = ServiceRequestError("delete failed")
        monkeypatch.setattr(app, "vision_analyzer", analyzer)
        monkeypatch.setattr(app, "blob_storage", storage)

        response = client.post(
            "/scan",
            data={"image": (io.BytesIO(PNG), "scan.png")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 500
        assert response.get_json()["error"] == "Could not save the scan"
        storage.delete.assert_called_once_with("stuck-blob")


class TestProductResolution:
    def test_catalog_is_loaded_once_per_context(self, app):
        names = [f"zztest-once-{uuid.uuid4().hex}" for _ in range(4)]
        selects = []

        def before_cursor(conn, cursor, statement, parameters, context, executemany):
            sql = " ".join(statement.lower().split())
            if sql.startswith("select") and " from products" in sql:
                selects.append(sql)

        with app.app_context():
            event.listen(db.engine, "before_cursor_execute", before_cursor)
            try:
                for name in names:
                    resolve_product(name)
                assert len(selects) == 1
            finally:
                event.remove(db.engine, "before_cursor_execute", before_cursor)
                db.session.rollback()
        _delete_named_products(app, names)

    def test_exact_and_fuzzy_names_reuse_one_product(self, app):
        token = uuid.uuid4().hex
        names = [
            f"zztest {token} Organic Tomato Sauce",
            f"ZZTEST {token} organic tomato sauce",
            f"zztest {token} Tomato Sauce Organic",
            f"zztest {token} Laundry Detergent 2L",
        ]
        with app.app_context():
            first = resolve_product(names[0])
            same_key = resolve_product(names[1])
            reordered = resolve_product(names[2])
            other = resolve_product(names[3])
            db.session.commit()
            assert same_key.id == first.id
            assert reordered.id == first.id
            assert other.id != first.id
            assert Product.query.filter(Product.canonical_name.in_(names)).count() == 2
        _delete_named_products(app, names)

    def test_greek_casing_is_the_same_product(self, app):
        with app.app_context():
            first = resolve_product("zztest Γάλα πλήρες")
            second = resolve_product("zztest ΓΑΛΑ ΠΛΗΡΕΣ")
            db.session.commit()
            assert second.id == first.id
        _delete_named_products(app, ["zztest Γάλα πλήρες", "zztest ΓΑΛΑ ΠΛΗΡΕΣ"])

    def test_insert_outside_resolve_product_still_sets_the_key(self, app):
        name = f"zztest-event-{uuid.uuid4().hex}"
        with app.app_context():
            product = Product(canonical_name=name)
            db.session.add(product)
            db.session.flush()
            assert product.normalized_name == match_key(name)
            db.session.rollback()

    def test_concurrent_insert_returns_the_winner_and_keeps_the_order(self, app):
        name = f"zztest-race-{uuid.uuid4().hex}"
        with app.app_context():
            first = resolve_product(name)
            db.session.commit()
            order = SupplierOrder(blob_name="b", blob_url="https://example/b", raw_result={}, supplier_name="Race")
            db.session.add(order)
            db.session.flush()
            order_id = order.id
            g._product_catalog = {"products": [], "by_key": {}, "choices": {}}
            second = resolve_product(name.upper())
            assert second.id == first.id
            db.session.commit()
            assert db.session.get(SupplierOrder, order_id) is not None
            assert Product.query.filter_by(normalized_name=match_key(name)).count() == 1
            SupplierOrder.query.filter_by(id=order_id).delete()
            db.session.commit()
        _delete_named_products(app, [name])

    def test_duplicate_rows_are_merged_and_a_collision_is_named(self, app):
        key = f"zztest merge {uuid.uuid4().hex}"
        norm = match_key(key)
        older, newer = uuid.uuid4(), uuid.uuid4()
        now = datetime.now(UTC)
        with app.app_context():
            connection = db.engine.connect()
            transaction = connection.begin()
            try:
                connection.execute(text("DROP INDEX IF EXISTS uq_products_normalized_name"))
                for product_id, canonical, created in (
                    (older, key, now - timedelta(days=1)),
                    (newer, key.upper(), now),
                ):
                    connection.execute(
                        text(
                            """
                            INSERT INTO products (id, canonical_name, normalized_name, created_at)
                            VALUES (:id, :name, :norm, :created)
                            """
                        ),
                        {"id": product_id, "name": canonical, "norm": norm, "created": created},
                    )
                with pytest.raises(RuntimeError, match="Refusing to add a unique index"):
                    require_unique_normalized_names(connection)

                order_id, item_id, label_id, forecast_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
                connection.execute(
                    text(
                        """
                        INSERT INTO supplier_orders (id, blob_name, blob_url, raw_result, created_at)
                        VALUES (:id, 'b', 'https://example/b', CAST('{}' AS jsonb), :created)
                        """
                    ),
                    {"id": order_id, "created": now},
                )
                connection.execute(
                    text(
                        """
                        INSERT INTO order_items (id, order_id, product_id, product_name)
                        VALUES (:id, :order_id, :product_id, 'item')
                        """
                    ),
                    {"id": item_id, "order_id": order_id, "product_id": newer},
                )
                connection.execute(
                    text(
                        """
                        INSERT INTO product_labels (
                            id, product_id, blob_name, blob_url, raw_result, match_status,
                            manually_resolved, created_at
                        )
                        VALUES (
                            :id, :product_id, 'l', 'https://example/l', CAST('{}' AS jsonb),
                            'unmatched', false, :created
                        )
                        """
                    ),
                    {"id": label_id, "product_id": newer, "created": now},
                )
                connection.execute(
                    text(
                        """
                        INSERT INTO product_forecasts (id, product_id, predicted_quantity, method, predicted_at)
                        VALUES (:id, :product_id, 1.5, 'baseline', :created)
                        """
                    ),
                    {"id": forecast_id, "product_id": newer, "created": now},
                )

                with pytest.raises(RuntimeError, match=norm):
                    require_unique_normalized_names(connection)

                assert merge_duplicate_normalized_names(connection) == 1
                require_unique_normalized_names(connection)
                keeper = connection.execute(
                    text("SELECT id FROM products WHERE normalized_name = :norm"),
                    {"norm": norm},
                ).scalar_one()
                assert keeper == older
                for table, row_id in (
                    ("order_items", item_id),
                    ("product_labels", label_id),
                    ("product_forecasts", forecast_id),
                ):
                    pointed = connection.execute(
                        text(f"SELECT product_id FROM {table} WHERE id = :id"),
                        {"id": row_id},
                    ).scalar_one()
                    assert pointed == older
            finally:
                transaction.rollback()
                connection.close()


class TestIndexes:
    def test_declared_indexes_exist(self, app):
        with app.app_context():
            present = set(
                db.session.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")).scalars()
            )
            definition = db.session.execute(
                text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_products_normalized_name'")
            ).scalar_one()

        assert HOT_INDEXES <= present
        assert "UNIQUE" in definition.upper()
        assert "normalized_name" in definition
        assert "<>" in definition
