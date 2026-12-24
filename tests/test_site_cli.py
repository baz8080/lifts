from __future__ import annotations

import unittest
from datetime import UTC, datetime
from unittest import mock

import statusui

from lift_site import render
from lift_site.__main__ import _parse_args, _parse_now, _report_budget

ONE_PM = datetime(2026, 12, 12, 13, 0, tzinfo=UTC)


class TestParseNow(unittest.TestCase):
    def test_a_trailing_z_is_utc_in_either_case(self):
        self.assertEqual(_parse_now("2026-12-12T13:00:00Z"), ONE_PM)
        self.assertEqual(_parse_now("2026-12-12T13:00:00z"), ONE_PM)

    def test_an_explicit_offset_is_converted_not_overwritten(self):
        self.assertEqual(_parse_now("2026-12-12T14:00:00+01:00"), ONE_PM)

    def test_a_timestamp_without_a_zone_is_taken_as_utc(self):
        self.assertEqual(_parse_now("2026-12-12T13:00:00"), ONE_PM)

    def test_surrounding_whitespace_is_ignored(self):
        self.assertEqual(_parse_now(" 2026-12-12T13:00:00Z\n"), ONE_PM)


class TestBudget(unittest.TestCase):
    def exit_code(self, initial, *argv):
        with mock.patch.object(render, "size_report", return_value=(initial, "")), mock.patch("builtins.print"):
            return _report_budget(_parse_args(argv))

    def test_only_a_pr_check_fails_over_the_budget(self):
        over = statusui.INITIAL_BUDGET + 1
        self.assertEqual(self.exit_code(over), 0)
        self.assertEqual(self.exit_code(over, "--fail-over-budget"), 1)
        self.assertEqual(self.exit_code(statusui.INITIAL_BUDGET, "--fail-over-budget"), 0)


if __name__ == "__main__":
    unittest.main()
