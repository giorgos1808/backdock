"""``safe_return_to`` only accepts a root-relative ``/v2`` path.

The helper is pure — no request and no database — so these cases don't
need Postgres. Callers echo the result into a Back link.
"""

import pytest

from app.services.navigation import safe_return_to


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        ("/v2", "/v2"),
        ("/v2/", "/v2"),
        ("/v2/orders", "/v2/orders"),
        ("/v2/orders/", "/v2/orders"),
        ("  /v2/scans  ", "/v2/scans"),
        ("/v2/desktop/orders?filter=attention", "/v2/desktop/orders?filter=attention"),
        ("/v2/desktop/orders?filter=attention&q=acme", "/v2/desktop/orders?filter=attention&q=acme"),
        ("/v2/orders/abc?return_to=/v2/dashboard", "/v2/orders/abc?return_to=/v2/dashboard"),
        ("/v2/scan?mode=label&order_id=abc", "/v2/scan?mode=label&order_id=abc"),
        ("/v2/orders#lines", "/v2/orders#lines"),
        # ``..`` that still lands inside /v2 is returned normalized, never echoed raw.
        ("/v2/orders/../scans", "/v2/scans"),
        ("/v2/../v2/dashboard", "/v2/dashboard"),
        # ``orders/..`` cancels one segment and stays under /v2.
        ("/v2/orders%2f%2e%2e%2fgallery", "/v2/gallery"),
    ],
)
def test_allows_safe_v2_paths(candidate, expected):
    assert safe_return_to(candidate) == expected


@pytest.mark.parametrize(
    "candidate",
    [
        None,
        "",
        "   ",
        12,
        b"/v2/orders",
        "https://evil.example/v2/orders",
        "http://evil.example/v2",
        "https://evil.example",
        "//evil.example",
        "//evil.example/v2/orders",
        "///evil.example",
        "/\\evil.example",
        "\\\\evil.example",
        "/v2\\evil",
        "/gallery",
        "/orders",
        "/v1/orders",
        "/v2evil",
        "v2/orders",
        "/v2/../gallery",
        "/v2/orders/../../gallery",
        "/v2/%2e%2e/gallery",
        "/v2/%2e%2e/%2e%2e/gallery",
        "/v2/orders/%2e%2e/%2e%2e/secret",
        "/v2/%252e%252e/gallery",
        "javascript:alert(1)",
        "/v2/orders\n",
        "/v2/orders\t",
        "/v2/orders%00",
        "/V2/orders",
    ],
)
def test_rejects_external_protocol_relative_and_non_v2_paths(candidate):
    assert safe_return_to(candidate) is None
