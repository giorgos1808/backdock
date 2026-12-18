"""v2 forecast landing, friendly method labels, and autoescaped ranges.

Needs Postgres (the routes read it). Stored ``method`` values and the v1
JSON forecast stay raw ``ml:<version>`` / ``baseline`` / ``heuristic:…``.
"""

from datetime import UTC, date, datetime

import pytest

from app.extensions import db
from app.models import OrderItem, Product, ProductForecast, SupplierOrder

pytestmark = pytest.mark.integration

FAR = datetime(2099, 8, 1, 12, 0, tzinfo=UTC)
OLDER = datetime(2090, 1, 1, tzinfo=UTC)


def _order(number, when):
    order = SupplierOrder(
        supplier_name="Forecast Labels",
        order_number=number,
        order_date=date(2099, 3, 1),
        blob_name=f"{number}.pdf",
        blob_url=f"https://blob.example/{number}.pdf",
        raw_result={},
        created_at=when,
    )
    db.session.add(order)
    db.session.flush()
    return order


def _item(order, product, quantity):
    db.session.add(
        OrderItem(
            order_id=order.id,
            product_id=product.id,
            product_name=product.canonical_name,
            quantity=quantity,
        )
    )


def _forecast(product, quantity, method, when):
    forecast = ProductForecast(
        product_id=product.id,
        predicted_quantity=quantity,
        method=method,
        predicted_at=when,
    )
    db.session.add(forecast)
    return forecast


def _cleanup(order_ids, product_ids):
    if product_ids:
        ProductForecast.query.filter(ProductForecast.product_id.in_(product_ids)).delete(synchronize_session=False)
    if order_ids:
        OrderItem.query.filter(OrderItem.order_id.in_(order_ids)).delete(synchronize_session=False)
        SupplierOrder.query.filter(SupplierOrder.id.in_(order_ids)).delete(synchronize_session=False)
    if product_ids:
        Product.query.filter(Product.id.in_(product_ids)).delete(synchronize_session=False)
    db.session.commit()


@pytest.fixture
def forecast_catalog(app):
    with app.app_context():
        milk = Product(canonical_name="AA Forecast Milk", category="Dairy", unit_of_measure="kg")
        bread = Product(canonical_name="AA Forecast Bread", category="Bakery", unit_of_measure="ea")
        seasonal = Product(canonical_name="AA Forecast Seasonal", category="Produce", unit_of_measure="kg")
        bare = Product(canonical_name="AA Forecast Bare", category="Empty")
        db.session.add_all([milk, bread, seasonal, bare])
        db.session.flush()

        milk_order = _order("AA-F-MILK", FAR)
        bread_order = _order("AA-F-BREAD", FAR)
        seasonal_order = _order("AA-F-SEASON", FAR)
        for quantity in (2, 4, 6):
            _item(milk_order, milk, quantity)
        for quantity in (8, 12):
            _item(bread_order, bread, quantity)
        for quantity in (5, 5):
            _item(seasonal_order, seasonal, quantity)

        milk_latest = _forecast(milk, 9.5, "ml:7", FAR)
        _forecast(milk, 1, "ml:1", OLDER)
        bread_latest = _forecast(bread, 10, "baseline", FAR)
        seasonal_latest = _forecast(seasonal, 5, "heuristic:seasonal", FAR)
        db.session.commit()

        ids = {
            "milk": milk.id,
            "bread": bread.id,
            "seasonal": seasonal.id,
            "bare": bare.id,
            "orders": [milk_order.id, bread_order.id, seasonal_order.id],
            "methods": {
                milk_latest.id: "ml:7",
                bread_latest.id: "baseline",
                seasonal_latest.id: "heuristic:seasonal",
            },
        }

    yield ids

    with app.app_context():
        _cleanup(ids["orders"], [ids["milk"], ids["bread"], ids["seasonal"], ids["bare"]])


def _assert_friendly(html: str) -> None:
    assert "ml:" not in html
    assert "heuristic:" not in html
    assert ">baseline<" not in html
    assert ">baseline " not in html
    assert "&amp;plusmn;" not in html


def test_forecast_index_lists_products_instead_of_redirecting(client, forecast_catalog):
    response = client.get(f"/v2/products/forecast?product_id={forecast_catalog['milk']}")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    _assert_friendly(html)
    assert "Demand forecast" in html
    assert "Suggested next order" not in html
    assert "AA Forecast Milk" in html
    assert "AA Forecast Bread" in html
    assert "AA Forecast Seasonal" in html
    assert "AA Forecast Bare" not in html
    assert "Model v7" in html
    assert "Rolling average" in html
    assert "Heuristic · seasonal" in html
    assert f'href="/v2/products/{forecast_catalog["milk"]}/forecast"' in html


def test_product_forecast_pages_use_distinct_chips(client, forecast_catalog):
    milk = client.get(f"/v2/products/{forecast_catalog['milk']}/forecast")
    bread = client.get(f"/v2/products/{forecast_catalog['bread']}/forecast")
    seasonal = client.get(f"/v2/desktop/forecasts/{forecast_catalog['seasonal']}")

    assert milk.status_code == 200
    assert bread.status_code == 200
    assert seasonal.status_code == 200

    milk_html = milk.get_data(as_text=True)
    bread_html = bread.get_data(as_text=True)
    seasonal_html = seasonal.get_data(as_text=True)
    _assert_friendly(milk_html)
    _assert_friendly(bread_html)
    _assert_friendly(seasonal_html)

    assert "Model v7" in milk_html
    assert "Model v1" not in milk_html
    assert "3-order avg 4.0" in milk_html
    assert "&plusmn; 2.0" in milk_html
    assert f'value="/v2/products/{forecast_catalog["bread"]}/forecast"' in milk_html

    assert "Rolling average" in bread_html
    assert ">last 2 orders<" in bread_html
    assert ">last 3 orders<" not in bread_html
    assert ">3-order avg" not in bread_html

    assert "Heuristic · seasonal" in seasonal_html
    assert "2-order avg 5.0" in seasonal_html


def test_forecast_tables_render_friendly_labels_and_autoescaped_ranges(client, forecast_catalog):
    desktop = client.get("/v2/desktop/forecasts")
    dashboard = client.get("/v2/dashboard")

    assert desktop.status_code == 200
    assert dashboard.status_code == 200
    for response in (desktop, dashboard):
        html = response.get_data(as_text=True)
        _assert_friendly(html)
        assert "Model v7" in html
        assert "Rolling average" in html
        assert "Heuristic · seasonal" in html
        assert "&plusmn; 2.0" in html
        assert "&plusmn; 2.8" in html
        assert "&plusmn; 0.0" in html


def test_stored_methods_and_v1_contract_stay_raw(client, app, forecast_catalog):
    milk = client.get(f"/products/{forecast_catalog['milk']}/forecast")
    bread = client.get(f"/products/{forecast_catalog['bread']}/forecast")
    seasonal = client.get(f"/products/{forecast_catalog['seasonal']}/forecast")
    table = client.get("/products/forecasts/table")

    assert milk.status_code == 200
    assert milk.get_json()["method"] == "ml:7"
    assert bread.get_json()["method"] == "baseline"
    assert seasonal.get_json()["method"] == "heuristic:seasonal"

    v1_html = table.get_data(as_text=True)
    assert "ml:7" in v1_html
    assert "heuristic:seasonal" in v1_html

    with app.app_context():
        for forecast_id, method in forecast_catalog["methods"].items():
            stored = db.session.get(ProductForecast, forecast_id)
            assert stored is not None
            assert stored.method == method
