"""v2 line progress is pure and does not change the v1 summary contract."""

from datetime import date, timedelta
from types import SimpleNamespace

from app.services.reconciliation import reconciliation_summary
from app.services.v2_display import document_title, line_progress, line_unit, restored_match_status


def _item(item_id, name="Item"):
    return SimpleNamespace(id=item_id, product_name=name, product=None, to_dict=lambda: {"product_name": name})


def _label(status, item_id=None, name=None, expiration_date=None, order=None):
    return SimpleNamespace(
        match_status=status,
        matched_order_item_id=item_id,
        product_name=name,
        expiration_date=expiration_date,
        order=order,
        to_dict=lambda: {"match_status": status, "product_name": name},
    )


def _order(*item_ids, labels=()):
    return SimpleNamespace(items=[_item(item_id) for item_id in item_ids], labels=list(labels))


class TestLineProgress:
    def test_expired_line_is_not_counted_inside_matched(self):
        order = _order(
            1,
            2,
            3,
            labels=[
                _label("matched", 1),
                _label("expired", 2),
                _label("unmatched"),
                _label("no_order"),
            ],
        )

        progress = line_progress(order)

        assert progress["matched"] == 1
        assert progress["expired"] == 1
        assert progress["missing"] == 1
        assert progress["unmatched"] == 1
        assert progress["no_order"] == 1
        assert progress["total"] == 3
        assert progress["matched"] + progress["expired"] + progress["missing"] == progress["total"]
        assert progress["segments"] == [
            {"tone": "matched", "count": 1},
            {"tone": "expired", "count": 1},
            {"tone": "waiting", "count": 1},
        ]
        assert [item.id for item in progress["unscanned_items"]] == [3]

    def test_a_line_with_both_a_matched_and_an_expired_label_counts_once_as_expired(self):
        order = _order(1, labels=[_label("matched", 1), _label("expired", 1)])

        progress = line_progress(order)

        assert progress["matched"] == 0
        assert progress["expired"] == 1
        assert progress["missing"] == 0
        assert progress["segments"] == [{"tone": "expired", "count": 1}]

    def test_two_expired_labels_on_one_line_count_as_one_line(self):
        order = _order(1, labels=[_label("expired", 1), _label("expired", 1)])

        progress = line_progress(order)

        assert progress["expired"] == 1
        assert progress["matched"] == 0

    def test_rejected_and_accepted_expired_do_not_count_as_matched(self):
        order = _order(
            1,
            2,
            3,
            labels=[
                _label("matched", 1),
                _label("accepted_expired", 2),
                _label("rejected", 3),
            ],
        )

        progress = line_progress(order)

        assert progress["matched"] == 1
        assert progress["expired"] == 0
        assert progress["missing"] == 2
        assert progress["segments"] == [
            {"tone": "matched", "count": 1},
            {"tone": "waiting", "count": 2},
        ]
        # The handled lines have their own chips, so they are not "not scanned".
        assert progress["unscanned_items"] == []

    def test_zero_buckets_are_omitted_from_segments(self):
        order = _order(1, labels=[_label("matched", 1)])

        progress = line_progress(order)

        assert progress["segments"] == [{"tone": "matched", "count": 1}]
        assert all(segment["count"] > 0 for segment in progress["segments"])

    def test_empty_order_has_no_segments(self):
        progress = line_progress(_order())

        assert progress["total"] == 0
        assert progress["segments"] == []
        assert progress["unmatched"] == 0
        assert progress["no_order"] == 0

    def test_unmatched_and_no_order_stay_out_of_the_bar(self):
        order = _order(1, labels=[_label("unmatched"), _label("no_order"), _label("matched", 1)])

        progress = line_progress(order)

        assert {segment["tone"] for segment in progress["segments"]} == {"matched"}
        assert progress["unmatched"] == 1
        assert progress["no_order"] == 1


class TestV1SummaryUntouched:
    def test_reconciliation_summary_still_counts_expired_lines_as_matched(self):
        """v1 JSON keeps the historical summary. Expired lines stay inside matched_items."""
        order = _order(1, 2, labels=[_label("expired", 1, name="Tomato Sauce"), _label("unmatched", name="Other")])

        summary = reconciliation_summary(order)

        assert set(summary) == {"total_items", "matched_items", "missing_items", "problem_labels"}
        assert summary["total_items"] == 2
        assert summary["matched_items"] == 1
        assert [item["product_name"] for item in summary["missing_items"]] == ["Item"]
        assert [label["product_name"] for label in summary["problem_labels"]] == ["Tomato Sauce", "Other"]

        progress = line_progress(order)
        assert progress["matched"] == 0
        assert progress["expired"] == 1


class TestDocumentTitle:
    def test_supplier_and_number(self):
        order = SimpleNamespace(supplier_name="Acme Foods", order_number="1234")

        assert document_title(order) == "Acme Foods · #1234"

    def test_number_without_supplier(self):
        order = SimpleNamespace(supplier_name="  ", order_number="1234")

        assert document_title(order) == "Order #1234"

    def test_supplier_without_number(self):
        order = SimpleNamespace(supplier_name="Acme Foods", order_number=None)

        assert document_title(order) == "Acme Foods"

    def test_neither_is_order(self):
        order = SimpleNamespace(supplier_name=None, order_number=None)

        assert document_title(order) == "Order"


class TestLineUnit:
    def test_uses_the_product_unit(self):
        item = SimpleNamespace(product=SimpleNamespace(unit_of_measure="kg"))

        assert line_unit(item) == "kg"

    def test_falls_back_when_the_product_has_no_unit(self):
        assert line_unit(SimpleNamespace(product=None)) == "τεμ"
        assert line_unit(SimpleNamespace(product=SimpleNamespace(unit_of_measure="  "))) == "τεμ"
        assert line_unit(None) == "τεμ"


class TestRestoredMatchStatus:
    def test_marked_down_returns_to_expired(self):
        order = _order(1)
        label = _label("accepted_expired", 1, expiration_date=date.today(), order=order)

        assert restored_match_status(label) == "expired"

    def test_rejected_unmatched_returns_to_unmatched(self):
        order = _order(1)
        label = _label("rejected", order=order)

        assert restored_match_status(label) == "unmatched"

    def test_rejected_with_no_lines_returns_to_no_order(self):
        label = _label("rejected", order=_order())

        assert restored_match_status(label) == "no_order"

    def test_rejected_past_dated_match_returns_to_expired(self):
        order = _order(1)
        label = _label("rejected", 1, expiration_date=date.today() - timedelta(days=2), order=order)

        assert restored_match_status(label) == "expired"
