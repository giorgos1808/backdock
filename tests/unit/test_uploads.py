"""Upload validation and safe serving (app/services/uploads.py), plus the
upload routes that can reject a file before calling Azure.

The desktop form re-renders on rejection, and that shell counts orders for
the sidebar. Those counts are stubbed here so the unit job, which runs
before migrations, does not need the tables.
"""

import io
from contextlib import contextmanager, nullcontext
from unittest.mock import MagicMock, Mock, patch

import pytest
from werkzeug.datastructures import FileStorage

from app.services.uploads import (
    IMAGE_EXTENSIONS,
    ORDER_EXTENSIONS,
    UploadError,
    read_validated_upload,
    safe_file_response,
    sniff_content_type,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
GIF = b"GIF89a" + b"\x00" * 32
BMP = b"BM" + b"\x00" * 32
PDF = b"%PDF-1.7\n" + b"\x00" * 32
HTML = b"<html><script>alert(document.cookie)</script></html>"


def upload(data: bytes, filename: str, mimetype: str = "image/png") -> FileStorage:
    return FileStorage(stream=io.BytesIO(data), filename=filename, content_type=mimetype)


class TestSniffing:
    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            (PNG, "image/png"),
            (JPEG, "image/jpeg"),
            (GIF, "image/gif"),
            (BMP, "image/bmp"),
            (PDF, "application/pdf"),
            (HTML, None),
            (b"", None),
        ],
    )
    def test_recognises_only_the_accepted_formats(self, data, expected):
        assert sniff_content_type(data) == expected


class TestReadValidatedUpload:
    def test_returns_bytes_and_the_sniffed_type_not_the_client_header(self):
        data, content_type = read_validated_upload(upload(JPEG, "photo.jpg", mimetype="text/html"), IMAGE_EXTENSIONS)

        assert data == JPEG
        assert content_type == "image/jpeg"

    def test_pdf_is_allowed_for_orders(self):
        assert read_validated_upload(upload(PDF, "order.PDF"), ORDER_EXTENSIONS)[1] == "application/pdf"

    @pytest.mark.parametrize(
        ("file", "allowed"),
        [
            (upload(HTML, "evil.html"), IMAGE_EXTENSIONS),
            (upload(HTML, "evil.png"), IMAGE_EXTENSIONS),  # right extension, wrong content
            (upload(PDF, "order.pdf"), IMAGE_EXTENSIONS),  # PDFs aren't labels
            (upload(GIF, "order.gif"), ORDER_EXTENSIONS),  # extension not allowed for orders
            (upload(PDF, "order.png"), ORDER_EXTENSIONS),  # allowed content, mismatched extension
            (upload(b"", "empty.png"), IMAGE_EXTENSIONS),
            (upload(PNG, "noextension"), IMAGE_EXTENSIONS),
            (upload(PNG, ""), IMAGE_EXTENSIONS),
            (None, IMAGE_EXTENSIONS),
        ],
    )
    def test_rejects_anything_else(self, file, allowed):
        with pytest.raises(UploadError):
            read_validated_upload(file, allowed)


class TestSafeFileResponse:
    @pytest.mark.parametrize(
        ("stored", "served"),
        [
            ("image/png", "image/png"),
            ("image/jpeg", "image/jpeg"),
            ("image/jpg", "image/jpeg"),
            ("application/pdf", "application/pdf"),
            ("IMAGE/GIF; charset=x", "image/gif"),
        ],
    )
    def test_allowlisted_types_are_served_inline(self, stored, served):
        response = safe_file_response(b"x", stored)

        assert response.mimetype == served
        assert response.headers["Content-Disposition"] == "inline"
        assert response.headers["X-Content-Type-Options"] == "nosniff"

    @pytest.mark.parametrize("stored", ["text/html", "image/svg+xml", "application/javascript", "text/xml", "", None])
    def test_anything_else_is_an_opaque_download(self, stored):
        response = safe_file_response(HTML, stored, download_name="scan-1")

        assert response.mimetype == "application/octet-stream"
        assert response.headers["Content-Disposition"] == 'attachment; filename="scan-1"'
        assert response.headers["X-Content-Type-Options"] == "nosniff"


@pytest.fixture
def upload_app():
    """Auth disabled (test env) and every Azure client replaced by a Mock, so
    a test can assert a rejected file never reached Azure."""
    from app import create_app
    from app.config import Config

    config = type("UploadTestConfig", (Config,), {"APP_ENV": "test", "AUTH_DISABLED_RAW": "true"})
    application = create_app(config)
    application.config["TESTING"] = True
    for attribute in (
        "vision_analyzer",
        "document_intelligence",
        "blob_storage",
        "order_blob_storage",
        "label_blob_storage",
    ):
        setattr(application, attribute, Mock(name=attribute))
    return application


@contextmanager
def _quiet_desktop_counts():
    query = MagicMock(name="empty-query")
    query.filter.return_value = query
    query.count.return_value = 0
    with (
        patch("app.routes.v2.SupplierOrder.query", new=query),
        patch("app.routes.v2.ProductLabel.query", new=query),
    ):
        yield


class TestUploadRoutesRejectBadFiles:
    @pytest.mark.parametrize("path", ["/v2/orders/scan", "/v2/desktop/orders/scan", "/orders/scan"])
    @pytest.mark.parametrize(
        ("data", "filename"), [(HTML, "evil.html"), (HTML, "evil.pdf"), (HTML, "evil.png"), (b"", "empty.png")]
    )
    def test_order_uploads(self, upload_app, path, data, filename):
        # Patching Model.query reads the scoped session, which needs an app
        # context. The desktop shell's sidebar counts are the only queries
        # this rejection makes.
        if path.startswith("/v2/desktop"):
            stack = (upload_app.app_context(), _quiet_desktop_counts())
        else:
            stack = (nullcontext(), nullcontext())
        with stack[0], stack[1]:
            response = upload_app.test_client().post(path, data={"document": (io.BytesIO(data), filename)})

        assert response.status_code == 400
        upload_app.document_intelligence.analyze_invoice.assert_not_called()
        upload_app.order_blob_storage.upload.assert_not_called()

    @pytest.mark.parametrize(("data", "filename"), [(HTML, "evil.html"), (HTML, "evil.jpg")])
    def test_general_image_scan(self, upload_app, data, filename):
        response = upload_app.test_client().post("/scan", data={"image": (io.BytesIO(data), filename)})

        assert response.status_code == 400
        upload_app.vision_analyzer.analyze.assert_not_called()
        upload_app.blob_storage.upload.assert_not_called()
