"""Desktop pages share one chrome (date, user) via `_desktop_context`.

The routes query Postgres, which unit tests must not need, so the queries
are stubbed. `tests/integration/test_v2_desktop_pages.py` hits the same
paths against a real database.
"""

from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from app.routes.v2 import _desktop_context
from tests.conftest import TEST_API_KEY

FROZEN_NOW = datetime(2026, 12, 18, 11, 58, tzinfo=UTC)
EXPECTED_TODAY = FROZEN_NOW.strftime("%A %d %B %Y · %H:%M")

# Every page that extends base_desktop.html and renders with no existing row.
DESKTOP_PAGES = [
    "/v2/dashboard",
    "/v2/desktop/orders",
    "/v2/desktop/orders/scan",
    "/v2/desktop/exceptions",
    "/v2/desktop/products",
    "/v2/desktop/forecasts",
    "/v2/desktop/scans",
]


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return FROZEN_NOW.replace(tzinfo=None)
        return FROZEN_NOW.astimezone(tz)


def _empty_query():
    query = MagicMock(name="empty-query")
    for method in (
        "filter",
        "filter_by",
        "order_by",
        "limit",
        "offset",
        "join",
        "outerjoin",
        "distinct",
        "group_by",
    ):
        getattr(query, method).return_value = query
    query.all.return_value = []
    query.count.return_value = 0
    query.first.return_value = None
    query.__iter__.side_effect = lambda: iter(())
    return query


@contextmanager
def _quiet_desktop_queries():
    with (
        patch("app.routes.v2.SupplierOrder.query", new=_empty_query()),
        patch("app.routes.v2.ProductLabel.query", new=_empty_query()),
        patch("app.routes.v2.Product.query", new=_empty_query()),
        patch("app.routes.v2.Scan.query", new=_empty_query()),
        patch("app.routes.v2.OrderItem.query", new=_empty_query()),
        patch("app.routes.v2.db.session.query", return_value=_empty_query()),
    ):
        yield


def _assert_chrome(html: str) -> None:
    assert 'class="bd-avatar" style="width: 32px; height: 32px; border-radius: 16px;">BD</div>' in html
    assert '<span style="font-size: 13px; font-weight: 500;">Backdock</span>' in html
    assert f'<span class="bd-subtle">{EXPECTED_TODAY}</span>' in html


def test_desktop_context_always_includes_chrome(app):
    with app.app_context(), patch("app.routes.v2.datetime", _FrozenDatetime), _quiet_desktop_queries():
        for active in ("overview", "orders", "exceptions", "products", "forecasts", "scans"):
            context = _desktop_context(active)

            assert context["active"] == active
            assert context["today_full"] == EXPECTED_TODAY
            assert context["user_initials"] == "BD"
            assert context["user_name"] == "Backdock"
            assert context["orders_count"] == 0
            assert context["open_exceptions_count"] == 0


@pytest.mark.parametrize("path", DESKTOP_PAGES)
def test_desktop_pages_render_shared_chrome(app, path):
    with app.app_context(), patch("app.routes.v2.datetime", _FrozenDatetime), _quiet_desktop_queries():
        response = app.test_client().get(path, headers={"X-API-Key": TEST_API_KEY})

    assert response.status_code == 200
    _assert_chrome(response.get_data(as_text=True))
