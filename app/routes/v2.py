import math
import statistics
import uuid
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from itertools import chain
from urllib.parse import parse_qs, urlsplit

from azure.core.exceptions import HttpResponseError
from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for
from sqlalchemy import and_, func
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import RequestEntityTooLarge

from app.extensions import db
from app.models import OrderItem, Product, ProductForecast, ProductLabel, Scan, SupplierOrder
from app.services.forecasting import (
    DEFAULT_WINDOW,
    baseline_from_history,
    product_histories,
    product_history,
    range_from_history,
)
from app.services.labels import create_label_from_upload
from app.services.navigation import safe_return_to
from app.services.orders import create_order_from_upload
from app.services.reconciliation import MATCH_THRESHOLD, order_status, reconciliation_summary
from app.services.scans import allowed_file, create_scan_from_upload
from app.services.storage import StorageUploadError
from app.services.uploads import UploadError
from app.services.v2_display import (
    document_title,
    forecast_comparison_label,
    forecast_method_display,
    line_progress,
    line_unit,
    restored_match_status,
)

CONFIDENCE_FLAG_THRESHOLD = 0.80

v2_bp = Blueprint("v2", __name__, url_prefix="/v2")

FLAGGED_LIMIT = 5
PHONE_ORDERS_CAP = 60
DESKTOP_ORDERS_CAP = 300
RECENT_ORDERS_SCAN_WINDOW = 30
RESOLVE_ACTIONS = {"reject", "accept_anyway", "reassign", "undo"}
# Skip walks every open exception only when the screen was opened from a
# global queue (the dashboard queue, the desktop exceptions table). From an
# order's own receiving screen it stays on that order.
EXCEPTION_QUEUE_SCOPE = "queue"
UPLOADS_LIMIT = 40
ORDER_UPLOAD_EXTENSIONS = {"png", "jpg", "jpeg", "pdf"}

# Shown inside the form. Azure exception text never goes in these strings.
UPLOAD_MISSING_FILE = "Choose a file to upload."
UPLOAD_BAD_ORDER_TYPE = "That file type isn't supported. Use a PDF, PNG, or JPG."
UPLOAD_BAD_IMAGE_TYPE = "That file type isn't supported. Use a PNG, JPG, or similar image."
UPLOAD_ORDER_FAILED = "We couldn't extract that document. Try again in a moment."
UPLOAD_LABEL_FAILED = "We couldn't read that label. Try again in a moment."
UPLOAD_IMAGE_FAILED = "We couldn't read that image. Try again in a moment."
UPLOAD_TOO_LARGE = "That file is larger than 10 MB. Choose a smaller one."

RESOLVE_BAD_ACTION = "Choose reject, mark down, reassign, or undo."
RESOLVE_ACCEPT_EXPIRED_ONLY = "Only an expired label can be marked down."
RESOLVE_UNDO_HANDLED_ONLY = "Only a rejected or marked-down label can be undone."
RESOLVE_BAD_LINE = "Choose a line from this order before assigning the label."


def _wants_json() -> bool:
    """True only for an explicit JSON or XHR client.

    A browser form POST asks for HTML (or sends no preference) and is not a
    JSON body. Those stay on the screen that was submitted.
    """
    if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    return request.accept_mimetypes.best == "application/json"


def _return_to() -> str | None:
    """Allowlisted caller for Back, taken from the ``return_to`` query param."""
    return safe_return_to(request.args.get("return_to"))


def _queue_scope() -> bool:
    return request.args.get("scope") == EXCEPTION_QUEUE_SCOPE


def _same_path(url: str, path: str) -> bool:
    return urlsplit(url).path.rstrip("/") == path.rstrip("/")


def _receiving_url(order_id, caller: str | None = None) -> str:
    values = {"order_id": order_id}
    if caller:
        values["return_to"] = caller
    return url_for("v2.receiving", **values)


def _sticky_caller(caller: str | None, order_id) -> str | None:
    """The original caller, unwrapping a receiving URL used as ``return_to``.

    Child screens pass the receiving URL itself so Back returns there. That
    URL may carry the desktop caller as its own ``return_to``; camera and
    re-scan need the desktop caller, not the receiving URL nested again.
    """
    if not caller:
        return None
    if not _same_path(caller, url_for("v2.receiving", order_id=order_id)):
        return caller
    nested = parse_qs(urlsplit(caller).query).get("return_to", [None])[0]
    return safe_return_to(nested)


def _next_open_label(label, *, same_order: bool):
    query = ProductLabel.query.filter(
        ProductLabel.match_status.notin_(["matched", "rejected", "accepted_expired"]),
        ProductLabel.id != label.id,
        ProductLabel.order_id.isnot(None),
    )
    if same_order:
        query = query.filter(ProductLabel.order_id == label.order_id)
    return query.order_by(ProductLabel.created_at.desc()).first()


def _upload_failure(render, *, message: str, status: int):
    """JSON when the client asked for it; the same form again otherwise.

    ``render(message, status)`` re-renders the camera or the desktop upload
    screen. A browser must not land on Flask's generic error page. ``message``
    is one we wrote — never Azure's exception text.

    Image Analysis and Document Intelligence failures do not come through
    here. Those always re-render the form, including when ``Accept`` is
    ``application/json``, so a camera post cannot fall through to a JSON body.
    Storage, database, and content-check failures do honour ``_wants_json``,
    which is how an API client of these routes still gets ``{"error": ...}``.
    """
    if _wants_json():
        return jsonify({"error": message}), status
    return render(message, status)


def _ordinal(n: int) -> str:
    if 11 <= n % 100 <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _repeat_offender_note(label) -> str | None:
    """'3rd short-dated delivery from this supplier in 90 days', or None if
    this isn't an expired label, the order has no supplier name, or it's not
    actually a repeat. Computed from real history — see plan decision on
    the Exception screen's supplier note.
    """
    if label.match_status not in ("expired", "accepted_expired") or label.order is None:
        return None
    supplier = label.order.supplier_name
    if not supplier:
        return None

    since = datetime.now(UTC) - timedelta(days=90)
    count = (
        ProductLabel.query.join(SupplierOrder)
        .filter(
            SupplierOrder.supplier_name == supplier,
            ProductLabel.match_status.in_(["expired", "accepted_expired"]),
            ProductLabel.created_at >= since,
        )
        .count()
    )
    if count <= 1:
        return None
    return f"{_ordinal(count)} short-dated delivery from {supplier} in 90 days."


def _today_label() -> str:
    return datetime.now(UTC).strftime("%a %d %b")


@v2_bp.context_processor
def _v2_display_helpers():
    return {
        "document_title": document_title,
        "line_unit": line_unit,
        "forecast_method_display": forecast_method_display,
        "forecast_comparison_label": forecast_comparison_label,
    }


OPEN_EXCEPTION_STATUSES = ["unmatched", "expired", "no_order"]


def _open_exceptions_query():
    """Open exceptions a reviewer can act on in v2.

    product_labels.order_id is nullable, but every v2 exception screen lives
    under /orders/<order_id>/..., so a label with no order has nowhere to link
    to and url_for raises a BuildError that 500s the whole page. Leave those
    out here, so the queues and the counts beside them stay in step.
    """
    return ProductLabel.query.filter(
        ProductLabel.match_status.in_(OPEN_EXCEPTION_STATUSES),
        ProductLabel.order_id.isnot(None),
    )


def _age(label, now=None) -> str:
    delta = (now or datetime.now(UTC)) - label.created_at
    if delta.days >= 1:
        return f"{delta.days}d"
    hours = delta.seconds // 3600
    if hours >= 1:
        return f"{hours}h"
    return f"{max(delta.seconds // 60, 1)}m"


def _desktop_context(active: str) -> dict:
    """Shared context for every page that extends base_desktop.html.

    Sidebar counts live here so a desktop route can't forget one and leave
    the sidebar quietly blank. The top-bar date and the footer user chrome
    do too: the base template always renders them, and only the dashboard
    used to pass them, so every other desktop page showed a blank date and
    an empty avatar.
    """
    now = datetime.now(UTC)
    return {
        "active": active,
        "orders_count": SupplierOrder.query.count(),
        "open_exceptions_count": _open_exceptions_query().count(),
        "today_full": now.strftime("%A %d %B %Y · %H:%M"),
        "user_initials": "BD",
        "user_name": "Backdock",
    }


def _find_in_progress_order():
    """The most recent order that has at least one label scanned but isn't
    fully reconciled yet — i.e. a receiving session someone is mid-way
    through. Not a stored concept (there's no session entity); derived from
    reconciliation state on the fly.
    """
    orders = SupplierOrder.query.order_by(SupplierOrder.created_at.desc()).limit(RECENT_ORDERS_SCAN_WINDOW).all()
    for order in orders:
        if not order.labels:
            continue
        summary = reconciliation_summary(order)
        if summary["missing_items"] or summary["problem_labels"]:
            return order, summary
    return None, None


@v2_bp.route("/", methods=["GET"])
def dock():
    order, _summary = _find_in_progress_order()

    in_progress = None
    if order is not None:
        progress = line_progress(order)
        started_at = min((label.created_at for label in order.labels), default=order.created_at)
        in_progress = {
            "order": order,
            "progress": progress,
            "started_at": started_at,
        }

    open_exception_count = _open_exceptions_query().count()
    flagged_labels = (
        _open_exceptions_query()
        .order_by(ProductLabel.created_at.desc())
        .limit(FLAGGED_LIMIT)
        .all()
    )

    return render_template(
        "v2/dock.html",
        active_tab="dock",
        today=_today_label(),
        in_progress=in_progress,
        flagged_labels=flagged_labels,
        open_exception_count=open_exception_count,
        today_date=date.today(),
    )


ORDER_FILTERS = {
    # tone comes from reconciliation.order_status(); "attention" also covers
    # the danger tone (expired label) since both need someone's attention.
    "attention": {"warning", "danger"},
    "reconciled": {"success"},
}


def _order_rows(limit=None):
    # Read the cap at call time so tests can patch PHONE_ORDERS_CAP.
    if limit is None:
        limit = PHONE_ORDERS_CAP
    orders_total = SupplierOrder.query.count()
    all_orders = SupplierOrder.query.order_by(SupplierOrder.created_at.desc()).limit(limit).all()

    rows = []
    needs_attention_count = 0
    for order in all_orders:
        summary = reconciliation_summary(order)
        status = order_status(order, summary)
        if status["tone"] in ORDER_FILTERS["attention"]:
            needs_attention_count += 1
        rows.append(
            {
                "order": order,
                "reconciliation": summary,
                "status": status,
                "progress": line_progress(order),
            }
        )
    return rows, needs_attention_count, orders_total, orders_total > limit


def _filter_order_rows(rows, active_filter):
    tones = ORDER_FILTERS.get(active_filter)
    return [row for row in rows if row["status"]["tone"] in tones] if tones else rows


@v2_bp.route("/orders", methods=["GET"])
def orders():
    rows, needs_attention_count, orders_total, orders_truncated = _order_rows()
    active_filter = request.args.get("filter", "all")

    return render_template(
        "v2/orders.html",
        active_tab="orders",
        today=_today_label(),
        rows=_filter_order_rows(rows, active_filter),
        active_filter=active_filter,
        needs_attention_count=needs_attention_count,
        orders_total=orders_total,
        orders_truncated=orders_truncated,
        orders_cap=PHONE_ORDERS_CAP,
    )


@v2_bp.route("/orders/<uuid:order_id>", methods=["GET"])
def receiving(order_id):
    order = db.session.get(SupplierOrder, order_id)
    if order is None:
        abort(404)

    summary = reconciliation_summary(order)
    progress = line_progress(order)
    matched_labels = [label for label in order.labels if label.match_status == "matched"]
    problem_labels = [label for label in order.labels if label.match_status in ("unmatched", "expired")]
    no_order_labels = [label for label in order.labels if label.match_status == "no_order"]
    handled_labels = [label for label in order.labels if label.match_status in ("rejected", "accepted_expired")]
    started_at = min((label.created_at for label in order.labels), default=order.created_at)
    caller = _return_to()

    return render_template(
        "v2/receiving.html",
        back_url=caller or url_for("v2.orders"),
        return_to=caller,
        # Exception links point Back here, so leaving for a label keeps the
        # desktop caller on this screen's own Back link.
        resume_here=_receiving_url(order.id, caller),
        order=order,
        status=order_status(order, summary),
        progress=progress,
        matched_labels=matched_labels,
        problem_labels=problem_labels,
        no_order_labels=no_order_labels,
        handled_labels=handled_labels,
        started_at=started_at,
        today_date=date.today(),
    )


def _render_exception(label, *, error=None, status_code=200):
    """The exception screen, optionally with an inline error from a form post."""
    order_id = label.order_id
    caller = _return_to()
    queue = _queue_scope()
    next_label = _next_open_label(label, same_order=not queue)
    receiving_path = url_for("v2.receiving", order_id=order_id)

    confirm = request.args.get("confirm")
    if confirm == "accept_anyway" and label.match_status != "expired":
        confirm = None
    elif confirm == "reject" and label.match_status not in OPEN_EXCEPTION_STATUSES:
        confirm = None
    elif confirm not in ("reject", "accept_anyway"):
        confirm = None

    screen_values = {"order_id": order_id, "label_id": label.id}
    if caller:
        screen_values["return_to"] = caller
    if queue:
        screen_values["scope"] = EXCEPTION_QUEUE_SCOPE

    skip_url = None
    if next_label is not None:
        skip_values = {"order_id": next_label.order_id, "label_id": next_label.id}
        if caller:
            skip_values["return_to"] = caller
        if queue:
            skip_values["scope"] = EXCEPTION_QUEUE_SCOPE
        skip_url = url_for("v2.exception", **skip_values)

    if caller and _same_path(caller, receiving_path):
        back_to_order = caller
    else:
        back_to_order = _receiving_url(order_id, caller)

    sticky = _sticky_caller(caller, order_id)
    rescan_values = {"mode": "label", "order_id": order_id}
    if sticky:
        rescan_values["return_to"] = sticky

    resolve_values = {"order_id": order_id, "label_id": label.id}
    if caller:
        resolve_values["return_to"] = caller
    if queue:
        resolve_values["scope"] = EXCEPTION_QUEUE_SCOPE

    rendered = render_template(
        "v2/exception.html",
        back_url=caller or receiving_path,
        label=label,
        matched_item=label.matched_item,
        match_threshold=MATCH_THRESHOLD,
        repeat_note=_repeat_offender_note(label),
        next_label=next_label,
        skip_url=skip_url,
        back_to_order=back_to_order,
        rescan_url=url_for("v2.camera", **rescan_values),
        resolve_url=url_for("v2.resolve_exception", **resolve_values),
        confirm=confirm,
        exception_url=url_for("v2.exception", **screen_values),
        confirm_reject_url=url_for("v2.exception", **screen_values, confirm="reject"),
        confirm_accept_url=url_for("v2.exception", **screen_values, confirm="accept_anyway"),
        error=error,
    )
    if status_code != 200:
        return rendered, status_code
    return rendered


@v2_bp.route("/orders/<uuid:order_id>/labels/<uuid:label_id>/exception", methods=["GET"])
def exception(order_id, label_id):
    label = db.session.get(ProductLabel, label_id)
    if label is None or label.order_id != order_id:
        abort(404)
    return _render_exception(label)


def _resolve_form_error(label, *, json_error: str, html_error: str, status_code: int):
    """JSON clients keep the existing error body. A browser form stays on the page."""
    if _wants_json():
        return jsonify({"error": json_error}), status_code
    return _render_exception(label, error=html_error, status_code=status_code)


@v2_bp.route("/orders/<uuid:order_id>/labels/<uuid:label_id>/resolve", methods=["POST"])
def resolve_exception(order_id, label_id):
    label = db.session.get(ProductLabel, label_id)
    if label is None or label.order_id != order_id:
        if _wants_json():
            return jsonify({"error": "Label not found"}), 404
        abort(404)

    try:
        payload = request.get_json(silent=True) if request.is_json else request.form
    except RequestEntityTooLarge:
        return _resolve_form_error(
            label,
            json_error=UPLOAD_TOO_LARGE,
            html_error=UPLOAD_TOO_LARGE,
            status_code=413,
        )

    # A JSON array (or anything else without .get) is a bad action, not a 500.
    if not isinstance(payload, Mapping):
        payload = {}
    action = payload.get("action")
    if action not in RESOLVE_ACTIONS:
        return _resolve_form_error(
            label,
            json_error=f"'action' must be one of {sorted(RESOLVE_ACTIONS)}",
            html_error=RESOLVE_BAD_ACTION,
            status_code=400,
        )

    if action == "reject":
        label.match_status = "rejected"
    elif action == "accept_anyway":
        # Only an expired label can be accepted as a mark-down; accepting an
        # unmatched or no-order label this way would file it as expired stock.
        if label.match_status != "expired":
            return _resolve_form_error(
                label,
                json_error="'accept_anyway' only applies to an expired label",
                html_error=RESOLVE_ACCEPT_EXPIRED_ONLY,
                status_code=409,
            )
        label.match_status = "accepted_expired"
    elif action == "undo":
        if label.match_status not in ("rejected", "accepted_expired"):
            return _resolve_form_error(
                label,
                json_error="'undo' only applies to a rejected or marked-down label",
                html_error=RESOLVE_UNDO_HANDLED_ONLY,
                status_code=409,
            )
        label.match_status = restored_match_status(label)
    elif action == "reassign":
        try:
            item_id = uuid.UUID(str(payload.get("order_item_id")))
        except ValueError:
            item_id = None
        item = db.session.get(OrderItem, item_id) if item_id else None
        if item is None or item.order_id != order_id:
            return _resolve_form_error(
                label,
                json_error="'order_item_id' must reference a line item on this order",
                html_error=RESOLVE_BAD_LINE,
                status_code=400,
            )
        label.matched_order_item_id = item.id
        label.match_status = "matched"

    # Durable across later edits: match_status "matched" is also what the
    # automatic matcher writes, so a reassignment cannot be recognised from
    # the status alone. PATCH skips rematching while this is set.
    label.manually_resolved = True
    db.session.commit()

    if _wants_json():
        return jsonify(label.to_dict())

    caller = _return_to()
    if action == "reassign":
        if caller and _same_path(caller, url_for("v2.receiving", order_id=order_id)):
            return redirect(caller)
        return redirect(_receiving_url(order_id, caller))

    values = {"order_id": order_id, "label_id": label_id}
    if caller:
        values["return_to"] = caller
    if _queue_scope():
        values["scope"] = EXCEPTION_QUEUE_SCOPE
    return redirect(url_for("v2.exception", **values))


def _file_extension(filename: str) -> str:
    if "." not in filename:
        return ""
    return filename.rsplit(".", 1)[1].lower()


def _order_from_request():
    """Order carried on the upload URL, so a failed post can reopen that camera."""
    order_id = request.args.get("order_id", type=uuid.UUID)
    if order_id is None:
        return None
    return db.session.get(SupplierOrder, order_id)


def _take_upload(field_name: str, *, kind: str):
    """The uploaded file, or ``(None, message, status)`` when the form should reopen.

    ``kind`` is ``"order"`` (PDF or photo) or ``"image"`` (label and image mode).
    A body over the 10 MB limit is caught here so the route can re-render the
    form. These messages never include Azure's exception text.
    """
    try:
        file = request.files.get(field_name)
    except RequestEntityTooLarge:
        return None, UPLOAD_TOO_LARGE, 413

    if file is None or not file.filename:
        return None, UPLOAD_MISSING_FILE, 400

    if kind == "order":
        if _file_extension(file.filename) not in ORDER_UPLOAD_EXTENSIONS:
            return None, UPLOAD_BAD_ORDER_TYPE, 400
    elif not allowed_file(file.filename):
        return None, UPLOAD_BAD_IMAGE_TYPE, 400

    return file, None, None


def _render_camera(*, mode, order, error=None, status_code=200):
    caller = _return_to()

    def mode_url(target: str) -> str:
        values = {"mode": target}
        if order is not None:
            values["order_id"] = order.id
        if caller:
            values["return_to"] = caller
        return url_for("v2.camera", **values)

    preserved = {}
    if order is not None:
        preserved["order_id"] = order.id
    if caller:
        preserved["return_to"] = caller

    if mode == "order":
        form_action = url_for("v2.upload_order", **preserved)
        file_field, accept = "document", "image/*,.pdf"
        back_url = caller or url_for("v2.dock")
        # ``capture="environment"`` forces the camera and hides the file
        # picker, so a supplier PDF can't be chosen. Photos still capture.
        capture = False
    elif mode == "label":
        label_values = {"order_id": order.id}
        if caller:
            label_values["return_to"] = caller
        form_action = url_for("v2.upload_label", **label_values)
        file_field, accept = "image", "image/*"
        back_url = _receiving_url(order.id, caller)
        capture = True
    else:
        form_action = url_for("v2.upload_image", **preserved)
        file_field, accept = "image", "image/*"
        back_url = caller or url_for("v2.dock")
        capture = True

    rendered = render_template(
        "v2/camera.html",
        mode=mode,
        order=order,
        form_action=form_action,
        file_field=file_field,
        accept=accept,
        back_url=back_url,
        capture=capture,
        order_mode_url=mode_url("order"),
        label_mode_url=mode_url("label") if order is not None else None,
        image_mode_url=mode_url("image"),
        error=error,
    )
    if status_code != 200:
        return rendered, status_code
    return rendered


@v2_bp.route("/scan", methods=["GET"])
def camera():
    mode = request.args.get("mode", "order")
    if mode not in ("order", "label", "image"):
        mode = "order"

    order_id = request.args.get("order_id", type=uuid.UUID)
    # Label mode is per order. Opening it with nothing selected — the dock
    # camera, or switching back from Order/Image when no order was carried
    # along — goes to the orders list instead of 404ing an empty lookup.
    if mode == "label" and order_id is None:
        return redirect(url_for("v2.orders"))

    order = db.session.get(SupplierOrder, order_id) if order_id else None
    if mode == "label" and order is None:
        abort(404)
    # Order and Image don't require an order. A missing id there just leaves
    # the Label segment disabled instead of 404ing the whole camera.

    return _render_camera(mode=mode, order=order)


def _camera_failure(mode, order, message, status_code):
    return _render_camera(mode=mode, order=order, error=message, status_code=status_code)


@v2_bp.route("/scan/image", methods=["POST"])
def upload_image():
    """Image mode stays inside v2. v1's ``POST /scan`` JSON body is untouched."""
    order = _order_from_request()

    def render(message, status_code):
        return _camera_failure("image", order, message, status_code)

    file, message, status_code = _take_upload("image", kind="image")
    if message:
        return render(message, status_code)

    try:
        scan_record = create_scan_from_upload(file)
    except UploadError as exc:
        return _upload_failure(render, message=str(exc), status=400)
    except HttpResponseError:
        current_app.logger.warning("Image Analysis failed while scanning in v2", exc_info=True)
        return render(UPLOAD_IMAGE_FAILED, 502)
    except StorageUploadError as exc:
        return _upload_failure(render, message=str(exc), status=502)
    except SQLAlchemyError:
        return _upload_failure(render, message="Could not save the scan", status=500)

    caller = _return_to()
    back_values = {"mode": "image"}
    if caller:
        back_values["return_to"] = caller

    return render_template(
        "v2/image_result.html",
        back_url=url_for("v2.camera", **back_values),
        scan=scan_record,
        lines=(scan_record.ocr_text or "").splitlines(),
    )


@v2_bp.route("/orders/scan", methods=["POST"])
def upload_order():
    order_context = _order_from_request()

    def render(message, status_code):
        return _camera_failure("order", order_context, message, status_code)

    file, message, status_code = _take_upload("document", kind="order")
    if message:
        return render(message, status_code)

    try:
        order = create_order_from_upload(file)
    except UploadError as exc:
        return _upload_failure(render, message=str(exc), status=400)
    except HttpResponseError:
        current_app.logger.warning("Document Intelligence failed while scanning an order", exc_info=True)
        return render(UPLOAD_ORDER_FAILED, 502)
    except StorageUploadError as exc:
        return _upload_failure(render, message=str(exc), status=502)
    except SQLAlchemyError:
        return _upload_failure(render, message="Could not save the order", status=500)

    return redirect(url_for("v2.order_scan", order_id=order.id))


def _order_date_confidence(order):
    documents = (order.raw_result or {}).get("documents") or []
    if not documents:
        return None
    field = (documents[0].get("fields") or {}).get("InvoiceDate")
    return field.get("confidence") if field else None


def _item_name_confidence(item):
    if not item.raw_line:
        return None
    field = item.raw_line.get("Description")
    return field.get("confidence") if field else None


@v2_bp.route("/orders/<uuid:order_id>/scan", methods=["GET"])
def order_scan(order_id):
    order = db.session.get(SupplierOrder, order_id)
    if order is None:
        abort(404)

    items = []
    low_confidence_count = 0
    for item in order.items:
        confidence = _item_name_confidence(item)
        if confidence is not None and confidence < CONFIDENCE_FLAG_THRESHOLD:
            low_confidence_count += 1
        items.append({"item": item, "name_confidence": confidence})

    return render_template(
        "v2/order_scan.html",
        back_url=url_for("v2.camera", mode="order"),
        order=order,
        order_date_confidence=_order_date_confidence(order),
        items=items,
        low_confidence_count=low_confidence_count,
        confidence_threshold=CONFIDENCE_FLAG_THRESHOLD,
    )


@v2_bp.route("/orders/<uuid:order_id>/labels/scan", methods=["POST"])
def upload_label(order_id):
    order = db.session.get(SupplierOrder, order_id)
    if order is None:
        abort(404)

    def render(message, status_code):
        return _camera_failure("label", order, message, status_code)

    file, message, status_code = _take_upload("image", kind="image")
    if message:
        return render(message, status_code)

    try:
        label = create_label_from_upload(order, file)
    except UploadError as exc:
        return _upload_failure(render, message=str(exc), status=400)
    except HttpResponseError:
        current_app.logger.warning("Document Intelligence failed while scanning a label", exc_info=True)
        return render(UPLOAD_LABEL_FAILED, 502)
    except StorageUploadError as exc:
        return _upload_failure(render, message=str(exc), status=502)
    except SQLAlchemyError:
        return _upload_failure(render, message="Could not save the label", status=500)

    return redirect(url_for("v2.label_result", order_id=order_id, label_id=label.id))


@v2_bp.route("/orders/<uuid:order_id>/labels/<uuid:label_id>", methods=["GET"])
def label_result(order_id, label_id):
    label = db.session.get(ProductLabel, label_id)
    if label is None or label.order_id != order_id:
        abort(404)

    shelf_life_days = (label.expiration_date - date.today()).days if label.expiration_date else None

    return render_template(
        "v2/label_result.html",
        back_url=url_for("v2.camera", mode="label", order_id=order_id),
        label=label,
        matched_item=label.matched_item,
        shelf_life_days=shelf_life_days,
    )


@v2_bp.route("/orders/<uuid:order_id>/labels/<uuid:label_id>/accept", methods=["POST"])
def accept_label(order_id, label_id):
    label = db.session.get(ProductLabel, label_id)
    if label is None or label.order_id != order_id:
        abort(404)

    raw_quantity = request.form.get("received_quantity", "").strip()
    if raw_quantity:
        try:
            quantity = float(raw_quantity)
        except ValueError:
            abort(400, description="received_quantity must be a number")
        # ProductLabel.received_quantity is Numeric(12, 3): finite, < 10^9.
        if not math.isfinite(quantity) or quantity < 0 or quantity >= 1e9:
            abort(400, description="received_quantity must be a finite number between 0 and 999,999,999")
        label.received_quantity = quantity
    db.session.commit()

    return redirect(url_for("v2.camera", mode="label", order_id=order_id))


@v2_bp.route("/products/forecast", methods=["GET"])
def forecast_index():
    """Forecast tab landing: pick a product, instead of jumping to the newest one.

    Products with a stored forecast or any order history are listed. An empty
    catalogue, or a catalogue with nothing to forecast from, stays on this
    page with an empty state.
    """
    products = Product.query.order_by(Product.canonical_name.asc()).limit(500).all()
    return render_template(
        "v2/forecast.html",
        active_tab="forecast",
        today=_today_label(),
        product=None,
        products=products,
        forecast_rows=_forecast_picker_rows(products),
    )


def _forecast_picker_rows(products):
    """Products the forecast tab can open: a stored forecast or any history.

    The stored ``method`` is passed through unchanged. Templates map it to a
    friendly label when they render.
    """
    if not products:
        return []
    product_ids = [product.id for product in products]
    histories = product_histories(product_ids)
    latest_forecasts = _latest_forecasts(product_ids)
    rows = []
    for product in products:
        history = histories.get(product.id, [])
        latest = latest_forecasts.get(product.id)
        baseline = baseline_from_history(history)
        if latest is None and baseline is None:
            continue
        rows.append(
            {
                "product": product,
                "method": latest.method if latest is not None else "baseline",
                "suggested": float(latest.predicted_quantity) if latest is not None else baseline,
            }
        )
    return rows


def _order_history_chart(
    history, forecast_value, forecast_low, forecast_high, width=560, height=190, pad_x=28, pad_y=24
):
    """Actual order quantities over time for one product, plus one appended
    forecast point with an optional ± error bar. Distinct from
    products._line_chart (v1), which charts *forecast* history over time —
    this charts real *order* history, which is what the design's "Quantity
    ordered" chart shows.
    """
    if not history:
        return None

    values = [float(row.quantity) for row in history]
    all_values = values + ([forecast_value] if forecast_value is not None else [])
    lo, hi = min(all_values), max(all_values)
    span = (hi - lo) or 1.0

    count = len(values) + (1 if forecast_value is not None else 0)
    step = (width - 2 * pad_x) / (count - 1) if count > 1 else 0

    def y_for(value):
        return round(height - pad_y - ((value - lo) / span) * (height - 2 * pad_y), 1)

    points = [
        {
            "x": round(pad_x + i * step, 1),
            "y": y_for(float(row.quantity)),
            "value": float(row.quantity),
            "label": row.order_date.strftime("%d %b") if row.order_date else "—",
        }
        for i, row in enumerate(history)
    ]

    forecast_point = None
    range_band = None
    if forecast_value is not None:
        x = round(pad_x + len(values) * step, 1)
        forecast_point = {"x": x, "y": y_for(forecast_value), "value": forecast_value}
        if forecast_low is not None and forecast_high is not None:
            range_band = {"x": x, "top": y_for(forecast_high), "bottom": y_for(forecast_low)}

    return {
        "width": width,
        "height": height,
        "points": points,
        "polyline": " ".join(f"{p['x']},{p['y']}" for p in points),
        "forecast_point": forecast_point,
        "range_band": range_band,
    }


def _forecast_context(product) -> dict:
    """Everything a per-product forecast view needs — shared by the mobile
    Forecast tab and the desktop Forecasts detail page so the two never
    drift apart on what "the forecast" for a product actually is.
    """
    history = product_history(product.id)
    latest_forecast = (
        ProductForecast.query.filter_by(product_id=product.id).order_by(ProductForecast.predicted_at.desc()).first()
    )
    baseline = baseline_from_history(history)
    range_ = range_from_history(history)
    forecast_value = float(latest_forecast.predicted_quantity) if latest_forecast else baseline
    baseline_count = min(len(history), DEFAULT_WINDOW)

    chart = _order_history_chart(
        history,
        forecast_value,
        (forecast_value - range_) if (forecast_value is not None and range_) else None,
        (forecast_value + range_) if (forecast_value is not None and range_) else None,
    )

    return {
        "product": product,
        "latest_forecast": latest_forecast,
        "baseline": baseline,
        "forecast_value": forecast_value,
        "range_": range_,
        "chart": chart,
        "recent_orders": list(reversed(history[-8:])),
        "window": DEFAULT_WINDOW,
        "baseline_count": baseline_count,
    }


@v2_bp.route("/products/<uuid:product_id>/forecast", methods=["GET"])
def forecast(product_id):
    product = db.session.get(Product, product_id)
    if product is None:
        abort(404)

    products_for_switcher = Product.query.order_by(Product.canonical_name.asc()).limit(200).all()

    return render_template(
        "v2/forecast.html",
        active_tab="forecast",
        today=_today_label(),
        products=products_for_switcher,
        **_forecast_context(product),
    )


def _product_forecast_rows(limit=None):
    """One row per product with enough order history to forecast from —
    used by both the manager dashboard's "What to reorder" teaser and the
    full desktop Forecasts table.
    """
    products = Product.query.order_by(Product.canonical_name.asc()).limit(500).all()
    product_ids = [product.id for product in products]
    histories = product_histories(product_ids)
    latest_forecasts = _latest_forecasts([pid for pid in product_ids if len(histories.get(pid, [])) >= 2])

    rows = []
    for product in products:
        history = histories.get(product.id, [])
        if len(history) < 2:
            continue
        latest_forecast = latest_forecasts.get(product.id)
        baseline = baseline_from_history(history)
        rows.append(
            {
                "product": product,
                "sparkline": _sparkline([float(row.quantity) for row in history[-8:]]),
                "method": latest_forecast.method if latest_forecast else "baseline",
                "baseline": baseline,
                "suggested": float(latest_forecast.predicted_quantity) if latest_forecast else baseline,
                "range": range_from_history(history),
            }
        )
        if limit is not None and len(rows) >= limit:
            break
    return rows


def _latest_forecasts(product_ids) -> dict:
    """{product_id: its most recent ProductForecast} in one query."""
    if not product_ids:
        return {}
    latest = (
        db.session.query(ProductForecast.product_id, func.max(ProductForecast.predicted_at).label("predicted_at"))
        .filter(ProductForecast.product_id.in_(product_ids))
        .group_by(ProductForecast.product_id)
        .subquery()
    )
    forecasts = ProductForecast.query.join(
        latest,
        and_(
            ProductForecast.product_id == latest.c.product_id,
            ProductForecast.predicted_at == latest.c.predicted_at,
        ),
    ).all()
    return {forecast.product_id: forecast for forecast in forecasts}


def _sparkline(values, width=90, height=28, pad=3):
    if len(values) < 2:
        return None
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    step = (width - 2 * pad) / (len(values) - 1)
    points = [
        (round(pad + i * step, 1), round(height - pad - ((v - lo) / span) * (height - 2 * pad), 1))
        for i, v in enumerate(values)
    ]
    return {
        "width": width,
        "height": height,
        "polyline": " ".join(f"{x},{y}" for x, y in points),
        "last": points[-1],
    }


@v2_bp.route("/dashboard", methods=["GET"])
def dashboard():
    # "Today" is the UTC day, matching the UTC midnight cutoff below and the
    # UTC hours the activity bars bucket by. date.today() is the server's
    # local date, which disagrees with UTC near midnight.
    now = datetime.now(UTC)
    today_start = datetime(now.year, now.month, now.day, tzinfo=UTC)

    orders_today = SupplierOrder.query.filter(SupplierOrder.created_at >= today_start).all()
    orders_today_open = 0
    orders_today_reconciled = 0
    lines_ordered_today = 0
    lines_received_today = 0
    for order in orders_today:
        summary = reconciliation_summary(order)
        lines_ordered_today += summary["total_items"]
        lines_received_today += summary["matched_items"]
        if order_status(order, summary)["tone"] == "success":
            orders_today_reconciled += 1
        else:
            orders_today_open += 1

    open_exceptions = _open_exceptions_query().order_by(ProductLabel.created_at.desc()).all()
    exception_breakdown = Counter(label.match_status for label in open_exceptions)
    exceptions_queue = [{"label": label, "age": _age(label, now)} for label in open_exceptions[:8]]

    labels_today = (
        ProductLabel.query.filter(ProductLabel.created_at >= today_start).order_by(ProductLabel.created_at.desc()).all()
    )
    scores_today = [label.match_score for label in labels_today if label.match_score is not None]
    median_score = round(statistics.median(scores_today)) if scores_today else None
    counts_by_hour = Counter(label.created_at.astimezone(UTC).hour for label in labels_today)
    busiest_hour = max(counts_by_hour, key=counts_by_hour.get) if counts_by_hour else None
    activity_bars = [{"hour": h, "count": counts_by_hour.get(h, 0)} for h in range(6, 22)]
    max_hourly_count = max((bar["count"] for bar in activity_bars), default=0)

    product_rows = _product_forecast_rows(limit=20)

    return render_template(
        "v2/dashboard.html",
        **_desktop_context("overview"),
        orders_today_count=len(orders_today),
        orders_today_open=orders_today_open,
        orders_today_reconciled=orders_today_reconciled,
        lines_ordered_today=lines_ordered_today,
        lines_received_today=lines_received_today,
        exceptions_queue=exceptions_queue,
        open_exceptions_total=len(open_exceptions),
        exception_breakdown=exception_breakdown,
        labels_today_count=len(labels_today),
        median_score=median_score,
        busiest_hour=busiest_hour,
        activity_bars=activity_bars,
        max_hourly_count=max_hourly_count,
        recent_activity=labels_today[:5],
        product_rows=product_rows,
    )


DESKTOP_ORDER_FILTERS = {
    "attention": lambda status: status["tone"] in ("warning", "danger"),
    "awaiting": lambda status: status["label"] == "Awaiting labels",
    "reconciled": lambda status: status["tone"] == "success",
}
DESKTOP_ORDERS_PER_PAGE = 12


@v2_bp.route("/desktop/orders", methods=["GET"])
def orders_desktop():
    orders_total = SupplierOrder.query.count()
    all_orders = SupplierOrder.query.order_by(SupplierOrder.created_at.desc()).limit(DESKTOP_ORDERS_CAP).all()

    built = []
    for order in all_orders:
        summary = reconciliation_summary(order)
        status = order_status(order, summary)
        built.append(
            {
                "order": order,
                "reconciliation": summary,
                "status": status,
                "progress": line_progress(order),
            }
        )

    query = request.args.get("q", "").strip().lower()
    if query:
        built = [
            row
            for row in built
            if query in (row["order"].supplier_name or "").lower() or query in (row["order"].order_number or "").lower()
        ]

    # Badges describe the rows still on screen after search, not the unfiltered cap.
    counts = {"all": 0, "attention": 0, "awaiting": 0, "reconciled": 0}
    for row in built:
        counts["all"] += 1
        for key, predicate in DESKTOP_ORDER_FILTERS.items():
            if predicate(row["status"]):
                counts[key] += 1

    active_filter = request.args.get("filter", "all")
    predicate = DESKTOP_ORDER_FILTERS.get(active_filter)
    rows = [row for row in built if predicate(row["status"])] if predicate else built

    page = max(request.args.get("page", default=1, type=int), 1)
    total = len(rows)
    start = (page - 1) * DESKTOP_ORDERS_PER_PAGE
    page_rows = rows[start : start + DESKTOP_ORDERS_PER_PAGE]

    return render_template(
        "v2/desktop_orders.html",
        **_desktop_context("orders"),
        rows=page_rows,
        counts=counts,
        active_filter=active_filter,
        query=request.args.get("q", ""),
        page=page,
        per_page=DESKTOP_ORDERS_PER_PAGE,
        total=total,
        range_start=start + 1 if page_rows else 0,
        range_end=start + len(page_rows),
        has_prev=page > 1,
        has_next=start + DESKTOP_ORDERS_PER_PAGE < total,
        orders_truncated=orders_total > DESKTOP_ORDERS_CAP,
        orders_cap=DESKTOP_ORDERS_CAP,
    )


@v2_bp.route("/desktop/orders/<uuid:order_id>", methods=["GET"])
def order_detail_desktop(order_id):
    order = db.session.get(SupplierOrder, order_id)
    if order is None:
        abort(404)

    summary = reconciliation_summary(order)
    progress = line_progress(order)

    return render_template(
        "v2/desktop_order_detail.html",
        **_desktop_context("orders"),
        order=order,
        status=order_status(order, summary),
        progress=progress,
        match_threshold=MATCH_THRESHOLD,
        labels=sorted(order.labels, key=lambda label: label.created_at, reverse=True),
    )


def _render_desktop_upload(*, error=None, status_code=200):
    rendered = render_template(
        "v2/desktop_order_scan_upload.html",
        error=error,
        **_desktop_context("orders"),
    )
    if status_code != 200:
        return rendered, status_code
    return rendered


@v2_bp.route("/desktop/orders/scan", methods=["GET", "POST"])
def order_scan_desktop():
    if request.method == "GET":
        return _render_desktop_upload()

    def render(message, status_code):
        return _render_desktop_upload(error=message, status_code=status_code)

    file, message, status_code = _take_upload("document", kind="order")
    if message:
        return render(message, status_code)

    try:
        order = create_order_from_upload(file)
    except UploadError as exc:
        return _upload_failure(render, message=str(exc), status=400)
    except HttpResponseError:
        current_app.logger.warning("Document Intelligence failed while scanning a desktop order", exc_info=True)
        return render(UPLOAD_ORDER_FAILED, 502)
    except StorageUploadError as exc:
        return _upload_failure(render, message=str(exc), status=502)
    except SQLAlchemyError:
        return _upload_failure(render, message="Could not save the order", status=500)

    return redirect(url_for("v2.order_review_desktop", order_id=order.id))


def _field_confidence_dot_class(confidence):
    if confidence is None:
        return None
    return "matched" if confidence >= CONFIDENCE_FLAG_THRESHOLD else "attention"


def _document_page_boxes(order):
    """Bounding boxes for the header fields + line items, as % offsets over
    the page — real Document Intelligence boundingRegions/polygon data, not
    approximated. Only meaningful when the source document is an image (see
    plan: a PDF page can't be raster-rendered here, so no overlay for those)
    and only when the raw response actually carries polygons (synthetic /
    seeded orders mostly won't).
    """
    documents = (order.raw_result or {}).get("documents") or []
    pages = (order.raw_result or {}).get("pages") or []
    if not documents or not pages:
        return []

    page = pages[0]
    page_w, page_h = page.get("width"), page.get("height")
    if not page_w or not page_h:
        return []

    def box_pct(field):
        regions = (field or {}).get("boundingRegions") or []
        if not regions:
            return None
        polygon = regions[0].get("polygon") or []
        if len(polygon) < 8:
            return None
        xs, ys = polygon[0::2], polygon[1::2]
        return {
            "left": round(min(xs) / page_w * 100, 2),
            "top": round(min(ys) / page_h * 100, 2),
            "width": round((max(xs) - min(xs)) / page_w * 100, 2),
            "height": round((max(ys) - min(ys)) / page_h * 100, 2),
        }

    fields = documents[0].get("fields") or {}
    boxes = []
    for label, key in (("Supplier", "VendorName"), ("Order number", "PurchaseOrder"), ("Order date", "InvoiceDate")):
        field = fields.get(key)
        box = box_pct(field)
        if box:
            confidence = field.get("confidence")
            boxes.append(
                {**box, "label": label, "confidence": confidence, "tone": _field_confidence_dot_class(confidence)}
            )

    for i, item in enumerate(fields.get("Items", {}).get("valueArray") or []):
        description = ((item.get("valueObject") or {}).get("Description")) or {}
        box = box_pct(description)
        if box:
            confidence = description.get("confidence")
            boxes.append(
                {
                    **box,
                    "label": f"Line {i + 1}",
                    "confidence": confidence,
                    "tone": _field_confidence_dot_class(confidence),
                }
            )

    return boxes


@v2_bp.route("/desktop/orders/<uuid:order_id>/review", methods=["GET"])
def order_review_desktop(order_id):
    order = db.session.get(SupplierOrder, order_id)
    if order is None:
        abort(404)

    items = []
    low_confidence_count = 0
    for item in order.items:
        confidence = _item_name_confidence(item)
        if confidence is not None and confidence < CONFIDENCE_FLAG_THRESHOLD:
            low_confidence_count += 1
        items.append({"item": item, "name_confidence": confidence})

    is_image = not order.blob_name.lower().endswith(".pdf")

    return render_template(
        "v2/desktop_order_scan.html",
        **_desktop_context("orders"),
        order=order,
        order_date_confidence=_order_date_confidence(order),
        items=items,
        low_confidence_count=low_confidence_count,
        confidence_threshold=CONFIDENCE_FLAG_THRESHOLD,
        is_image=is_image,
        boxes=_document_page_boxes(order) if is_image else [],
    )


@v2_bp.route("/desktop/exceptions", methods=["GET"])
def exceptions_desktop():
    open_exceptions = _open_exceptions_query().order_by(ProductLabel.created_at.desc()).limit(200).all()
    now = datetime.now(UTC)
    rows = [{"label": label, "age": _age(label, now)} for label in open_exceptions]

    return render_template("v2/desktop_exceptions.html", **_desktop_context("exceptions"), rows=rows)


@v2_bp.route("/desktop/products", methods=["GET"])
def products_desktop():
    products = Product.query.order_by(Product.canonical_name.asc()).limit(500).all()
    with_history = {
        product_id
        for (product_id,) in db.session.query(OrderItem.product_id)
        .filter(OrderItem.product_id.in_([product.id for product in products]), OrderItem.quantity.isnot(None))
        .distinct()
    }
    rows = [{"product": product, "has_history": product.id in with_history} for product in products]

    return render_template("v2/desktop_products.html", **_desktop_context("products"), rows=rows)


@v2_bp.route("/desktop/forecasts", methods=["GET"])
def forecasts_desktop():
    return render_template(
        "v2/desktop_forecasts.html", **_desktop_context("forecasts"), product_rows=_product_forecast_rows()
    )


@v2_bp.route("/desktop/forecasts/<uuid:product_id>", methods=["GET"])
def forecast_desktop(product_id):
    product = db.session.get(Product, product_id)
    if product is None:
        abort(404)

    return render_template(
        "v2/desktop_forecast_detail.html", **_desktop_context("forecasts"), **_forecast_context(product)
    )


def _recent_uploads(limit: int = UPLOADS_LIMIT) -> list[dict]:
    """Newest image scans, order documents, and label photos, merged.

    Shared by the desktop scans table and the phone Scans tab so the two
    lists can't drift into different queries.
    """
    scans = Scan.query.order_by(Scan.created_at.desc()).limit(limit).all()
    orders_with_docs = SupplierOrder.query.order_by(SupplierOrder.created_at.desc()).limit(limit).all()
    labels = ProductLabel.query.join(SupplierOrder).order_by(ProductLabel.created_at.desc()).limit(limit).all()

    return sorted(
        chain(
            (
                {
                    "kind": "scan",
                    "title": scan.source_filename,
                    "subtitle": scan.caption or "Image scan",
                    "created_at": scan.created_at,
                    "is_image": scan.content_type.startswith("image/"),
                    "url": url_for("scans.get_scan_image", scan_id=scan.id),
                }
                for scan in scans
            ),
            (
                {
                    "kind": "order",
                    "title": order.order_number or "Supplier order",
                    "subtitle": order.supplier_name or "Unknown supplier",
                    "created_at": order.created_at,
                    "is_image": not order.blob_name.lower().endswith(".pdf"),
                    "url": url_for("orders.get_order_document", order_id=order.id),
                }
                for order in orders_with_docs
            ),
            (
                {
                    "kind": "label",
                    "title": label.product_name or "Product label",
                    "subtitle": f"Order {label.order.order_number or label.order_id}",
                    "created_at": label.created_at,
                    "is_image": True,
                    "url": url_for("labels.get_label_image", order_id=label.order_id, label_id=label.id),
                }
                for label in labels
            ),
        ),
        key=lambda item: item["created_at"],
        reverse=True,
    )[:limit]


@v2_bp.route("/scans", methods=["GET"])
def scans():
    return render_template(
        "v2/scans.html",
        active_tab="scans",
        today=_today_label(),
        uploads=_recent_uploads(),
    )


@v2_bp.route("/desktop/scans", methods=["GET"])
def scans_desktop():
    return render_template("v2/desktop_scans.html", **_desktop_context("scans"), uploads=_recent_uploads())


@v2_bp.route("/style-tile", methods=["GET"])
def style_tile():
    return render_template("v2/style_tile.html")
