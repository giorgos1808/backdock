from azure.core.exceptions import HttpResponseError
from flask import current_app
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.metrics import scans_processed
from app.models import Scan
from app.services.storage import StorageUploadError, upload_original
from app.services.text import clamp_filename
from app.services.uploads import (
    IMAGE_EXTENSIONS,
    persist_or_discard,
    read_validated_upload,
)
from app.services.uploads import allowed_file as extension_allowed
from app.services.vision import extract_summary

ALLOWED_EXTENSIONS = IMAGE_EXTENSIONS


def allowed_file(filename: str | None) -> bool:
    """True when the extension is one the image scan accepts.

    The v2 camera uses this before it reads the file, so a wrong type can
    reopen the form without calling Azure. The bytes are checked again in
    ``create_scan_from_upload`` — the extension is not trusted on its own.
    """
    return extension_allowed(filename, ALLOWED_EXTENSIONS)


def create_scan_from_upload(file) -> Scan:
    """Runs Image Analysis on an uploaded photo and persists a Scan.
    Committed before returning.

    Shared by v1's ``POST /scan`` and v2's image-mode camera so both UIs go
    through identical extraction and persistence — the same split
    ``create_order_from_upload`` uses for supplier orders. v1's JSON body
    stays in the route; this helper does not choose a response shape.

    Raises app.services.uploads.UploadError (before any Azure call) if the
    file isn't an allowed, genuine image, azure.core.exceptions.HttpResponseError
    if Image Analysis fails, app.services.storage.StorageUploadError if storing
    the original fails, and sqlalchemy.exc.SQLAlchemyError if the database
    write fails. A failed database write rolls this session back and deletes
    the blob (or logs its name if that delete fails). Callers translate these
    into whatever HTTP response fits their route.

    The stored filename is shortened to the varchar it is stored in. The blob
    keeps the original name. The content type stored with the blob is the one
    sniffed from the bytes, not the client's multipart header.

    Outcome metrics are recorded here so v1 and v2 both count them. A vision
    or storage failure is counted and then re-raised.
    """
    image_bytes, content_type = read_validated_upload(file, ALLOWED_EXTENSIONS)

    try:
        raw_result = current_app.vision_analyzer.analyze(image_bytes)
    except HttpResponseError:
        scans_processed.add(1, {"outcome": "vision_error"})
        raise

    try:
        blob_name, blob_url = upload_original(current_app.blob_storage, image_bytes, file.filename, content_type)
    except StorageUploadError:
        scans_processed.add(1, {"outcome": "storage_error"})
        raise

    summary = extract_summary(raw_result)

    def write() -> Scan:
        scan_record = Scan(
            source_filename=clamp_filename(file.filename, Scan.source_filename.type.length),
            content_type=content_type[: Scan.content_type.type.length],
            size_bytes=len(image_bytes),
            blob_name=blob_name,
            blob_url=blob_url,
            raw_result=raw_result,
            **summary,
        )
        db.session.add(scan_record)
        return scan_record

    try:
        scan_record = persist_or_discard(current_app.blob_storage, blob_name, write)
    except SQLAlchemyError:
        scans_processed.add(1, {"outcome": "db_error"})
        raise

    scans_processed.add(1, {"outcome": "success"})
    return scan_record
