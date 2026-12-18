from azure.core.exceptions import HttpResponseError
from flask import current_app

from app.extensions import db
from app.metrics import scans_processed
from app.models import Scan
from app.services.vision import extract_summary

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "bmp", "gif"}


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def create_scan_from_upload(file) -> Scan:
    """Runs Image Analysis on an uploaded photo and persists a Scan.
    Committed before returning.

    Shared by v1's ``POST /scan`` and v2's image-mode camera so both UIs go
    through identical extraction and persistence — the same split
    ``create_order_from_upload`` uses for supplier orders. v1's JSON body
    stays in the route; this helper does not choose a response shape.

    Raises azure.core.exceptions.HttpResponseError if Image Analysis fails,
    after recording the vision_error metric. Callers translate that into
    whatever HTTP response fits their route.
    """
    image_bytes = file.read()

    try:
        raw_result = current_app.vision_analyzer.analyze(image_bytes)
    except HttpResponseError:
        scans_processed.add(1, {"outcome": "vision_error"})
        raise

    blob_name, blob_url = current_app.blob_storage.upload(image_bytes, file.filename, file.mimetype)
    summary = extract_summary(raw_result)

    scan_record = Scan(
        source_filename=file.filename,
        content_type=file.mimetype,
        size_bytes=len(image_bytes),
        blob_name=blob_name,
        blob_url=blob_url,
        raw_result=raw_result,
        **summary,
    )

    db.session.add(scan_record)
    db.session.commit()
    scans_processed.add(1, {"outcome": "success"})
    return scan_record
