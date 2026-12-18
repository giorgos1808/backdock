"""A label with no order must not break the v2 exception queues.

product_labels.order_id is nullable, but every v2 exception screen is routed
under /orders/<order_id>/..., so the queues used to call url_for with
order_id=None and 500 the page. Order-less labels can come from older
imports; the current upload path always attaches an order.

Needs Postgres.
"""

import uuid

import pytest

from app.extensions import db
from app.models import ProductLabel

pytestmark = pytest.mark.integration

QUEUE_PAGES = ["/v2/", "/v2/dashboard", "/v2/desktop/exceptions"]


@pytest.fixture
def orderless_label(app):
    name = f"Orderless label {uuid.uuid4().hex[:8]}"
    with app.app_context():
        label = ProductLabel(
            order_id=None,
            blob_name="orderless.png",
            blob_url="https://example/orderless.png",
            raw_result={},
            product_name=name,
            match_status="no_order",
        )
        db.session.add(label)
        db.session.commit()
        label_id = label.id

    yield {"id": label_id, "name": name}

    with app.app_context():
        ProductLabel.query.filter_by(id=label_id).delete()
        db.session.commit()


@pytest.mark.parametrize("path", QUEUE_PAGES)
def test_queue_pages_render_with_an_orderless_label(client, orderless_label, path):
    response = client.get(path)

    assert response.status_code == 200, response.get_data(as_text=True)
    # The dashboard's activity feed still lists it by name, without a link,
    # which is right. What must be gone is a Review link to a screen that
    # cannot exist; the label id only ever appears inside such a link.
    assert str(orderless_label["id"]) not in response.get_data(as_text=True)


def test_orderless_label_is_left_out_of_the_open_exceptions(app, orderless_label):
    from app.routes.v2 import _open_exceptions_query

    with app.app_context():
        ids = {label_id for (label_id,) in _open_exceptions_query().with_entities(ProductLabel.id)}

    assert orderless_label["id"] not in ids
