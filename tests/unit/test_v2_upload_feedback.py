"""Loading-state markup and upload rejection, without Postgres.

Full-page re-renders that read orders and labels are covered in
``tests/integration/test_v2_upload_feedback.py``.
"""

import io
from contextlib import contextmanager
from html import unescape
from unittest.mock import MagicMock, patch

from azure.core.exceptions import HttpResponseError

from app.routes.v2 import (
    UPLOAD_BAD_IMAGE_TYPE,
    UPLOAD_BAD_ORDER_TYPE,
    UPLOAD_IMAGE_FAILED,
    UPLOAD_MISSING_FILE,
    UPLOAD_ORDER_FAILED,
    UPLOAD_TOO_LARGE,
    _take_upload,
    _wants_json,
)
from tests.conftest import TEST_API_KEY

AZURE_LEAK = "zz-azure-exc-9f3c-do-not-render"
EXTRACTING = "Extracting the document…"


def _empty_query():
    query = MagicMock(name="empty-query")
    for method in ("filter", "filter_by", "order_by", "limit"):
        getattr(query, method).return_value = query
    query.count.return_value = 0
    return query


@contextmanager
def _stub_desktop_queries():
    with (
        patch("app.routes.v2.SupplierOrder.query", new=_empty_query()),
        patch("app.routes.v2.ProductLabel.query", new=_empty_query()),
    ):
        yield


def _assert_extracting_listener(html: str) -> None:
    assert 'addEventListener("submit"' in html
    assert 'setAttribute("aria-busy", "true")' in html
    assert "submitBtn.disabled = true" in html
    assert EXTRACTING in html
    assert "event.preventDefault()" in html
    # `var status` binds window.status and never updates the element.
    assert "var uploadStatus" in html
    assert f'uploadStatus.textContent = "{EXTRACTING}"' in html


def test_browser_form_is_not_a_json_client(app):
    with app.test_request_context(
        "/v2/orders/x/labels/y/resolve",
        method="POST",
        data={"action": "reject"},
        headers={"Accept": "text/html"},
    ):
        assert _wants_json() is False

    with app.test_request_context(
        "/v2/orders/x/labels/y/resolve",
        method="POST",
        data={"action": "reject"},
    ):
        assert _wants_json() is False


def test_explicit_json_and_xhr_clients_opt_in(app):
    with app.test_request_context(
        "/v2/orders/x/labels/y/resolve",
        method="POST",
        data={"action": "reject"},
        headers={"Accept": "application/json"},
    ):
        assert _wants_json() is True

    with app.test_request_context(
        "/v2/orders/x/labels/y/resolve",
        method="POST",
        data={"action": "reject"},
        headers={"Accept": "text/html", "X-Requested-With": "XMLHttpRequest"},
    ):
        assert _wants_json() is True

    with app.test_request_context(
        "/v2/orders/x/labels/y/resolve",
        method="POST",
        json={"action": "reject"},
    ):
        assert _wants_json() is True


def test_take_upload_rejects_a_missing_or_unsupported_file(app):
    with app.test_request_context("/v2/orders/scan", method="POST", data={}):
        file, message, status = _take_upload("document", kind="order")
    assert file is None
    assert message == UPLOAD_MISSING_FILE
    assert status == 400

    with app.test_request_context(
        "/v2/orders/scan",
        method="POST",
        data={"document": (io.BytesIO(b"notes"), "notes.txt")},
    ):
        file, message, status = _take_upload("document", kind="order")
    assert file is None
    assert message == UPLOAD_BAD_ORDER_TYPE
    assert status == 400

    with app.test_request_context(
        "/v2/scan/image",
        method="POST",
        data={"image": (io.BytesIO(b"%PDF"), "sheet.pdf")},
    ):
        file, message, status = _take_upload("image", kind="image")
    assert file is None
    assert message == UPLOAD_BAD_IMAGE_TYPE
    assert status == 400


def test_take_upload_accepts_an_order_pdf_and_a_label_photo(app):
    with app.test_request_context(
        "/v2/orders/scan",
        method="POST",
        data={"document": (io.BytesIO(b"%PDF"), "Order.PDF")},
    ):
        file, message, status = _take_upload("document", kind="order")
    assert message is None
    assert status is None
    assert file.filename == "Order.PDF"

    with app.test_request_context(
        "/v2/scan/image",
        method="POST",
        data={"image": (io.BytesIO(b"\xff\xd8"), "label.JPG")},
    ):
        file, message, status = _take_upload("image", kind="image")
    assert message is None
    assert status is None
    assert file.filename == "label.JPG"


def test_camera_page_marks_the_submit_control_busy_while_extracting(client):
    html = client.get("/v2/scan").get_data(as_text=True)

    _assert_extracting_listener(html)
    assert 'id="cam-form"' in html
    assert 'id="cam-submit"' in html
    assert 'id="cam-status"' in html
    assert 'role="status"' in html
    assert 'role="alert"' not in html


def test_desktop_upload_page_marks_the_submit_control_busy_while_extracting(app):
    with app.app_context(), _stub_desktop_queries():
        html = app.test_client().get("/v2/desktop/orders/scan", headers={"X-API-Key": TEST_API_KEY}).get_data(as_text=True)

    _assert_extracting_listener(html)
    assert 'id="desktop-order-upload"' in html
    assert 'id="desktop-order-upload-submit"' in html
    assert 'role="status"' in html
    assert 'role="alert"' not in html


def test_empty_order_upload_rerenders_the_camera_with_an_inline_error(client):
    response = client.post("/v2/orders/scan", data={}, headers={"Accept": "text/html"})

    assert response.status_code == 400
    assert response.is_json is False
    html = response.get_data(as_text=True)
    assert 'id="cam-form"' in html
    assert 'role="alert"' in html
    assert UPLOAD_MISSING_FILE in html
    assert "Bad Request" not in html
    _assert_extracting_listener(html)


def test_failed_order_extraction_hides_the_azure_exception(client):
    exc = HttpResponseError(message=AZURE_LEAK)
    assert AZURE_LEAK in str(exc)

    with patch("app.routes.v2.create_order_from_upload", side_effect=exc):
        response = client.post(
            "/v2/orders/scan",
            data={"document": (io.BytesIO(b"%PDF"), "order.pdf")},
            headers={"Accept": "text/html"},
        )

    assert response.status_code == 502
    assert response.is_json is False
    page = response.get_data(as_text=True)
    text = unescape(page)
    assert UPLOAD_ORDER_FAILED in text
    assert 'role="alert"' in page
    assert AZURE_LEAK not in text
    assert "HttpResponseError" not in text


def test_oversized_order_upload_stays_on_the_camera(client):
    oversized = io.BytesIO(b"x" * (11 * 1024 * 1024))

    response = client.post(
        "/v2/orders/scan",
        data={"document": (oversized, "big.pdf")},
        headers={"Accept": "text/html"},
    )

    assert response.status_code == 413
    assert response.is_json is False
    html = response.get_data(as_text=True)
    assert UPLOAD_TOO_LARGE in html
    assert 'role="alert"' in html
    assert 'id="cam-form"' in html


def test_failed_image_upload_rerenders_image_mode(client):
    exc = HttpResponseError(message=AZURE_LEAK)
    with patch("app.routes.v2.create_scan_from_upload", side_effect=exc):
        response = client.post(
            "/v2/scan/image",
            data={"image": (io.BytesIO(b"\xff\xd8"), "crate.jpg")},
            headers={"Accept": "application/json"},
        )

    assert response.status_code == 502
    assert response.is_json is False
    page = response.get_data(as_text=True)
    text = unescape(page)
    assert UPLOAD_IMAGE_FAILED in text
    assert AZURE_LEAK not in text
    assert "Point the camera at whatever you want to scan" in text
