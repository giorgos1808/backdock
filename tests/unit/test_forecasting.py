from collections import namedtuple

import pytest

from app.services.forecasting import baseline_from_history, range_from_history

Row = namedtuple("Row", "order_date quantity supplier_name")


def history(*quantities):
    return [Row(None, quantity, "Supplier") for quantity in quantities]


class TestBaselineFromHistory:
    def test_no_history_is_none(self):
        assert baseline_from_history([]) is None

    def test_single_point_is_that_point(self):
        assert baseline_from_history(history(7)) == 7

    def test_averages_only_the_last_window(self):
        assert baseline_from_history(history(100, 2, 4, 6), window=3) == 4


class TestRangeFromHistory:
    def test_fewer_than_two_points_is_none(self):
        assert range_from_history(history(5)) is None

    def test_sample_stdev_of_the_last_window(self):
        # last 3 = 2, 4, 6 -> mean 4, sample variance (4 + 0 + 4) / 2 = 4
        assert range_from_history(history(100, 2, 4, 6), window=3) == pytest.approx(2.0)
