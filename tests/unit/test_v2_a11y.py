"""Markup and token invariants for the v2 accessibility pass.

Templates are rendered through the real Jinja environment so url_for and
block inheritance match production. Nothing here touches the database.
"""

import re
from datetime import UTC, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

from flask import render_template

ROOT = Path(__file__).resolve().parents[2]
CSS_PATH = ROOT / "app" / "static" / "css" / "v2.css"
ORDER_ID = "11111111-1111-1111-1111-111111111111"

TEXT_TOKENS = ("--bd-muted", "--bd-faint", "--bd-tab-inactive")


def _css():
    return CSS_PATH.read_text(encoding="utf-8")


def _block(css, pattern):
    match = re.search(pattern, css, re.S)
    assert match, pattern
    return match.group(1)


def _token(block, name):
    match = re.search(rf"{re.escape(name)}:\s*(#[0-9a-fA-F]{{6}})", block)
    assert match, name
    return match.group(1).lower()


def _rel_luminance(hex_color):
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]

    def linear(channel):
        if channel <= 0.04045:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(channel) for channel in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(foreground, background):
    lighter = max(_rel_luminance(foreground), _rel_luminance(background))
    darker = min(_rel_luminance(foreground), _rel_luminance(background))
    return (lighter + 0.05) / (darker + 0.05)


def _theme_blocks():
    css = _css()
    light = _block(css, r":root \{([^}]*)\}")
    prefers = _block(
        css,
        r"@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-theme=\"light\"\]\) \{([^}]*)\}",
    )
    explicit = _block(css, r":root\[data-theme=\"dark\"\] \{([^}]*)\}")
    return light, prefers, explicit


def _make_dark():
    path = ROOT / "design" / "make-dark.py"
    spec = spec_from_file_location("make_dark", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _render(app, template, **context):
    # A v2 URL so the blueprint context processor injects line_unit.
    with app.test_request_context("/v2/"):
        return render_template(template, **context)


def _fab(html):
    match = re.search(r'<a class="bd-fab"[^>]*>', html)
    assert match, html
    return match.group(0)


def test_text_tokens_clear_wcag_aa_and_match_make_dark():
    light, prefers, explicit = _theme_blocks()
    paper = _token(light, "--bd-paper")
    white = _token(light, "--bd-surface")
    dark_surface = _token(explicit, "--bd-surface")
    dark_paper = _token(explicit, "--bd-paper")

    assert prefers == explicit or all(
        _token(prefers, name) == _token(explicit, name)
        for name in (*TEXT_TOKENS, "--bd-disabled", "--bd-ink", "--bd-paper")
    )

    script = _make_dark()
    for name in TEXT_TOKENS:
        light_hex = _token(light, name)
        dark_hex = _token(explicit, name)
        assert _contrast(light_hex, paper) >= 4.5
        assert _contrast(light_hex, white) >= 4.5
        assert _contrast(dark_hex, dark_surface) >= 4.5
        assert _contrast(dark_hex, dark_paper) >= 4.5
        assert script.TOKENS[light_hex] == dark_hex

    disabled_light = _token(light, "--bd-disabled")
    disabled_dark = _token(explicit, "--bd-disabled")
    assert _contrast(disabled_light, white) >= 3
    assert _contrast(disabled_light, paper) >= 3
    assert _contrast(disabled_dark, dark_surface) >= 3
    assert _contrast(disabled_dark, dark_paper) >= 3
    assert script.TOKENS[disabled_light] == disabled_dark

    # Active filter counts inherit the chip's paper-on-ink pair.
    assert ".bd-filter.is-active .bd-filter__count" in _css()
    assert _contrast(_token(light, "--bd-paper"), _token(light, "--bd-ink")) >= 4.5
    assert _contrast(_token(explicit, "--bd-paper"), _token(explicit, "--bd-ink")) >= 4.5


def test_dark_icon_buttons_keep_a_fill():
    light, prefers, explicit = _theme_blocks()
    assert "rgba(27, 29, 31, 0.06)" in light
    assert "rgba(240, 237, 231, 0.12)" in prefers
    assert "rgba(240, 237, 231, 0.12)" in explicit
    assert "background: var(--bd-icon-fill)" in _css()
    assert _make_dark().RGBA["rgba(27, 29, 31, 0.06)"] == "rgba(240, 237, 231, 0.12)"


def test_focus_visible_rings_are_not_stripped():
    css = _css()
    assert ".bd-app :focus-visible" in css
    orders = (ROOT / "app" / "templates" / "v2" / "desktop_orders.html").read_text(encoding="utf-8")
    assert "outline: none" not in orders
    assert "outline: none" not in (ROOT / "app" / "templates" / "v2" / "label_result.html").read_text(encoding="utf-8")


def test_narrow_layout_drops_the_fixed_dashboard_band():
    css = _css()
    narrow = _block(css, r"@media \(max-width: 1100px\) \{(.+)\}\s*/\* Utility \*/")
    assert ".bd-sidebar" in narrow
    assert "width: 100%" in narrow
    assert "flex-direction: column" in narrow
    dashboard = (ROOT / "app" / "templates" / "v2" / "dashboard.html").read_text(encoding="utf-8")
    assert "height: 320px" not in dashboard
    assert "bd-dash-band" in dashboard
    assert "@media (min-width: 1100px)" in css


def test_mobile_shell_landmarks_and_scan_link(app):
    html = _render(app, "v2/base_mobile.html", active_tab="orders", today="Fri")

    assert "<main" in html
    assert '<nav class="bd-tabbar" aria-label="Primary">' in html
    assert html.count('aria-current="page"') == 1
    assert 'aria-current="page"' in re.search(r'<a class="bd-tab is-active"[^>]*>', html).group(0)
    fab = _fab(html)
    assert 'aria-label="Scan"' in fab
    assert 'href="/v2/scan"' in fab
    assert "mode=label" not in fab
    assert "bd-desk-switch" not in html
    assert 'role="link"' not in html
    assert "onclick" not in html


def test_scan_link_opens_label_mode_when_an_order_is_in_context(app):
    direct = _render(
        app,
        "v2/base_mobile.html",
        active_tab="dock",
        today="Fri",
        order=SimpleNamespace(id=ORDER_ID),
    )
    fab = _fab(direct)
    assert "mode=label" in fab
    assert f"order_id={ORDER_ID}" in fab
    assert 'class="bd-desk-switch"' in direct
    assert 'href="/v2/dashboard"' in direct

    in_progress = {
        "order": SimpleNamespace(id=ORDER_ID, supplier_name="Acme", order_number="PO-1"),
        "started_at": datetime(2026, 12, 18, 9, 0, tzinfo=UTC),
        "progress": {
            "matched": 1,
            "expired": 0,
            "missing": 1,
            "unmatched": 0,
            "no_order": 0,
            "total": 2,
            "segments": [{"tone": "matched", "count": 1}, {"tone": "waiting", "count": 1}],
        },
    }
    dock = _render(
        app,
        "v2/dock.html",
        active_tab="dock",
        today="Fri",
        in_progress=in_progress,
        flagged_labels=[],
        today_date=datetime(2026, 12, 18, tzinfo=UTC).date(),
    )
    assert "mode=label" in _fab(dock)
    assert f"order_id={ORDER_ID}" in _fab(dock)


def test_flow_and_desk_shells_expose_landmarks(app):
    flow = _render(app, "v2/base_flow.html", back_url="/v2/orders")
    assert "<main" in flow
    assert '<nav aria-label="Back">' in flow
    assert 'aria-label="Back"' in flow

    desk = _render(
        app,
        "v2/base_desktop.html",
        active="orders",
        orders_count=4,
        open_exceptions_count=0,
        user_initials="BD",
        user_name="Backdock",
        today_full="Friday 18 December 2026 · 09:00",
    )
    assert "<main" in desk
    assert '<nav class="bd-sidebar__nav" aria-label="Desk">' in desk
    assert desk.count('aria-current="page"') == 1
    assert 'href="/v2/desktop/orders"' in re.search(r'<a class="bd-sidebar__link is-active"[^>]*>', desk).group(0)


def test_camera_close_icon_and_shutter_stay_usable_in_dark_mode(app):
    html = _render(
        app,
        "v2/camera.html",
        mode="image",
        order=None,
        form_action="/scans",
        file_field="image",
        accept="image/*",
        back_url="/v2",
    )

    assert 'stroke="#f4f2ee"' in html
    assert "var(--bd-paper)" not in html
    assert "color-scheme: dark" in html
    field = re.search(r'<input[^>]*id="cam-file"[^>]*>', html, re.S).group(0)
    assert 'aria-label="Take photo"' in field
    assert "bd-visually-hidden" in field
    assert "display: none" not in field
    assert "display:none" not in field
    assert ".cam-file-input" not in html


def test_controls_have_accessible_names(app):
    forecast = _render(
        app,
        "v2/forecast.html",
        active_tab="forecast",
        today="Fri",
        product=SimpleNamespace(id=ORDER_ID, canonical_name="Oil", category="Food", unit_of_measure="L"),
        products=[SimpleNamespace(id=ORDER_ID, canonical_name="Oil")],
        forecast_value=None,
        chart=None,
        recent_orders=[],
    )
    assert 'aria-label="Product"' in forecast

    item = SimpleNamespace(id=ORDER_ID, product_name="Oil")
    label = SimpleNamespace(
        id=ORDER_ID,
        order_id=ORDER_ID,
        match_status="unmatched",
        match_score=40,
        product_name="Oil",
        lot_number=None,
        expiration_date=None,
        order=SimpleNamespace(id=ORDER_ID, items=[item], order_number="PO-1"),
    )
    exception = _render(
        app,
        "v2/exception.html",
        back_url="/v2",
        label=label,
        matched_item=None,
        match_threshold=88,
        repeat_note=None,
        next_label=None,
    )
    assert 'aria-label="Reassign to line"' in exception

    scanned = SimpleNamespace(
        id=ORDER_ID,
        order_id=ORDER_ID,
        match_status="matched",
        match_score=96,
        product_name="Oil",
        lot_number="L1",
        expiration_date=None,
        received_quantity=1,
        order=SimpleNamespace(id=ORDER_ID, supplier_name="Acme"),
    )
    result = _render(
        app,
        "v2/label_result.html",
        back_url="/v2/scan",
        label=scanned,
        matched_item=SimpleNamespace(quantity=6),
        shelf_life_days=None,
    )
    assert 'aria-label="Quantity received"' in result
    assert 'aria-label="Decrease quantity"' in result
    assert 'aria-label="Increase quantity"' in result


def test_desktop_order_rows_are_links_and_the_search_is_named(app):
    order = SimpleNamespace(
        id=ORDER_ID,
        supplier_name="Acme",
        order_number="PO-1",
        created_at=datetime(2026, 12, 18, 9, 0, tzinfo=UTC),
    )
    row = {
        "order": order,
        "reconciliation": {"total_items": 2, "matched_items": 1, "problem_labels": []},
        "progress": {
            "matched": 1,
            "total": 2,
            "unmatched": 0,
            "no_order": 0,
            "segments": [{"tone": "matched", "count": 1}, {"tone": "waiting", "count": 1}],
        },
        "status": {"tone": "warning", "label": "Needs attention"},
    }
    html = _render(
        app,
        "v2/desktop_orders.html",
        active="orders",
        orders_count=1,
        open_exceptions_count=0,
        user_initials="BD",
        user_name="Backdock",
        today_full="Friday 18 December 2026 · 09:00",
        rows=[row],
        counts={"all": 1, "attention": 1, "awaiting": 0, "reconciled": 0},
        active_filter="attention",
        query="acme",
        page=2,
        total=1,
        range_start=1,
        range_end=1,
        has_prev=True,
        has_next=True,
    )

    assert "onclick" not in html
    assert f'href="/v2/desktop/orders/{ORDER_ID}"' in html
    assert 'class="bd-click-row__link"' in html
    assert 'aria-label="Search orders"' in html
    assert 'aria-label="Previous page"' in html
    assert 'aria-label="Next page"' in html
    assert "outline: none" not in html


def test_dashboard_today_is_plain_metadata(app):
    today = "Friday 18 December 2026 · 09:00"
    html = _render(
        app,
        "v2/dashboard.html",
        active="overview",
        orders_count=0,
        open_exceptions_count=0,
        user_initials="BD",
        user_name="Backdock",
        today_full=today,
        orders_today_count=0,
        orders_today_open=0,
        orders_today_reconciled=0,
        lines_ordered_today=0,
        lines_received_today=0,
        exceptions_queue=[],
        open_exceptions_total=0,
        exception_breakdown={},
        labels_today_count=0,
        median_score=None,
        busiest_hour=None,
        activity_bars=[],
        max_hourly_count=0,
        recent_activity=[],
        product_rows=[],
    )

    assert "bd-heading-with-meta" in html
    assert today in html
    assert ">Today<" not in html
    assert "bd-icon-btn--outline" not in html
    start = html.find("bd-heading-with-meta")
    heading = html[start : html.find("</div>", start)]
    assert today in heading
    assert "<button" not in heading


def test_waiting_rows_use_ink_2(app):
    order = SimpleNamespace(id=ORDER_ID, order_number="PO-1", supplier_name="Acme")
    item = SimpleNamespace(product_name="Soda", quantity=24)
    html = _render(
        app,
        "v2/receiving.html",
        back_url="/v2/orders",
        order=order,
        progress={
            "matched": 0,
            "expired": 0,
            "missing": 1,
            "unmatched": 0,
            "no_order": 0,
            "total": 1,
            "segments": [{"tone": "waiting", "count": 1}],
            "unscanned_items": [item],
        },
        matched_labels=[],
        problem_labels=[],
        handled_labels=[],
        no_order_labels=[],
        started_at=datetime(2026, 12, 18, 9, 0, tzinfo=UTC),
        today_date=datetime(2026, 12, 18, tzinfo=UTC).date(),
    )

    waiting = html[html.find("not scanned") - 80 : html.find("not scanned")]
    assert "var(--bd-ink-2)" in waiting
    assert "var(--bd-faint)" not in waiting
