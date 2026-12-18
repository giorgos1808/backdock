"""Back stays on the screen that opened the flow, and v2 stops leaking into v1.

Needs Postgres (the routes read and write it). Azure is mocked: image-mode
posts never leave the process.
"""

import io
import re
from datetime import UTC, datetime, timedelta
from html import unescape
from unittest.mock import patch
from urllib.parse import unquote

import pytest

from app.extensions import db
from app.models import ProductLabel, Scan, SupplierOrder

pytestmark = pytest.mark.integration

MISSING_ORDER = "00000000-0000-0000-0000-000000000000"
RAW_ANALYSIS = {
    "captionResult": {"text": "A crate of yogurt", "confidence": 0.9},
    "tagsResult": {"values": []},
    "readResult": {"blocks": [{"lines": [{"text": "YOGURT 400g"}, {"text": "LOT 77"}]}]},
}


def _hrefs(html: str) -> list[str]:
    return [unquote(unescape(match)) for match in re.findall(r'href="([^"]*)"', html)]


def _back_href(html: str) -> str:
    match = re.search(r'href="([^"]*)" aria-label="Back"', html)
    assert match, html
    return unquote(unescape(match.group(1)))


def _href_before(html: str, label: str) -> str:
    index = html.find(label)
    assert index != -1, html
    window = html[max(0, index - 800) : index]
    found = re.findall(r'href="([^"]*)"', window)
    assert found, html
    return unquote(unescape(found[-1]))


@pytest.fixture
def two_orders(app):
    # Far-future timestamps so these rows sort ahead of anything else open.
    now = datetime(2099, 1, 3, 12, 0, tzinfo=UTC)
    with app.app_context():
        alpha = SupplierOrder(
            supplier_name="Alpha Foods",
            order_number="A-100",
            blob_name="alpha.pdf",
            blob_url="https://blob.example/alpha.pdf",
            raw_result={},
        )
        beta = SupplierOrder(
            supplier_name="Beta Supply",
            order_number="B-200",
            blob_name="beta.pdf",
            blob_url="https://blob.example/beta.pdf",
            raw_result={},
        )
        db.session.add_all([alpha, beta])
        db.session.flush()
        current = ProductLabel(
            order_id=alpha.id,
            blob_name="current.jpg",
            blob_url="https://blob.example/current.jpg",
            raw_result={},
            product_name="Current Yogurt",
            match_status="unmatched",
            created_at=now,
        )
        sibling = ProductLabel(
            order_id=alpha.id,
            blob_name="sibling.jpg",
            blob_url="https://blob.example/sibling.jpg",
            raw_result={},
            product_name="Sibling Milk",
            match_status="unmatched",
            created_at=now - timedelta(minutes=2),
        )
        other = ProductLabel(
            order_id=beta.id,
            blob_name="other.jpg",
            blob_url="https://blob.example/other.jpg",
            raw_result={},
            product_name="Other Cheese",
            match_status="unmatched",
            created_at=now - timedelta(minutes=1),
        )
        db.session.add_all([current, sibling, other])
        db.session.commit()
        ids = {
            "alpha": alpha.id,
            "beta": beta.id,
            "current": current.id,
            "sibling": sibling.id,
            "other": other.id,
        }

    yield ids

    with app.app_context():
        ProductLabel.query.filter(ProductLabel.id.in_([ids["current"], ids["sibling"], ids["other"]])).delete(
            synchronize_session=False
        )
        SupplierOrder.query.filter(SupplierOrder.id.in_([ids["alpha"], ids["beta"]])).delete(synchronize_session=False)
        db.session.commit()


def test_desktop_entry_points_thread_return_to_into_back(client, two_orders):
    alpha = two_orders["alpha"]
    current = two_orders["current"]

    detail = client.get(f"/v2/desktop/orders/{alpha}").get_data(as_text=True)
    continue_href = _href_before(detail, "Continue on phone")
    assert continue_href.startswith(f"/v2/orders/{alpha}")
    assert f"return_to=/v2/desktop/orders/{alpha}" in continue_href

    receiving = client.get(continue_href)
    assert receiving.status_code == 200
    receiving_html = receiving.get_data(as_text=True)
    assert _back_href(receiving_html) == f"/v2/desktop/orders/{alpha}"

    exception_href = next(href for href in _hrefs(receiving_html) if f"/labels/{current}/exception" in href)
    assert f"return_to=/v2/orders/{alpha}" in exception_href
    exception = client.get(exception_href)
    assert exception.status_code == 200
    exception_back = _back_href(exception.get_data(as_text=True))
    assert exception_back.startswith(f"/v2/orders/{alpha}")
    assert f"return_to=/v2/desktop/orders/{alpha}" in exception_back

    dashboard = client.get("/v2/dashboard").get_data(as_text=True)
    review = next(href for href in _hrefs(dashboard) if f"/labels/{current}/exception" in href)
    assert "scope=queue" in review
    assert "return_to=/v2/dashboard" in review
    reviewed = client.get(review)
    assert reviewed.status_code == 200
    assert _back_href(reviewed.get_data(as_text=True)) == "/v2/dashboard"

    exceptions = client.get("/v2/desktop/exceptions").get_data(as_text=True)
    desktop_review = next(href for href in _hrefs(exceptions) if f"/labels/{current}/exception" in href)
    assert "scope=queue" in desktop_review
    assert "return_to=/v2/desktop/exceptions" in desktop_review
    opened = client.get(desktop_review)
    assert _back_href(opened.get_data(as_text=True)) == "/v2/desktop/exceptions"


@pytest.mark.parametrize(
    "return_to",
    [
        "https://evil.example/phish",
        "//evil.example/phish",
        "/gallery",
        "/v2/../gallery",
    ],
)
def test_unsafe_return_to_falls_back_and_is_not_echoed(client, two_orders, return_to):
    alpha = two_orders["alpha"]
    current = two_orders["current"]

    receiving = client.get(f"/v2/orders/{alpha}", query_string={"return_to": return_to})
    assert receiving.status_code == 200
    receiving_html = receiving.get_data(as_text=True)
    assert _back_href(receiving_html) == "/v2/orders"
    assert "evil.example" not in receiving_html

    exception = client.get(
        f"/v2/orders/{alpha}/labels/{current}/exception",
        query_string={"return_to": return_to},
    )
    assert exception.status_code == 200
    exception_html = exception.get_data(as_text=True)
    assert _back_href(exception_html) == f"/v2/orders/{alpha}"
    assert "evil.example" not in exception_html
    assert "/gallery" not in _back_href(exception_html)


def test_phone_scans_tab_stays_in_v2(client):
    dock = client.get("/v2/").get_data(as_text=True)
    assert 'href="/v2/scans"' in dock
    assert 'href="/gallery"' not in dock

    scans = client.get("/v2/scans")
    assert scans.status_code == 200
    html = scans.get_data(as_text=True)
    assert 'class="bd-tab is-active" href="/v2/scans"' in html
    assert 'href="/gallery"' not in html
    assert "bd-tabbar" in html


def test_v1_scan_json_contract_is_unchanged_and_v2_image_renders_html(client, app):
    missing = client.post("/scan", data={}, headers={"Accept": "application/json"})
    assert missing.status_code == 400
    assert missing.get_json()["error"] == "No file part named 'image' in the request"

    rejected = client.post(
        "/scan",
        data={"image": (io.BytesIO(b"x"), "notes.txt")},
        headers={"Accept": "application/json"},
    )
    assert rejected.status_code == 400
    assert rejected.get_json()["error"].startswith("Unsupported file type")

    def _upload():
        # Real JPEG magic: the shared scan service rejects bytes that do not
        # match the extension, which is the upload check from the security work.
        return {"image": (io.BytesIO(b"\xff\xd8\xfffake"), "crate.jpg")}

    try:
        with (
            patch.object(app.vision_analyzer, "analyze", return_value=RAW_ANALYSIS),
            patch.object(
                app.blob_storage, "upload", return_value=("scans/crate.jpg", "https://blob.example/crate.jpg")
            ),
        ):
            as_json = client.post("/scan", data=_upload(), headers={"Accept": "application/json"})
            as_html = client.post("/scan", data=_upload(), headers={"Accept": "text/html"})
            v2 = client.post("/v2/scan/image", data=_upload(), headers={"Accept": "application/json"})

        assert as_json.status_code == 200
        assert as_json.is_json
        body = as_json.get_json()
        assert set(body) == {"id", "lines"}
        assert body["lines"] == ["YOGURT 400g", "LOT 77"]

        v1_html = as_html.get_data(as_text=True)
        assert as_html.status_code == 200
        assert "Scan complete" in v1_html
        assert "Image scanned" not in v1_html

        v2_html = v2.get_data(as_text=True)
        assert v2.status_code == 200
        assert v2.is_json is False
        assert "Image scanned" in v2_html
        assert "crate.jpg" in v2_html
        assert "YOGURT 400g" in v2_html
        assert "A crate of yogurt" in v2_html
        assert 'href="/v2/scans"' in v2_html

        listed = client.get("/v2/scans").get_data(as_text=True)
        assert "crate.jpg" in listed
        assert 'href="/gallery"' not in listed
    finally:
        with app.app_context():
            Scan.query.filter_by(source_filename="crate.jpg").delete(synchronize_session=False)
            db.session.commit()


def test_label_mode_without_an_order_redirects_and_order_mode_can_pick_a_pdf(client, two_orders):
    alpha = two_orders["alpha"]

    missing = client.get("/v2/scan", query_string={"mode": "label"})
    assert missing.status_code == 302
    assert missing.headers["Location"].endswith("/v2/orders")

    unknown = client.get("/v2/scan", query_string={"mode": "label", "order_id": MISSING_ORDER})
    assert unknown.status_code == 404

    order_mode = client.get("/v2/scan").get_data(as_text=True)
    assert 'capture="environment"' not in order_mode
    assert "Pick an order first to scan a label." in order_mode
    assert "is-disabled" in order_mode
    assert "mode=label" not in order_mode
    assert "Use this file" in order_mode

    image_mode = client.get("/v2/scan", query_string={"mode": "image"}).get_data(as_text=True)
    assert 'capture="environment"' in image_mode
    assert "Pick an order first to scan a label." in image_mode

    with_order = client.get("/v2/scan", query_string={"mode": "order", "order_id": str(alpha)})
    assert with_order.status_code == 200
    with_order_html = with_order.get_data(as_text=True)
    assert 'capture="environment"' not in with_order_html
    assert "Pick an order first" not in with_order_html
    label_href = next(href for href in _hrefs(with_order_html) if "mode=label" in href)
    assert str(alpha) in label_href
    switched = client.get(label_href)
    assert switched.status_code == 200
    switched_html = switched.get_data(as_text=True)
    assert 'capture="environment"' in switched_html

    # Switching Order → back to Label keeps the order instead of 404ing.
    order_href = next(href for href in _hrefs(switched_html) if "mode=order" in href)
    assert str(alpha) in order_href
    back_on_order = client.get(order_href)
    assert back_on_order.status_code == 200
    assert 'capture="environment"' not in back_on_order.get_data(as_text=True)
    again = next(href for href in _hrefs(back_on_order.get_data(as_text=True)) if "mode=label" in href)
    assert client.get(again).status_code == 200


def test_skip_stays_on_the_order_unless_opened_from_the_queue(client, two_orders):
    alpha = two_orders["alpha"]
    beta = two_orders["beta"]
    current = two_orders["current"]
    sibling = two_orders["sibling"]
    other = two_orders["other"]

    scoped = client.get(f"/v2/orders/{alpha}/labels/{current}/exception")
    assert scoped.status_code == 200
    scoped_html = scoped.get_data(as_text=True)
    assert "Alpha Foods" in scoped_html
    assert "A-100" in scoped_html
    assert "Beta Supply" not in scoped_html
    assert "Other Cheese" not in scoped_html
    skip = _href_before(scoped_html, "Skip")
    assert f"/v2/orders/{alpha}/labels/{sibling}/exception" in skip
    assert str(other) not in skip
    assert "scope=queue" not in skip
    assert "Sibling Milk" in scoped_html

    queued = client.get(
        f"/v2/orders/{alpha}/labels/{current}/exception",
        query_string={"scope": "queue", "return_to": "/v2/dashboard"},
    )
    queued_html = queued.get_data(as_text=True)
    assert "Alpha Foods" in queued_html
    assert "Beta Supply" in queued_html
    queue_skip = _href_before(queued_html, "Skip")
    assert f"/v2/orders/{beta}/labels/{other}/exception" in queue_skip
    assert "scope=queue" in queue_skip
    assert "return_to=/v2/dashboard" in queue_skip

    followed = client.get(queue_skip)
    assert followed.status_code == 200
    followed_html = followed.get_data(as_text=True)
    assert "Beta Supply" in followed_html
    assert "B-200" in followed_html
    assert _back_href(followed_html) == "/v2/dashboard"
