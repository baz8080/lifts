from __future__ import annotations

import unittest
from datetime import UTC, datetime

from lift_site.__main__ import _parse_now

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


if __name__ == "__main__":
    unittest.main()
