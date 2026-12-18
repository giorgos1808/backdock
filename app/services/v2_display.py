"""Pure display helpers for the v2 screens.

These sit beside `reconciliation_summary` and do not replace it. v1 JSON
routes keep returning that dict unchanged, including the historical quirk
that an expired line is counted inside `matched_items`.
"""

from datetime import date

# Catalogue lines in this app are counted in pieces when no unit was stored.
_FALLBACK_UNIT = "τεμ"


def line_progress(order) -> dict:
    """Line-item progress for the v2 bars.

    Each order line is counted once:

    - ``expired`` when any open expired label points at it. That line is not
      also counted as matched.
    - ``matched`` when a matched label points at it and no expired label does.
    - ``missing`` otherwise. A line that only a rejected or accepted-expired
      label points at stays missing, so resolving an exception does not
      inflate the matched count.

    ``unmatched`` and ``no_order`` are label counts. They do not occupy a
    line, so they are reported beside the bar and are never segments.

    ``segments`` drops any bucket whose count is zero, so a template can
    render ``flex-grow: count`` without a zero-width sliver. ``unscanned_items``
    is the missing lines that do not already have a rejected or marked-down
    label to show in their place.
    """
    items = list(getattr(order, "items", None) or [])
    labels = list(getattr(order, "labels", None) or [])
    item_ids = {item.id for item in items}

    expired_ids: set = set()
    matched_ids: set = set()
    handled_ids: set = set()
    for label in labels:
        item_id = getattr(label, "matched_order_item_id", None)
        if item_id not in item_ids:
            continue
        status = getattr(label, "match_status", None)
        if status == "expired":
            expired_ids.add(item_id)
        elif status == "matched":
            matched_ids.add(item_id)
        elif status in ("rejected", "accepted_expired"):
            handled_ids.add(item_id)

    matched_ids -= expired_ids
    missing_items = [item for item in items if item.id not in matched_ids and item.id not in expired_ids]
    unscanned_items = [item for item in missing_items if item.id not in handled_ids]

    matched = len(matched_ids)
    expired = len(expired_ids)
    missing = len(missing_items)
    segments = []
    if matched:
        segments.append({"tone": "matched", "count": matched})
    if expired:
        segments.append({"tone": "expired", "count": expired})
    if missing:
        segments.append({"tone": "waiting", "count": missing})

    return {
        "matched": matched,
        "expired": expired,
        "missing": missing,
        "unmatched": sum(1 for label in labels if getattr(label, "match_status", None) == "unmatched"),
        "no_order": sum(1 for label in labels if getattr(label, "match_status", None) == "no_order"),
        "total": len(items),
        "segments": segments,
        "unscanned_items": unscanned_items,
    }


def document_title(order) -> str:
    """Human title for a scanned order document.

    ``Supplier · #1234`` when both are known, otherwise ``Order #1234``.
    A supplier with no number keeps the supplier name. Neither falls back
    to ``Order`` rather than the storage blob name.
    """
    supplier = (getattr(order, "supplier_name", None) or "").strip()
    number = (getattr(order, "order_number", None) or "").strip()
    if supplier and number:
        return f"{supplier} · #{number}"
    if number:
        return f"Order #{number}"
    if supplier:
        return supplier
    return "Order"


def line_unit(item) -> str:
    """The line's catalog unit, or τεμ when the product has none."""
    product = getattr(item, "product", None) if item is not None else None
    unit = getattr(product, "unit_of_measure", None) if product is not None else None
    if unit is not None:
        text = str(unit).strip()
        if text:
            return text
    return _FALLBACK_UNIT


def restored_match_status(label) -> str:
    """Open status a rejected or marked-down label returns to on Undo.

    Those actions only rewrite ``match_status``. The order, the matched
    line, and the expiry date still describe the exception `match_label`
    would have filed, so Undo can put that status back without a new guess.
    """
    order = getattr(label, "order", None)
    items = list(getattr(order, "items", None) or []) if order is not None else []
    if order is None or not items:
        return "no_order"
    if getattr(label, "matched_order_item_id", None) is None:
        return "unmatched"
    expiration = getattr(label, "expiration_date", None)
    if expiration is not None and expiration <= date.today():
        return "expired"
    return "matched"


def forecast_method_display(method: str | None) -> dict[str, str]:
    """Friendly label for a stored forecast ``method``.

    ``generate_forecast`` keeps writing ``baseline`` or ``ml:<version>``
    (including ``ml:local``). A heuristic method, when one is stored, stays
    stored as ``heuristic`` or ``heuristic:<name>``. This only chooses the
    words the v2 screens print. ``kind`` is ``model``, ``heuristic``,
    ``baseline``, or ``other``, so a template can style a registered model
    differently without inspecting the raw string.
    """
    raw = method.strip() if isinstance(method, str) else ""
    lowered = raw.lower()

    if lowered.startswith("ml:"):
        version = raw.split(":", 1)[1].strip()
        if version.lower() == "local":
            label = "Local model"
        elif version:
            label = f"Model v{version}"
        else:
            label = "Model"
        return {"label": label, "kind": "model"}

    if lowered == "heuristic" or lowered.startswith("heuristic:"):
        detail = raw.split(":", 1)[1].strip() if ":" in raw else ""
        detail = " ".join(detail.replace("_", " ").split())
        label = f"Heuristic · {detail}" if detail else "Heuristic"
        return {"label": label, "kind": "heuristic"}

    if lowered in {"", "baseline"}:
        return {"label": "Rolling average", "kind": "baseline"}

    words = " ".join(raw.replace("_", " ").split())
    label = words[:1].upper() + words[1:] if words else "Rolling average"
    return {"label": label, "kind": "other"}


def forecast_comparison_label(method: str | None, baseline: float | None, count: int = 3) -> str | None:
    """Second chip beside the method label.

    The method chip already names the approach, so this one must say
    something else. ``count`` is how many orders actually went into the
    rolling average (the window, or fewer when history is shorter). A
    rolling average names itself; the chip says that count. A model or
    heuristic chip is the rolling average being compared with the suggestion.
    """
    if baseline is None:
        return None
    used = max(int(count), 0)
    if forecast_method_display(method)["kind"] == "baseline":
        noun = "order" if used == 1 else "orders"
        return f"last {used} {noun}"
    return f"{used}-order avg {float(baseline):.1f}"
