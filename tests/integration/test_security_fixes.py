"""Fixes that need a real database: readiness, safe file serving, input
validation on label edits and quantities, and preserving human decisions.

docker compose -f deploy/docker-compose.yml up -d postgres
flask db upgrade
pytest -m integration
"""

import io
import uuid
from datetime import date
from unittest.mock import Mock

import pytest

from app.extensions import db
from app.models import OrderItem, ProductLabel, Scan, SupplierOrder

pytestmark = pytest.mark.integration

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
HTML = b"<html><script>alert(document.cookie)</script></html>"


@pytest.fixture
def order_with_label(app):
    with app.app_context():
        order = SupplierOrder(
            blob_name="order.pdf", blob_url="https://example/order.pdf", raw_result={}, supplier_name="Test supplier"
        )
        db.session.add(order)
        db.session.flush()
        item = OrderItem(order_id=order.id, product_name="Milk 1L", quantity=5)
        db.session.add(item)
        db.session.flush()
        label = ProductLabel(
            order_id=order.id,
            blob_name="label.png",
            blob_url="https://example/label.png",
            raw_result={},
            product_name="Milk 1L",
            match_status="matched",
            matched_order_item_id=item.id,
        )
        db.session.add(label)
        db.session.commit()
        ids = {"order_id": order.id, "item_id": item.id, "label_id": label.id}

    yield ids

    with app.app_context():
        ProductLabel.query.filter_by(order_id=ids["order_id"]).delete()
        OrderItem.query.filter_by(order_id=ids["order_id"]).delete()
        SupplierOrder.query.filter_by(id=ids["order_id"]).delete()
        db.session.commit()


def label_url(ids, suffix=""):
    return f"/orders/{ids['order_id']}/labels/{ids['label_id']}{suffix}"


def get_label(app, ids):
    with app.app_context():
        return db.session.get(ProductLabel, ids["label_id"]).to_dict()


def test_readiness_probe_checks_the_database_without_a_key(anonymous_client):
    response = anonymous_client.get("/readyz")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_data_routes_refuse_anonymous_callers(anonymous_client):
    response = anonymous_client.get("/orders", headers={"Accept": "application/json"})

    assert response.status_code == 401


class TestStoredFilesAreServedSafely:
    @pytest.fixture
    def scan_id(self, app):
        with app.app_context():
            scan = Scan(
                source_filename="a.jpg",
                content_type="image/jpeg",
                size_bytes=1,
                blob_name="b",
                blob_url="u",
                raw_result={},
            )
            db.session.add(scan)
            db.session.commit()
            scan_id = scan.id
        yield scan_id
        with app.app_context():
            Scan.query.filter_by(id=scan_id).delete()
            db.session.commit()

    def _serve(self, app, client, monkeypatch, attribute, path, stored_type):
        storage = Mock()
        storage.download.return_value = (HTML, stored_type)
        monkeypatch.setattr(app, attribute, storage)
        return client.get(path)

    @pytest.mark.parametrize("stored_type", ["text/html", "image/svg+xml"])
    def test_unsafe_scan_image_is_a_download(self, app, client, monkeypatch, scan_id, stored_type):
        response = self._serve(app, client, monkeypatch, "blob_storage", f"/scans/{scan_id}/image", stored_type)

        assert response.mimetype == "application/octet-stream"
        assert response.headers["Content-Disposition"].startswith("attachment")
        assert response.headers["X-Content-Type-Options"] == "nosniff"

    def test_unsafe_order_document_is_a_download(self, app, client, monkeypatch, order_with_label):
        response = self._serve(
            app,
            client,
            monkeypatch,
            "order_blob_storage",
            f"/orders/{order_with_label['order_id']}/document",
            "text/html",
        )

        assert response.mimetype == "application/octet-stream"
        assert response.headers["X-Content-Type-Options"] == "nosniff"

    def test_unsafe_label_image_is_a_download(self, app, client, monkeypatch, order_with_label):
        response = self._serve(
            app, client, monkeypatch, "label_blob_storage", label_url(order_with_label, "/image"), "image/svg+xml"
        )

        assert response.mimetype == "application/octet-stream"
        assert response.headers["X-Content-Type-Options"] == "nosniff"

    def test_a_real_image_is_still_shown_inline(self, app, client, monkeypatch, scan_id):
        response = self._serve(app, client, monkeypatch, "blob_storage", f"/scans/{scan_id}/image", "image/jpeg")

        assert response.mimetype == "image/jpeg"
        assert response.headers["Content-Disposition"] == "inline"
        assert response.headers["X-Content-Type-Options"] == "nosniff"


class TestLabelPatchValidation:
    @pytest.mark.parametrize(
        "payload",
        [
            {"expiration_date": "not-a-date"},
            {"expiration_date": 20260101},
            {"product_name": ["a list"]},
            {"product_name": 42},
            {"lot_number": {"a": 1}},
            {"lot_number": "L" * 101},
            {"rematch": "yes"},
            [1, 2],
            "just a string",
        ],
    )
    def test_bad_input_is_400_and_changes_nothing(self, app, client, order_with_label, payload):
        before = get_label(app, order_with_label)

        response = client.patch(label_url(order_with_label), json=payload)

        assert response.status_code == 400
        assert response.is_json
        assert get_label(app, order_with_label) == before

    def test_non_json_body_is_400(self, client, order_with_label):
        response = client.patch(label_url(order_with_label), data="lot_number=x")

        assert response.status_code == 400

    def test_valid_edit_still_works(self, app, client, order_with_label):
        response = client.patch(
            label_url(order_with_label), json={"expiration_date": "2099-01-31", "lot_number": " L42 "}
        )

        assert response.status_code == 200
        label = get_label(app, order_with_label)
        assert label["expiration_date"] == "2099-01-31"
        assert label["lot_number"] == "L42"
        assert label["match_status"] == "matched"

    def test_null_clears_a_field(self, app, client, order_with_label):
        client.patch(label_url(order_with_label), json={"lot_number": "L1"})

        response = client.patch(label_url(order_with_label), json={"lot_number": None, "expiration_date": None})

        assert response.status_code == 200
        assert get_label(app, order_with_label)["lot_number"] is None


class TestHumanDecisionsSurviveEdits:
    def _reject(self, client, ids):
        response = client.post(
            f"/v2/orders/{ids['order_id']}/labels/{ids['label_id']}/resolve", json={"action": "reject"}
        )
        assert response.status_code == 200

    def test_editing_a_rejected_label_keeps_it_rejected(self, app, client, order_with_label):
        self._reject(client, order_with_label)

        response = client.patch(label_url(order_with_label), json={"lot_number": "L1"})

        assert response.status_code == 200
        assert get_label(app, order_with_label)["match_status"] == "rejected"

    def test_rematch_true_reruns_matching_on_request(self, app, client, order_with_label):
        self._reject(client, order_with_label)

        client.patch(label_url(order_with_label), json={"rematch": True})

        assert get_label(app, order_with_label)["match_status"] == "matched"

    def test_reject_is_stored_as_a_human_decision(self, app, client, order_with_label):
        self._reject(client, order_with_label)

        assert get_label(app, order_with_label)["manually_resolved"] is True

    def test_reassignment_survives_a_later_edit(self, app, client, order_with_label):
        with app.app_context():
            other = OrderItem(order_id=order_with_label["order_id"], product_name="Bread 500g", quantity=1)
            db.session.add(other)
            db.session.commit()
            other_id = str(other.id)

        response = client.post(
            f"/v2/orders/{order_with_label['order_id']}/labels/{order_with_label['label_id']}/resolve",
            json={"action": "reassign", "order_item_id": other_id},
        )

        assert response.status_code == 200
        assert response.get_json()["manually_resolved"] is True
        assert response.get_json()["matched_order_item_id"] == other_id

        # Any later edit used to re-run the matcher, which would put this
        # label back on Milk 1L — the line the name actually resembles.
        client.patch(label_url(order_with_label), json={"lot_number": "L9", "product_name": "Milk 1L"})

        label = get_label(app, order_with_label)
        assert label["matched_order_item_id"] == other_id
        assert label["lot_number"] == "L9"
        assert label["manually_resolved"] is True

        client.patch(label_url(order_with_label), json={"rematch": True})

        label = get_label(app, order_with_label)
        assert label["matched_order_item_id"] == str(order_with_label["item_id"])
        assert label["manually_resolved"] is False

    def test_an_automatic_match_still_follows_a_corrected_name(self, app, client, order_with_label):
        with app.app_context():
            other = OrderItem(order_id=order_with_label["order_id"], product_name="Bread 500g", quantity=1)
            db.session.add(other)
            db.session.commit()
            other_id = str(other.id)

        response = client.patch(label_url(order_with_label), json={"product_name": "Bread 500g"})

        assert response.status_code == 200
        label = get_label(app, order_with_label)
        assert label["matched_order_item_id"] == other_id
        assert label["manually_resolved"] is False

    def test_accepting_an_expired_label_is_not_rematched(self, app, client, order_with_label):
        with app.app_context():
            label = db.session.get(ProductLabel, order_with_label["label_id"])
            label.match_status = "expired"
            label.expiration_date = date(2000, 1, 1)
            db.session.commit()

        response = client.post(
            f"/v2/orders/{order_with_label['order_id']}/labels/{order_with_label['label_id']}/resolve",
            json={"action": "accept_anyway"},
        )

        assert response.status_code == 200
        assert response.get_json()["manually_resolved"] is True

        client.patch(label_url(order_with_label), json={"lot_number": "L2"})

        label = get_label(app, order_with_label)
        assert label["match_status"] == "accepted_expired"
        assert label["manually_resolved"] is True

    def test_rejected_label_leaves_the_order_incomplete(self, client, order_with_label):
        self._reject(client, order_with_label)

        response = client.get(f"/orders/{order_with_label['order_id']}", headers={"Accept": "application/json"})

        reconciliation = response.get_json()["reconciliation"]
        assert reconciliation["matched_items"] == 0
        assert len(reconciliation["missing_items"]) == 1

    def test_resolve_with_a_non_object_json_body_is_400(self, client, order_with_label):
        response = client.post(
            f"/v2/orders/{order_with_label['order_id']}/labels/{order_with_label['label_id']}/resolve", json=[1]
        )

        assert response.status_code == 400


class TestReceivedQuantity:
    def _accept(self, client, ids, value):
        return client.post(
            f"/v2/orders/{ids['order_id']}/labels/{ids['label_id']}/accept", data={"received_quantity": value}
        )

    @pytest.mark.parametrize("value", ["inf", "-inf", "nan", "NaN", "-3", "1e12", "abc"])
    def test_invalid_quantities_are_400_and_not_stored(self, app, client, order_with_label, value):
        response = self._accept(client, order_with_label, value)

        assert response.status_code == 400
        assert get_label(app, order_with_label)["received_quantity"] is None

    @pytest.mark.parametrize(("value", "stored"), [("0", 0.0), ("12", 12.0), ("2.5", 2.5)])
    def test_valid_quantities_are_stored(self, app, client, order_with_label, value, stored):
        response = self._accept(client, order_with_label, value)

        assert response.status_code == 302
        assert get_label(app, order_with_label)["received_quantity"] == stored

    def test_blank_quantity_leaves_it_unchanged(self, app, client, order_with_label):
        assert self._accept(client, order_with_label, "").status_code == 302
        assert get_label(app, order_with_label)["received_quantity"] is None


class TestLabelUploadValidation:
    @pytest.mark.parametrize("path_suffix", ["/v2/orders/{order_id}/labels/scan", "/orders/{order_id}/labels/scan"])
    @pytest.mark.parametrize(("data", "filename"), [(HTML, "evil.html"), (HTML, "evil.png"), (b"", "empty.jpg")])
    def test_bad_label_files_never_reach_azure(
        self, app, client, monkeypatch, order_with_label, path_suffix, data, filename
    ):
        analyzer, storage = Mock(), Mock()
        monkeypatch.setattr(app, "document_intelligence", analyzer)
        monkeypatch.setattr(app, "label_blob_storage", storage)

        path = path_suffix.format(order_id=order_with_label["order_id"])
        response = client.post(path, data={"image": (io.BytesIO(data), filename)})

        assert response.status_code == 400
        analyzer.analyze_label.assert_not_called()
        storage.upload.assert_not_called()

    def test_a_genuine_image_is_stored_with_its_sniffed_type(self, app, client, monkeypatch, order_with_label):
        analyzer, storage = Mock(), Mock()
        analyzer.analyze_label.return_value = {"pages": []}
        storage.upload.return_value = (f"{uuid.uuid4().hex}.png", "https://example/label.png")
        monkeypatch.setattr(app, "document_intelligence", analyzer)
        monkeypatch.setattr(app, "label_blob_storage", storage)

        response = client.post(
            f"/orders/{order_with_label['order_id']}/labels/scan",
            data={"image": (io.BytesIO(PNG), "label.png", "text/html")},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        assert storage.upload.call_args.args[2] == "image/png"
