"""Upload validation, persistence, and safe serving, shared by every upload and download route.

Validation checks both the file extension *and* the file's leading bytes, and
the content type stored with the blob comes from those bytes, never from the
client's multipart header — a client can label anything as image/png.

Serving applies an allowlist on the way back out as well, which also covers
blobs stored before validation existed.
"""

from flask import Response, current_app
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.services.storage import discard_blob

# Size is enforced globally by Flask's MAX_CONTENT_LENGTH (app/__init__.py),
# which applies to every route, v1 and v2 alike.

IMAGE_EXTENSIONS = frozenset({"png", "jpg", "jpeg", "bmp", "gif"})
ORDER_EXTENSIONS = frozenset({"png", "jpg", "jpeg", "pdf"})

_EXTENSION_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "bmp": "image/bmp",
    "gif": "image/gif",
    "pdf": "application/pdf",
}

SAFE_SERVE_TYPES = frozenset(_EXTENSION_TYPES.values())
_TYPE_ALIASES = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg", "image/x-ms-bmp": "image/bmp"}


class UploadError(ValueError):
    """The uploaded file is missing, empty, or not an allowed type."""


def file_extension(filename: str | None) -> str | None:
    if not filename or "." not in filename:
        return None
    return filename.rsplit(".", 1)[1].lower()


def allowed_file(filename: str | None, allowed_extensions) -> bool:
    return file_extension(filename) in allowed_extensions


def sniff_content_type(data: bytes) -> str | None:
    """The content type the bytes actually are, for the formats we accept."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"BM") and len(data) >= 14:
        return "image/bmp"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    return None


def unsupported_type_message(allowed_extensions) -> str:
    return f"Unsupported file type. Allowed: {sorted(allowed_extensions)}"


def read_validated_upload(file, allowed_extensions) -> tuple[bytes, str]:
    """Read an uploaded file and return (bytes, content_type) after checking it.

    Raises UploadError when there is no file, it's empty, the extension isn't
    allowed, or the content doesn't match an allowed format.
    """
    if file is None or not file.filename:
        raise UploadError("No file selected")
    extension = file_extension(file.filename)
    if extension not in allowed_extensions:
        raise UploadError(unsupported_type_message(allowed_extensions))

    data = file.read()
    if not data:
        raise UploadError("The uploaded file is empty")

    # The content must be what the extension claims, not merely some allowed
    # type: a PDF named .png would otherwise be stored and served as a PDF.
    sniffed = sniff_content_type(data)
    if sniffed is None or sniffed != _EXTENSION_TYPES[extension]:
        raise UploadError(f"File content does not match its .{extension} extension")
    return data, sniffed


def safe_file_response(data: bytes, content_type: str | None, download_name: str = "download") -> Response:
    """Serve stored bytes without letting them run as HTML/JS on our origin.

    Only known image/PDF types are served inline; anything else is sent as an
    opaque download. nosniff stops the browser second-guessing either way.
    """
    normalized = (content_type or "").split(";", 1)[0].strip().lower()
    normalized = _TYPE_ALIASES.get(normalized, normalized)

    response = Response(data)
    if normalized in SAFE_SERVE_TYPES:
        response.mimetype = normalized
        response.headers["Content-Disposition"] = "inline"
    else:
        response.mimetype = "application/octet-stream"
        response.headers["Content-Disposition"] = f'attachment; filename="{download_name}"'
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"
    return response


def persist_or_discard(storage, blob_name: str, write):
    """Run `write` and commit. On failure, roll back and delete the blob.

    The blob is uploaded before the row exists, so a failed commit would
    otherwise leave it orphaned. `write` may flush. SQLAlchemyError is the
    expected failure (a value that still doesn't fit, or the database being
    down); any other error from `write` or the commit takes the same cleanup
    path and is re-raised unchanged.
    """
    try:
        result = write()
        db.session.commit()
        return result
    except Exception:
        current_app.logger.exception("Saving an upload failed; discarding blob %s", blob_name)
        try:
            db.session.rollback()
        except SQLAlchemyError:
            current_app.logger.exception("Session rollback failed after a failed upload save")
        discard_blob(storage, blob_name)
        raise
