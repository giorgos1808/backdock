"""Every desktop page that extends base_desktop.html renders the shared
date and user chrome, not only the dashboard.

Needs Postgres (the routes query it). An empty database is enough — the
chrome does not depend on there being orders.
"""

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

FROZEN_NOW = datetime(2026, 12, 18, 11, 58, tzinfo=UTC)
EXPECTED_TODAY = FROZEN_NOW.strftime("%A %d %B %Y · %H:%M")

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


def _assert_chrome(html: str) -> None:
    assert 'class="bd-avatar" style="width: 32px; height: 32px; border-radius: 16px;">BD</div>' in html
    assert '<span style="font-size: 13px; font-weight: 500;">Backdock</span>' in html
    assert f'<span class="bd-subtle">{EXPECTED_TODAY}</span>' in html


@pytest.mark.parametrize("path", DESKTOP_PAGES)
def test_desktop_pages_render_shared_chrome(client, path):
    with patch("app.routes.v2.datetime", _FrozenDatetime):
        response = client.get(path)

    assert response.status_code == 200, response.get_data(as_text=True)
    _assert_chrome(response.get_data(as_text=True))
