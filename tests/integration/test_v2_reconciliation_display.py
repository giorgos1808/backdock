"""v2 reconciliation counts, exception routing, and the display copy around them.

Needs Postgres (the routes read and write it).
"""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest

from app.extensions import db
from app.models import OrderItem, Product, ProductLabel, SupplierOrder
from app.services.reconciliation import MATCH_THRESHOLD

pytestmark = pytest.mark.integration

FAR_FUTURE = datetime(2099, 12, 18, 15, 7, tzinfo=UTC)


def _order(**kwargs):
    defaults = {
        "supplier_name": "Display Supplier",
        "order_number": "4488",
        "blob_name": "zz-reconciliation-blob-127e.pdf",
        "blob_url": "https://blob.example/zz-reconciliation-blob-127e.pdf",
        "raw_result": {},
        "created_at": FAR_FUTURE,
    }
    defaults.update(kwargs)
    order = SupplierOrder(**defaults)
    db.session.add(order)
    db.session.flush()
    return order


def _item(order, name, *, quantity=None, product=None, raw_line=None, unit_price=None):
    item = OrderItem(
        order_id=order.id,
        product_name=name,
        quantity=quantity,
        unit_price=unit_price,
        product_id=product.id if product else None,
        raw_line=raw_line,
    )
    db.session.add(item)
    db.session.flush()
    return item


def _label(order, name, status, *, item=None, created_at=None, expiration_date=None, score=None, lot=None):
    label = ProductLabel(
        order_id=order.id,
        matched_order_item_id=item.id if item else None,
        blob_name=f"{name}.jpg",
        blob_url=f"https://blob.example/{name}.jpg",
        raw_result={},
        product_name=name,
        match_status=status,
        match_score=score,
        lot_number=lot,
        expiration_date=expiration_date,
        created_at=created_at or FAR_FUTURE,
    )
    db.session.add(label)
    db.session.flush()
    return label


def _cleanup(order_ids, product_ids):
    if order_ids:
        ProductLabel.query.filter(ProductLabel.order_id.in_(order_ids)).delete(synchronize_session=False)
        OrderItem.query.filter(OrderItem.order_id.in_(order_ids)).delete(synchronize_session=False)
        SupplierOrder.query.filter(SupplierOrder.id.in_(order_ids)).delete(synchronize_session=False)
    if product_ids:
        Product.query.filter(Product.id.in_(product_ids)).delete(synchronize_session=False)
    db.session.commit()


@pytest.fixture
def dock_queue(app):
    with app.app_context():
        order = _order(supplier_name="Dock Queue ZZ", order_number="DQ-1", blob_name="dock-queue-zz.pdf")
        labels = {}
        for index in range(1, 7):
            labels[f"open-{index}"] = _label(
                order,
                f"Open Slot ZZ {index}",
                "unmatched" if index < 5 else ("expired" if index == 5 else "no_order"),
                created_at=FAR_FUTURE + timedelta(minutes=index),
                expiration_date=date.today() - timedelta(days=1) if index == 5 else None,
            )
        labels["rejected"] = _label(
            order,
            "Resolved Rejected Tin ZZ",
            "rejected",
            created_at=FAR_FUTURE + timedelta(minutes=20),
        )
        labels["marked"] = _label(
            order,
            "Resolved Markdown Tin ZZ",
            "accepted_expired",
            created_at=FAR_FUTURE + timedelta(minutes=21),
            expiration_date=date.today() - timedelta(days=2),
        )
        db.session.commit()
        ids = {"order": order.id, **{key: label.id for key, label in labels.items()}}

    yield ids

    with app.app_context():
        _cleanup([ids["order"]], [])


@pytest.fixture
def receiving_order(app):
    with app.app_context():
        product = Product(canonical_name="Display Yogurt ZZ", unit_of_measure="kg")
        db.session.add(product)
        db.session.flush()
        order = _order(supplier_name="Receiving Chips ZZ", order_number="RC-9")
        matched_item = _item(order, "Yogurt", quantity=6, product=product)
        marked_item = _item(order, "Feta", quantity=4)
        rejected_item = _item(order, "Olives", quantity=3)
        waiting_item = _item(order, "Rice", quantity=2)
        labels = {
            "matched": _label(order, "Yogurt label", "matched", item=matched_item, score=96),
            "marked": _label(
                order,
                "Feta label",
                "accepted_expired",
                item=marked_item,
                expiration_date=date.today() - timedelta(days=1),
            ),
            "rejected": _label(order, "Olives label", "rejected", item=rejected_item),
        }
        db.session.commit()
        ids = {
            "order": order.id,
            "product": product.id,
            "waiting": waiting_item.id,
            **{key: label.id for key, label in labels.items()},
        }

    yield ids

    with app.app_context():
        _cleanup([ids["order"]], [ids["product"]])


@pytest.fixture
def scan_result_order(app):
    with app.app_context():
        order = _order(supplier_name="Acme Foods", order_number="4488")
        line = _item(order, "Yogurt", quantity=6)
        other = _item(order, "Rice", quantity=2)
        labels = {
            "matched": _label(
                order,
                "Matched Yogurt ZZ",
                "matched",
                item=line,
                score=96,
                expiration_date=date.today() + timedelta(days=40),
            ),
            "expired": _label(
                order,
                "Expired Feta ZZ",
                "expired",
                item=other,
                score=91,
                expiration_date=date.today(),
            ),
            "unmatched": _label(order, "Unmatched Oil ZZ", "unmatched", score=40),
            "no_order": _label(order, "No Order Honey ZZ", "no_order"),
            "past": _label(
                order,
                "Past Cheese ZZ",
                "expired",
                expiration_date=date.today() - timedelta(days=4),
                score=90,
            ),
        }
        db.session.commit()
        ids = {"order": order.id, **{key: label.id for key, label in labels.items()}}

    yield ids

    with app.app_context():
        _cleanup([ids["order"]], [])


@pytest.fixture
def copy_order(app):
    with app.app_context():
        order = _order(
            supplier_name="Acme Foods",
            order_number="4488",
            blob_name="zz-reconciliation-blob-127e.pdf",
            order_date=date(2026, 9, 12),
        )
        _item(
            order,
            "Low confidence yogurt",
            quantity=None,
            raw_line={"Description": {"confidence": 0.42}},
        )
        _item(order, "Priced rice", quantity=4, unit_price=1.5)
        _label(order, "Blank score label", "unmatched")
        phone = _order(
            supplier_name="Phone Rows ZZ",
            order_number="PH-7",
            blob_name="phone-rows-zz.pdf",
            created_at=datetime(2099, 3, 4, 15, 7, tzinfo=UTC),
        )
        phone_line = _item(phone, "Phone yogurt", quantity=1)
        _label(phone, "Phone expired", "expired", item=phone_line, expiration_date=date.today() - timedelta(days=1))
        _label(phone, "Phone unmatched", "unmatched", score=12)
        _label(phone, "Phone no order", "no_order")
        repeat = _order(supplier_name="Repeat Dock Supplier ZZ", order_number="RP-1", blob_name="repeat-zz.pdf")
        repeat_line = _item(repeat, "Short dated", quantity=1)
        noted_at = datetime.now(UTC)
        first = _label(
            repeat,
            "Repeat one",
            "expired",
            item=repeat_line,
            expiration_date=date.today() - timedelta(days=3),
            created_at=noted_at,
        )
        _label(
            repeat,
            "Repeat two",
            "expired",
            expiration_date=date.today() - timedelta(days=2),
            created_at=noted_at - timedelta(minutes=1),
        )
        db.session.commit()
        ids = {
            "order": order.id,
            "phone": phone.id,
            "repeat": repeat.id,
            "repeat_label": first.id,
        }

    yield ids

    with app.app_context():
        _cleanup([ids["order"], ids["phone"], ids["repeat"]], [])


@pytest.fixture
def recount_orders(app):
    with app.app_context():
        attention = _order(supplier_name="RecountZZ127e Alpha", order_number="RA-1", blob_name="recount-a.pdf")
        _item(attention, "Alpha line", quantity=1)
        _label(attention, "Alpha unmatched", "unmatched", score=10)
        reconciled = _order(supplier_name="RecountZZ127e Beta", order_number="RB-2", blob_name="recount-b.pdf")
        line = _item(reconciled, "Beta line", quantity=1)
        _label(reconciled, "Beta matched", "matched", item=line, score=99)
        awaiting = _order(supplier_name="RecountZZ127e Gamma", order_number="RG-3", blob_name="recount-c.pdf")
        _item(awaiting, "Gamma line", quantity=1)
        other = _order(supplier_name="Other Supplier ZZ127e", order_number="OT-9", blob_name="other-zz.pdf")
        _item(other, "Other line", quantity=1)
        _label(other, "Other unmatched", "unmatched", score=10)
        db.session.commit()
        ids = [attention.id, reconciled.id, awaiting.id, other.id]

    yield ids

    with app.app_context():
        _cleanup(ids, [])


def test_dock_queue_is_open_exceptions_and_the_badge_is_the_real_total(client, app, dock_queue):
    with app.app_context():
        expected = ProductLabel.query.filter(
            ProductLabel.match_status.in_(["unmatched", "expired", "no_order"])
        ).count()

    html = client.get("/v2/").get_data(as_text=True)

    assert expected >= 6
    assert f'class="bd-chip bd-chip--danger">{expected}</span>' in html
    assert "Showing 5 of " + str(expected) in html
    assert "Open Slot ZZ 6" in html
    assert "Resolved Rejected Tin ZZ" not in html
    assert "Resolved Markdown Tin ZZ" not in html
    assert "supplier report" not in html
    assert "0.0001" not in html


def test_label_result_sends_open_exceptions_to_the_exception_screen(client, scan_result_order):
    order_id = scan_result_order["order"]

    for key in ("unmatched", "expired", "no_order", "past"):
        html = client.get(f"/v2/orders/{order_id}/labels/{scan_result_order[key]}").get_data(as_text=True)
        assert "Accept &amp; scan next" not in html
        assert "Resolve exception" in html
        assert f"/labels/{scan_result_order[key]}/exception#reassign" in html
        assert f'href="/v2/orders/{order_id}"' not in html

    past = client.get(f"/v2/orders/{order_id}/labels/{scan_result_order['past']}").get_data(as_text=True)
    assert "Expired on arrival" in past
    assert "days of shelf life left" not in past

    today = client.get(f"/v2/orders/{order_id}/labels/{scan_result_order['expired']}").get_data(as_text=True)
    assert "Expired on arrival" in today
    assert "days of shelf life left" not in today

    matched = client.get(f"/v2/orders/{order_id}/labels/{scan_result_order['matched']}").get_data(as_text=True)
    assert "Accept &amp; scan next" in matched
    assert f"/labels/{scan_result_order['matched']}/exception#reassign" in matched
    assert f'href="/v2/orders/{order_id}"' not in matched
    assert "days of shelf life left" in matched

    exception = client.get(
        f"/v2/orders/{order_id}/labels/{scan_result_order['unmatched']}/exception"
    ).get_data(as_text=True)
    assert 'id="reassign"' in exception


def test_receiving_shows_handled_labels_without_counting_them_matched(client, receiving_order):
    html = client.get(f"/v2/orders/{receiving_order['order']}").get_data(as_text=True)

    assert ">1<small> / 4</small>" in html
    assert ">3<small> / 4</small>" not in html
    assert ">4<small> / 4</small>" not in html
    assert "bd-chip--neutral" in html
    assert "Rejected" in html
    assert "Marked down" in html
    assert "6 kg" in html
    assert "2 τεμ" in html
    assert "0.0001" not in html
    assert "bd-progress__seg--matched" in html
    assert "bd-progress__seg--waiting" in html
    assert "flex-grow: 0" not in html


def test_exception_confirms_reject_then_offers_undo_and_back(client, app, scan_result_order):
    order_id = scan_result_order["order"]
    label_id = scan_result_order["unmatched"]
    page = client.get(f"/v2/orders/{order_id}/labels/{label_id}/exception")
    html = page.get_data(as_text=True)

    assert "Confirm reject" not in html
    assert f"/labels/{label_id}/exception?confirm=reject" in html

    confirm = client.get(f"/v2/orders/{order_id}/labels/{label_id}/exception", query_string={"confirm": "reject"})
    confirm_html = confirm.get_data(as_text=True)
    assert "Reject this label and flag it to the supplier?" in confirm_html
    assert "Confirm reject" in confirm_html
    assert ">Undo</a>" in confirm_html
    assert "Back to this order" in confirm_html

    resolved = client.post(
        f"/v2/orders/{order_id}/labels/{label_id}/resolve",
        data={"action": "reject"},
        follow_redirects=True,
    )
    resolved_html = resolved.get_data(as_text=True)
    assert "Rejected and flagged to supplier." in resolved_html
    assert 'name="action" value="undo"' in resolved_html
    assert "Back to this order" in resolved_html

    undone = client.post(
        f"/v2/orders/{order_id}/labels/{label_id}/resolve",
        data={"action": "undo"},
        follow_redirects=True,
    )
    assert "No matching line found" in undone.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(ProductLabel, label_id).match_status == "unmatched"

    expired_id = scan_result_order["expired"]
    marked = client.get(
        f"/v2/orders/{order_id}/labels/{expired_id}/exception",
        query_string={"confirm": "accept_anyway"},
    )
    assert "Confirm mark-down" in marked.get_data(as_text=True)
    assert "Back to this order" in marked.get_data(as_text=True)


def test_repeat_note_does_not_mention_a_supplier_report(client, copy_order):
    html = client.get(f"/v2/orders/{copy_order['repeat']}/labels/{copy_order['repeat_label']}/exception").get_data(
        as_text=True
    )

    assert "short-dated delivery from Repeat Dock Supplier ZZ" in html
    assert "supplier report" not in html


def test_phone_orders_separate_counts_and_show_date_and_time(client, copy_order):
    html = client.get("/v2/orders").get_data(as_text=True)
    window = html[html.find("Phone Rows ZZ") : html.find("Phone Rows ZZ") + 900]

    assert "04 Mar 2099 · 15:07" in window
    assert "1 unmatched" in window
    assert "1 expired" in window
    assert "1 no order" in window
    assert "3 unmatched" not in window
    assert "0.0001" not in window


def test_phone_and_desktop_lists_say_when_they_are_truncated(client, app, copy_order):
    with patch("app.routes.v2.PHONE_ORDERS_CAP", 1):
        phone = client.get("/v2/orders").get_data(as_text=True)
    assert "Showing the latest 1 orders." in phone

    with patch("app.routes.v2.DESKTOP_ORDERS_CAP", 1):
        desktop = client.get("/v2/desktop/orders").get_data(as_text=True)
    assert "Showing the latest 1 orders." in desktop


def test_desktop_filter_badges_follow_the_search(client, recount_orders):
    html = client.get("/v2/desktop/orders", query_string={"q": "RecountZZ127e"}).get_data(as_text=True)

    assert 'class="bd-filter__n">3</span>' in html
    assert 'class="bd-filter__count">1</span>' in html
    assert html.count('class="bd-filter__n">1</span>') >= 2
    assert "Other Supplier ZZ127e" not in html
    assert "RecountZZ127e Alpha" in html


def test_document_titles_units_threshold_and_dashes(client, copy_order):
    order_id = copy_order["order"]

    detail = client.get(f"/v2/desktop/orders/{order_id}").get_data(as_text=True)
    assert "Acme Foods · #4488" in detail
    assert "zz-reconciliation-blob-127e.pdf" not in detail
    assert "Unit price" in detail
    assert f"threshold {MATCH_THRESHOLD}" in detail
    assert "&amp;mdash;" not in detail
    assert "—" in detail
    assert "0.0001" not in detail

    with patch("app.routes.v2.MATCH_THRESHOLD", 91):
        patched = client.get(f"/v2/desktop/orders/{order_id}").get_data(as_text=True)
    assert "threshold 91" in patched
    assert "threshold 88" not in patched

    review = client.get(f"/v2/desktop/orders/{order_id}/review").get_data(as_text=True)
    assert "Acme Foods · #4488" in review
    assert "zz-reconciliation-blob-127e.pdf" not in review
    assert "&amp;mdash;" not in review
    assert "—" in review

    scan = client.get(f"/v2/orders/{order_id}/scan").get_data(as_text=True)
    assert "Acme Foods · #4488" in scan
    assert "zz-reconciliation-blob-127e.pdf" not in scan
    assert "tap to correct" not in scan
    assert "name 0.42" in scan
