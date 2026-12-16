from flask import current_app

from app.extensions import db
from app.metrics import labels_processed
from app.models import ProductLabel
from app.services.document_intelligence import extract_label_fields
from app.services.products import resolve_product
from app.services.reconciliation import match_label
from app.services.storage import upload_original
from app.services.text import clamp_text
from app.services.uploads import IMAGE_EXTENSIONS, persist_or_discard, read_validated_upload


def create_label_from_upload(order, file) -> ProductLabel:
    """Runs Document Intelligence on an uploaded product-label photo,
    persists a ProductLabel against `order`, matches it, and returns it.
    Committed before returning.

    Shared by v1's labels_bp.scan_label and v2's camera-upload route — see
    app/services/orders.py for why this was extracted rather than
    duplicated.

    Raises app.services.uploads.UploadError (before any Azure call) if the
    file isn't an allowed, genuine image,
    azure.core.exceptions.HttpResponseError if the Document Intelligence call
    fails, app.services.storage.StorageUploadError if storing the original
    fails, and sqlalchemy.exc.SQLAlchemyError if the database write fails.
    A failed database write rolls this session back and deletes the blob
    (or logs its name if that delete fails). Callers translate these into
    whatever HTTP response fits their route.

    An extracted lot number is shortened to the varchar it is stored in. The
    full string stays in raw_result.
    """
    image_bytes, content_type = read_validated_upload(file, IMAGE_EXTENSIONS)
    raw_result = current_app.document_intelligence.analyze_label(image_bytes)
    blob_name, blob_url = upload_original(current_app.label_blob_storage, image_bytes, file.filename, content_type)

    def write() -> ProductLabel:
        fields = extract_label_fields(raw_result)
        product = resolve_product(fields["product_name"])
        label = ProductLabel(
            order_id=order.id,
            product_id=product.id,
            blob_name=blob_name,
            blob_url=blob_url,
            raw_result=raw_result,
            product_name=fields["product_name"],
            expiration_date=fields["expiration_date"],
            lot_number=clamp_text(fields["lot_number"], ProductLabel.lot_number.type.length),
        )
        order.labels.append(label)
        match_label(label)
        db.session.add(label)
        return label

    label = persist_or_discard(current_app.label_blob_storage, blob_name, write)
    labels_processed.add(1, {"outcome": "success"})
    return label
