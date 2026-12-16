from datetime import datetime

from azure.core.exceptions import HttpResponseError, ResourceNotFoundError
from flask import Blueprint, current_app, jsonify, render_template, request
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.metrics import labels_processed
from app.models import ProductLabel, SupplierOrder
from app.services.labels import create_label_from_upload
from app.services.products import resolve_product
from app.services.reconciliation import match_label, reconciliation_summary
from app.services.storage import StorageUploadError
from app.services.uploads import (
    IMAGE_EXTENSIONS,
    UploadError,
    allowed_file,
    safe_file_response,
    unsupported_type_message,
)

labels_bp = Blueprint("labels", __name__, url_prefix="/orders/<uuid:order_id>/labels")

ALLOWED_EXTENSIONS = IMAGE_EXTENSIONS


LOT_NUMBER_MAX_LENGTH = 100  # ProductLabel.lot_number is String(100)
PRODUCT_NAME_MAX_LENGTH = 500

# Statuses a person set deliberately (v2's resolve_exception). A PATCH that
# corrects a typo must not silently overturn them by re-running the matcher.
# Reassignment lands on match_status "matched", which the matcher also sets,
# so that case is remembered on ProductLabel.manually_resolved instead.
HUMAN_RESOLVED_STATUSES = {"rejected", "accepted_expired"}


def _should_rematch(label, rematch: bool) -> bool:
    """False when a person has already resolved this label, unless they asked."""
    if rematch:
        return True
    if label.manually_resolved:
        return False
    return label.match_status not in HUMAN_RESOLVED_STATUSES


class PayloadError(ValueError):
    pass


def _parse_date(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise PayloadError("'expiration_date' must be an ISO date string (YYYY-MM-DD) or null")
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        raise PayloadError("'expiration_date' must be an ISO date string (YYYY-MM-DD) or null") from None


def _optional_string(payload: dict, field: str, max_length: int):
    value = payload[field]
    if value is None:
        return None
    if not isinstance(value, str):
        raise PayloadError(f"'{field}' must be a string or null")
    value = value.strip()
    if len(value) > max_length:
        raise PayloadError(f"'{field}' must be at most {max_length} characters")
    return value or None


@labels_bp.route("/scan", methods=["GET", "POST"])
def scan_label(order_id):
    order = db.session.get(SupplierOrder, order_id)
    if order is None:
        return jsonify({"error": "Order not found"}), 404

    if request.method == "GET":
        return render_template("label_upload.html", order=order.to_dict(include_items=False))

    if "image" not in request.files:
        return jsonify({"error": "No file part named 'image' in the request"}), 400

    file = request.files["image"]
    if file.filename == "":
        return jsonify({"error": "No file selected"}), 400

    if not allowed_file(file.filename, ALLOWED_EXTENSIONS):
        return jsonify({"error": unsupported_type_message(ALLOWED_EXTENSIONS)}), 400

    try:
        label = create_label_from_upload(order, file)
    except UploadError as exc:
        return jsonify({"error": str(exc)}), 400
    except HttpResponseError as exc:
        labels_processed.add(1, {"outcome": "document_intelligence_error"})
        current_app.logger.warning("Azure Document Intelligence request failed: %s", exc)
        return jsonify({"error": "Azure Document Intelligence request failed"}), 502
    except StorageUploadError as exc:
        labels_processed.add(1, {"outcome": "storage_error"})
        return jsonify({"error": str(exc)}), 502
    except SQLAlchemyError:
        labels_processed.add(1, {"outcome": "db_error"})
        return jsonify({"error": "Could not save the label"}), 500

    response = label.to_dict()

    if request.accept_mimetypes.best == "application/json" or request.is_json:
        return jsonify(response)
    return render_template("label_result.html", label=response)


@labels_bp.route("", methods=["GET"])
def list_labels(order_id):
    order = db.session.get(SupplierOrder, order_id)
    if order is None:
        return jsonify({"error": "Order not found"}), 404

    return jsonify(
        {
            "items": [label.to_dict() for label in order.labels],
            "reconciliation": reconciliation_summary(order),
        }
    )


@labels_bp.route("/<uuid:label_id>/image", methods=["GET"])
def get_label_image(order_id, label_id):
    label = db.session.get(ProductLabel, label_id)
    if label is None or label.order_id != order_id:
        return jsonify({"error": "Label not found"}), 404

    try:
        data, content_type = current_app.label_blob_storage.download(label.blob_name)
    except ResourceNotFoundError:
        return jsonify({"error": "Image not found in storage"}), 404

    return safe_file_response(data, content_type, download_name=f"label-{label_id}")


@labels_bp.route("/<uuid:label_id>", methods=["PATCH"])
def update_label(order_id, label_id):
    label = db.session.get(ProductLabel, label_id)
    if label is None or label.order_id != order_id:
        return jsonify({"error": "Label not found"}), 404

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400

    try:
        product_name = (
            _optional_string(payload, "product_name", PRODUCT_NAME_MAX_LENGTH) if "product_name" in payload else None
        )
        expiration_date = _parse_date(payload["expiration_date"]) if "expiration_date" in payload else None
        lot_number = _optional_string(payload, "lot_number", LOT_NUMBER_MAX_LENGTH) if "lot_number" in payload else None
        rematch = payload.get("rematch", False)
        if not isinstance(rematch, bool):
            raise PayloadError("'rematch' must be true or false")
    except PayloadError as exc:
        return jsonify({"error": str(exc)}), 400

    if "product_name" in payload:
        label.product_name = product_name
        label.product_id = resolve_product(product_name).id
    if "expiration_date" in payload:
        label.expiration_date = expiration_date
    if "lot_number" in payload:
        label.lot_number = lot_number

    # Re-run matching unless a person already resolved this label (rejected,
    # accepted as expired, or reassigned). "rematch": true overrides that and
    # hands the label back to the matcher.
    if _should_rematch(label, rematch):
        match_label(label)
        if rematch:
            label.manually_resolved = False
    db.session.commit()

    return jsonify(label.to_dict())
