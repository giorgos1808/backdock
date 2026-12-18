"""v2 uploads and exception actions stay on the form when they fail.

Needs Postgres. Azure is never called: extraction is patched to raise, and
the raised text must not show up in the HTML. v1 ``POST /scan`` still returns
its JSON body, and that body does not include Azure's exception text.
"""

import io
from datetime import UTC, datetime
from html import unescape
from unittest.mock import patch
from urllib.parse import unquote

import pytest
from azure.core.exceptions import HttpResponseError

from app.extensions import db
from app.models import OrderItem, ProductLabel, SupplierOrder
from app.routes.v2 import (
    RESOLVE_ACCEPT_EXPIRED_ONLY,
    RESOLVE_BAD_ACTION,
    RESOLVE_BAD_LINE,
    RESOLVE_UNDO_HANDLED_ONLY,
    UPLOAD_BAD_IMAGE_TYPE,
    UPLOAD_BAD_ORDER_TYPE,
    UPLOAD_IMAGE_FAILED,
    UPLOAD_LABEL_FAILED,
    UPLOAD_MISSING_FILE,
    UPLOAD_ORDER_FAILED,
    UPLOAD_TOO_LARGE,
)

pytestmark = pytest.mark.integration

AZURE_LEAK = "zz-azure-exc-9f3c-do-not-render"
BROWSER = {"Accept": "text/html"}
JSON_HEADERS = {"Accept": "application/json"}
MISSING_LABEL = "00000000-0000-0000-0000-000000000000"
FAR_FUTURE = datetime(2099, 6, 1, tzinfo=UTC)


def _assert_inline(response, message, *, status):
    assert response.status_code == status
    assert response.is_json is False
    assert response.mimetype == "text/html"
    page = response.get_data(as_text=True)
    text = unescape(page)
    assert 'role="alert"' in page
    assert message in text
    assert AZURE_LEAK not in text
    assert "HttpResponseError" not in text
    assert "<title>400 Bad Request</title>" not in page
    assert "<title>413 Request Entity Too Large</title>" not in page
    assert "<title>502 Bad Gateway</title>" not in page
    return text


def _azure_error():
    exc = HttpResponseError(message=AZURE_LEAK)
    assert AZURE_LEAK in str(exc)
    return exc


def _oversized():
    return io.BytesIO(b"x" * (11 * 1024 * 1024))


@pytest.fixture
def scanned_order(app):
    with app.app_context():
        order = SupplierOrder(
            supplier_name="Upload Foods",
            order_number="UP-1",
            blob_name="upload-foods.pdf",
            blob_url="https://blob.example/upload-foods.pdf",
            raw_result={},
            created_at=FAR_FUTURE,
        )
        db.session.add(order)
        db.session.flush()
        item = OrderItem(order_id=order.id, product_name="Yogurt", quantity=2)
        db.session.add(item)
        db.session.flush()
        unmatched = ProductLabel(
            order_id=order.id,
            blob_name="unmatched.jpg",
            blob_url="https://blob.example/unmatched.jpg",
            raw_result={},
            product_name="Unmatched Yogurt",
            match_status="unmatched",
            match_score=12,
            created_at=FAR_FUTURE,
        )
        expired = ProductLabel(
            order_id=order.id,
            blob_name="expired.jpg",
            blob_url="https://blob.example/expired.jpg",
            raw_result={},
            product_name="Expired Yogurt",
            match_status="expired",
            created_at=FAR_FUTURE,
        )
        db.session.add_all([unmatched, expired])
        db.session.commit()
        ids = {
            "order": order.id,
            "item": item.id,
            "unmatched": unmatched.id,
            "expired": expired.id,
        }

    yield ids

    with app.app_context():
        ProductLabel.query.filter(ProductLabel.order_id == ids["order"]).delete(synchronize_session=False)
        OrderItem.query.filter(OrderItem.order_id == ids["order"]).delete(synchronize_session=False)
        SupplierOrder.query.filter(SupplierOrder.id == ids["order"]).delete(synchronize_session=False)
        db.session.commit()


def test_empty_uploads_rerender_the_same_form(client, scanned_order):
    order_id = scanned_order["order"]
    cases = [
        ("/v2/orders/scan", {}, "Scan — Backdock", 'id="cam-form"'),
        ("/v2/scan/image", {}, "Scan — Backdock", 'id="cam-form"'),
        ("/v2/desktop/orders/scan", {}, "Scan an order — Backdock", 'id="desktop-order-upload"'),
        (f"/v2/orders/{order_id}/labels/scan", {}, "Scan — Backdock", "Upload Foods"),
    ]
    for path, data, title, marker in cases:
        response = client.post(path, data=data, headers=BROWSER)
        text = _assert_inline(response, UPLOAD_MISSING_FILE, status=400)
        assert title in text
        assert marker in text
        assert "Extracting the document…" in response.get_data(as_text=True)


def test_unsupported_types_rerender_with_a_file_type_message(client, scanned_order):
    order_id = scanned_order["order"]
    order_cases = [
        ("/v2/orders/scan", "document", UPLOAD_BAD_ORDER_TYPE),
        ("/v2/desktop/orders/scan", "document", UPLOAD_BAD_ORDER_TYPE),
    ]
    image_cases = [
        ("/v2/scan/image", "image", UPLOAD_BAD_IMAGE_TYPE),
        (f"/v2/orders/{order_id}/labels/scan", "image", UPLOAD_BAD_IMAGE_TYPE),
    ]
    for path, field, message in order_cases + image_cases:
        response = client.post(
            path,
            data={field: (io.BytesIO(b"notes"), "notes.txt")},
            headers=BROWSER,
        )
        text = _assert_inline(response, message, status=400)
        if "labels/scan" in path:
            assert "Upload Foods" in text


def test_azure_failures_rerender_without_the_exception_text(client, app, scanned_order):
    order_id = scanned_order["order"]
    exc = _azure_error()
    cases = [
        ("/v2/orders/scan", "document", "order.pdf", "app.routes.v2.create_order_from_upload", UPLOAD_ORDER_FAILED),
        (
            "/v2/desktop/orders/scan",
            "document",
            "order.pdf",
            "app.routes.v2.create_order_from_upload",
            UPLOAD_ORDER_FAILED,
        ),
        ("/v2/scan/image", "image", "crate.jpg", "app.routes.v2.create_scan_from_upload", UPLOAD_IMAGE_FAILED),
        (
            f"/v2/orders/{order_id}/labels/scan",
            "image",
            "label.jpg",
            "app.routes.v2.create_label_from_upload",
            UPLOAD_LABEL_FAILED,
        ),
    ]

    with app.app_context():
        orders_before = SupplierOrder.query.count()
        labels_before = ProductLabel.query.count()

    for path, field, filename, target, message in cases:
        with patch(target, side_effect=exc):
            response = client.post(
                path,
                data={field: (io.BytesIO(b"file-bytes"), filename)},
                headers=BROWSER,
            )
        _assert_inline(response, message, status=502)

    with app.app_context():
        assert SupplierOrder.query.count() == orders_before
        assert ProductLabel.query.count() == labels_before


@pytest.mark.parametrize(
    "path",
    [
        "/v2/orders/scan",
        "/v2/scan/image",
        "/v2/desktop/orders/scan",
    ],
)
def test_oversized_v2_uploads_rerender_the_form(client, path):
    field = "image" if path.endswith("/image") else "document"
    name = "big.jpg" if field == "image" else "big.pdf"

    response = client.post(path, data={field: (_oversized(), name)}, headers=BROWSER)

    text = _assert_inline(response, UPLOAD_TOO_LARGE, status=413)
    if "desktop" in path:
        assert 'id="desktop-order-upload"' in text
    else:
        assert 'id="cam-form"' in text


def test_oversized_label_upload_rerenders_that_orders_camera(client, scanned_order):
    order_id = scanned_order["order"]

    response = client.post(
        f"/v2/orders/{order_id}/labels/scan",
        data={"image": (_oversized(), "big.jpg")},
        headers=BROWSER,
    )

    text = _assert_inline(response, UPLOAD_TOO_LARGE, status=413)
    assert "Upload Foods" in text
    assert "UP-1" in text


def test_v1_scan_returns_json_without_azure_exception_text(client):
    with patch("app.routes.scans.create_scan_from_upload", side_effect=_azure_error()):
        response = client.post(
            "/scan",
            data={"image": (io.BytesIO(b"\xff\xd8\xff"), "crate.jpg")},
            headers=JSON_HEADERS,
        )

    assert response.status_code == 502
    assert response.is_json
    body = response.get_json()
    assert body["error"] == "Azure Image Analysis request failed"
    assert "details" not in body
    assert AZURE_LEAK not in response.get_data(as_text=True)


def test_v1_oversize_is_still_413_and_not_the_v2_form(client):
    response = client.post("/scan", data={"image": (_oversized(), "big.jpg")})

    assert response.status_code == 413
    assert UPLOAD_TOO_LARGE not in response.get_data(as_text=True)
    assert 'id="cam-form"' not in response.get_data(as_text=True)


def test_browser_resolve_failure_rerenders_the_exception(client, app, scanned_order):
    order_id = scanned_order["order"]
    label_id = scanned_order["unmatched"]
    url = f"/v2/orders/{order_id}/labels/{label_id}/resolve?return_to=/v2/dashboard&scope=queue"

    response = client.post(url, data={"action": "nope"}, headers=BROWSER)

    text = _assert_inline(response, RESOLVE_BAD_ACTION, status=400)
    assert "Exception — Backdock" in text
    assert "No matching line found" in text
    assert "Unmatched Yogurt" in text
    assert "return_to=/v2/dashboard" in unquote(text)
    assert "scope=queue" in text
    assert "'action' must be one of" not in text
    with app.app_context():
        assert db.session.get(ProductLabel, label_id).match_status == "unmatched"


def test_browser_resolve_rejects_the_wrong_action_for_the_label(client, app, scanned_order):
    order_id = scanned_order["order"]
    label_id = scanned_order["unmatched"]
    url = f"/v2/orders/{order_id}/labels/{label_id}/resolve"

    marked = client.post(url, data={"action": "accept_anyway"}, headers=BROWSER)
    _assert_inline(marked, RESOLVE_ACCEPT_EXPIRED_ONLY, status=409)

    undone = client.post(url, data={"action": "undo"}, headers=BROWSER)
    _assert_inline(undone, RESOLVE_UNDO_HANDLED_ONLY, status=409)

    reassigned = client.post(url, data={"action": "reassign", "order_item_id": "not-a-line"}, headers=BROWSER)
    _assert_inline(reassigned, RESOLVE_BAD_LINE, status=400)

    with app.app_context():
        assert db.session.get(ProductLabel, label_id).match_status == "unmatched"


def test_browser_resolve_success_redirects_instead_of_returning_json(client, app, scanned_order):
    order_id = scanned_order["order"]
    label_id = scanned_order["unmatched"]
    item_id = scanned_order["item"]

    rejected = client.post(
        f"/v2/orders/{order_id}/labels/{label_id}/resolve",
        data={"action": "reject"},
        headers=BROWSER,
    )
    assert rejected.status_code == 302
    assert rejected.is_json is False
    assert f"/v2/orders/{order_id}/labels/{label_id}/exception" in rejected.headers["Location"]
    followed = client.get(rejected.headers["Location"])
    assert "Rejected and flagged to supplier." in followed.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(ProductLabel, label_id).match_status == "rejected"

    # Undo back to unmatched so reassign starts from the open exception.
    restored = client.post(
        f"/v2/orders/{order_id}/labels/{label_id}/resolve",
        data={"action": "undo"},
        headers=BROWSER,
    )
    assert restored.status_code == 302

    reassigned = client.post(
        f"/v2/orders/{order_id}/labels/{label_id}/resolve",
        data={"action": "reassign", "order_item_id": str(item_id)},
        headers=BROWSER,
    )
    assert reassigned.status_code == 302
    assert reassigned.is_json is False
    assert reassigned.headers["Location"].endswith(f"/v2/orders/{order_id}")
    with app.app_context():
        label = db.session.get(ProductLabel, label_id)
        assert label.match_status == "matched"
        assert label.matched_order_item_id == item_id


def test_json_resolve_keeps_its_error_contract(client, app, scanned_order):
    order_id = scanned_order["order"]
    label_id = scanned_order["unmatched"]
    url = f"/v2/orders/{order_id}/labels/{label_id}/resolve"

    invalid = client.post(url, data={"action": "nope"}, headers=JSON_HEADERS)
    assert invalid.status_code == 400
    assert invalid.get_json()["error"] == (
        "'action' must be one of ['accept_anyway', 'reassign', 'reject', 'undo']"
    )

    expired_only = client.post(url, json={"action": "accept_anyway"})
    assert expired_only.status_code == 409
    assert expired_only.get_json()["error"] == "'accept_anyway' only applies to an expired label"

    undo = client.post(url, data={"action": "undo"}, headers={"X-Requested-With": "XMLHttpRequest"})
    assert undo.status_code == 409
    assert undo.is_json
    assert undo.get_json()["error"] == "'undo' only applies to a rejected or marked-down label"

    bad_line = client.post(url, json={"action": "reassign", "order_item_id": "not-a-line"})
    assert bad_line.status_code == 400
    assert bad_line.get_json()["error"] == "'order_item_id' must reference a line item on this order"

    missing = client.post(
        f"/v2/orders/{order_id}/labels/{MISSING_LABEL}/resolve",
        json={"action": "reject"},
    )
    assert missing.status_code == 404
    assert missing.get_json()["error"] == "Label not found"

    browser_missing = client.post(
        f"/v2/orders/{order_id}/labels/{MISSING_LABEL}/resolve",
        data={"action": "reject"},
        headers=BROWSER,
    )
    assert browser_missing.status_code == 404
    assert browser_missing.is_json is False

    saved = client.post(url, json={"action": "reject"})
    assert saved.status_code == 200
    assert saved.is_json
    assert saved.get_json()["match_status"] == "rejected"
    with app.app_context():
        assert db.session.get(ProductLabel, label_id).match_status == "rejected"
