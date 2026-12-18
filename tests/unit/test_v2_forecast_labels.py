"""Friendly forecast method labels, and a forecast tab that lists products.

The label helpers are pure. The landing-page cases stub the queries so they
don't need Postgres; ``tests/integration/test_v2_forecast_labels.py`` hits
the same route against a real database.
"""

import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.v2_display import forecast_comparison_label, forecast_method_display
from tests.conftest import TEST_API_KEY

TEMPLATES = Path(__file__).resolve().parents[2] / "app" / "templates" / "v2"
FORECAST_TEMPLATES = (
    "forecast.html",
    "desktop_forecasts.html",
    "desktop_forecast_detail.html",
    "dashboard.html",
)


def _products_query(products):
    query = MagicMock(name="products")
    query.order_by.return_value = query
    query.limit.return_value = query
    query.all.return_value = products
    return query


class TestForecastMethodDisplay:
    def test_ml_version_becomes_a_model_label(self):
        assert forecast_method_display("ml:7") == {"label": "Model v7", "kind": "model"}
        assert forecast_method_display("ML:12") == {"label": "Model v12", "kind": "model"}
        assert forecast_method_display("ml:") == {"label": "Model", "kind": "model"}

    def test_local_model_is_not_presented_as_a_registered_version(self):
        assert forecast_method_display("ml:local") == {"label": "Local model", "kind": "model"}
        assert forecast_method_display("ml:Local") == {"label": "Local model", "kind": "model"}

    def test_baseline_and_missing_methods_are_the_rolling_average(self):
        expected = {"label": "Rolling average", "kind": "baseline"}
        assert forecast_method_display("baseline") == expected
        assert forecast_method_display(" Baseline ") == expected
        assert forecast_method_display(None) == expected
        assert forecast_method_display("") == expected

    def test_heuristic_methods_keep_their_detail(self):
        assert forecast_method_display("heuristic") == {"label": "Heuristic", "kind": "heuristic"}
        assert forecast_method_display("heuristic:") == {"label": "Heuristic", "kind": "heuristic"}
        assert forecast_method_display("heuristic:seasonal_peak") == {
            "label": "Heuristic · seasonal peak",
            "kind": "heuristic",
        }

    def test_unknown_methods_stay_readable_without_rewriting_the_stored_value(self):
        stored = "custom_rule"
        assert forecast_method_display(stored) == {"label": "Custom rule", "kind": "other"}
        assert stored == "custom_rule"

    def test_labels_do_not_repeat_the_raw_method_or_each_other(self):
        cases = (
            ("baseline", 7),
            ("ml:3", 4),
            ("ml:local", 1.5),
            ("heuristic:seasonal", 5),
        )
        for method, baseline in cases:
            label = forecast_method_display(method)["label"]
            comparison = forecast_comparison_label(method, baseline, count=3)
            assert label != comparison
            assert "baseline" not in label.lower()
            assert "baseline" not in comparison.lower()
            assert not label.lower().startswith("ml:")
            assert "ml:" not in comparison

    def test_comparison_chip_names_the_orders_actually_averaged(self):
        assert forecast_comparison_label("baseline", 7, count=3) == "last 3 orders"
        assert forecast_comparison_label("baseline", 10, count=2) == "last 2 orders"
        assert forecast_comparison_label(None, 7, count=1) == "last 1 order"

    def test_comparison_chip_is_the_average_a_model_is_compared_with(self):
        assert forecast_comparison_label("ml:7", 4, count=3) == "3-order avg 4.0"
        assert forecast_comparison_label("heuristic", 4.25, count=3) == "3-order avg 4.2"
        assert forecast_comparison_label("heuristic", 5, count=2) == "2-order avg 5.0"

    def test_no_comparison_chip_without_a_baseline_value(self):
        assert forecast_comparison_label("ml:7", None, count=3) is None
        assert forecast_comparison_label("baseline", None) is None


class TestForecastTemplates:
    def test_forecast_templates_do_not_mark_ranges_safe(self):
        for name in FORECAST_TEMPLATES:
            text = (TEMPLATES / name).read_text()
            assert "|safe" not in text, name


class TestForecastIndex:
    def test_empty_catalogue_renders_an_empty_state(self, app):
        with app.app_context(), patch("app.routes.v2.Product.query", _products_query([])):
            response = app.test_client().get("/v2/products/forecast", headers={"X-API-Key": TEST_API_KEY})

        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "No products yet" in html
        assert "Demand forecast" in html

    def test_products_with_nothing_to_forecast_render_an_empty_state(self, app):
        product = SimpleNamespace(id=uuid.uuid4(), canonical_name="Bare Tin", category=None, unit_of_measure=None)
        with (
            app.app_context(),
            patch("app.routes.v2.Product.query", _products_query([product])),
            patch("app.routes.v2.product_histories", return_value={}),
            patch("app.routes.v2._latest_forecasts", return_value={}),
        ):
            response = app.test_client().get("/v2/products/forecast", headers={"X-API-Key": TEST_API_KEY})

        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "No forecasts yet" in html
        assert "Bare Tin" not in html

    def test_lists_products_instead_of_redirecting_to_the_newest_forecast(self, app):
        product_id = uuid.uuid4()
        product = SimpleNamespace(
            id=product_id, canonical_name="Listed Milk", category="Dairy", unit_of_measure="kg"
        )
        latest = SimpleNamespace(method="ml:4", predicted_quantity=8)
        with (
            app.app_context(),
            patch("app.routes.v2.Product.query", _products_query([product])),
            patch("app.routes.v2.product_histories", return_value={product_id: [SimpleNamespace(quantity=8)]}),
            patch("app.routes.v2._latest_forecasts", return_value={product_id: latest}),
        ):
            response = app.test_client().get(
                f"/v2/products/forecast?product_id={product_id}", headers={"X-API-Key": TEST_API_KEY}
            )

        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "Listed Milk" in html
        assert "Model v4" in html
        assert "ml:" not in html
        assert f'href="/v2/products/{product_id}/forecast"' in html
        assert "Suggested next order" not in html
