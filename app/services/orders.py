from datetime import datetime

from flask import current_app

from app.extensions import db
from app.metrics import orders_processed
from app.models import OrderItem, SupplierOrder
from app.services.document_intelligence import extract_order_summary
from app.services.products import resolve_product
from app.services.storage import upload_original
from app.services.text import clamp_text
from app.services.uploads import ORDER_EXTENSIONS, persist_or_discard, read_validated_upload


def _parse_order_date(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        return None


def create_order_from_upload(file) -> SupplierOrder:
    """Runs Document Intelligence on an uploaded supplier-order document and
    persists a SupplierOrder + its OrderItems. Committed before returning.

    Shared by v1's orders_bp.scan_order and v2's camera-upload route so both
    UIs go through identical extraction/persistence — extracted from the
    former (see git history) rather than duplicated for v2.

    Raises app.services.uploads.UploadError (before any Azure call) if the
    file isn't an allowed, genuine PNG/JPEG/PDF,
    azure.core.exceptions.HttpResponseError if the Document Intelligence call
    fails, app.services.storage.StorageUploadError if storing the original
    fails, and sqlalchemy.exc.SQLAlchemyError if the database write fails.
    A failed database write rolls this session back and deletes the blob
    (or logs its name if that delete fails). Callers translate these into
    whatever HTTP response fits their route.

    Extracted supplier name, order number, and product code are shortened to
    the varchar they are stored in. The full strings stay in raw_result.
    """
    document_bytes, content_type = read_validated_upload(file, ORDER_EXTENSIONS)
    raw_result = current_app.document_intelligence.analyze_invoice(document_bytes)
    blob_name, blob_url = upload_original(
        current_app.order_blob_storage, document_bytes, file.filename, content_type
    )
    written = {"has_items": False}

    def write() -> SupplierOrder:
        summary = extract_order_summary(raw_result)
        written["has_items"] = bool(summary["items"])
        order = SupplierOrder(
            supplier_name=clamp_text(summary["supplier_name"], SupplierOrder.supplier_name.type.length),
            order_number=clamp_text(summary["order_number"], SupplierOrder.order_number.type.length),
            order_date=_parse_order_date(summary["order_date"]),
            blob_name=blob_name,
            blob_url=blob_url,
            raw_result=raw_result,
        )
        for item in summary["items"]:
            product = resolve_product(item["product_name"])
            order.items.append(
                OrderItem(
                    product_id=product.id,
                    product_name=item["product_name"] or "Unknown product",
                    product_code=clamp_text(item["product_code"], OrderItem.product_code.type.length),
                    quantity=item["quantity"],
                    unit_price=item["unit_price"],
                    raw_line=item["raw_line"],
                )
            )
        db.session.add(order)
        return order

    order = persist_or_discard(current_app.order_blob_storage, blob_name, write)
    # See the docstring on the v1 route this was extracted from for why
    # has_items is tracked separately from the plain success/failure outcome.
    orders_processed.add(1, {"outcome": "success", "has_items": written["has_items"]})
    return order
