"""What the monthly workflow puts in front of a reviewer, and when it stays quiet."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from lift_access import __main__ as cli
from lift_access import changes, fetch, model, snapshot
from lift_status.store import Store
from tests.helpers import QuietTestCase

FOOTBRIDGE = "<p>Level to platform 1<br>Footbridge to platform 2</p>"
LIFT = "<p>Level to platform 1<br>Lift to platform 2</p>"
NOTICE = ("lift", "Boyle - Lift out of order", "The lift on platform 2 is out of service.")


def station(platform_access=FOOTBRIDGE, **fields):
    node = {"stationCode": "BOYLE", "stationName": "Boyle", "platformAccess": {"html": platform_access}, **fields}
    return model.station_from_node(node, "boyle")


def facts(*stations):
    return snapshot.Facts({station.code: station for station in stations})


class ComparingSnapshots(unittest.TestCase):
    def test_a_field_the_site_never_reads_is_not_a_change(self):
        new = facts(station(alert="Ticket machine out of order"))
        self.assertEqual(changes.compare(facts(station()), new, {"BOYLE": [NOTICE]}), [])

    def test_a_reworded_page_shows_both_wordings_and_the_moved_verdict(self):
        (change,) = changes.compare(facts(station()), facts(station(LIFT)), {"BOYLE": [NOTICE]})
        self.assertEqual([field.label for field in change.fields], ["To the platforms"])
        self.assertIn("does not mention a lift", change.verdicts[0].before)
        self.assertIn("Platform 2 is reached by lift", change.verdicts[0].after)

    def test_one_notice_posted_twice_is_one_verdict(self):
        (change,) = changes.compare(facts(station()), facts(station(LIFT)), {"BOYLE": [NOTICE, NOTICE]})
        self.assertEqual(len(change.verdicts), 1)

    def test_a_reworded_entrance_is_a_change_with_no_verdict(self):
        new = facts(station(ticketOfficeAccess={"html": "<p>Ramp from the street</p>"}))
        (change,) = changes.compare(facts(station()), new, {})
        self.assertEqual([field.label for field in change.fields], ["Into the station"])
        self.assertEqual(change.verdicts, [])

    def test_a_station_added_or_removed_is_a_change(self):
        (added,) = changes.compare(facts(), facts(station()), {})
        (removed,) = changes.compare(facts(station()), facts(), {})
        self.assertEqual((added.presence, removed.presence), ("added", "removed"))

    def test_a_withdrawn_step_free_way_is_a_change_with_no_notice_on_record(self):
        listed, reworded = (
            facts(station(f"<p>{wording}</p>", stationCode="RAHNY"))
            for wording in (model.STEP_FREE_ALTERNATIVES["RAHNY", "1"], "Ramp or lift to platform 1")
        )
        (change,) = changes.compare(listed, reworded, {})
        self.assertIn("Step-free way without the lift", [field.label for field in change.fields])


class WritingThePullRequest(unittest.TestCase):
    def test_no_changes_is_no_text(self):
        # The workflow reads an empty file as "nothing to review".
        self.assertEqual(changes.render([]), "")

    def test_the_old_and_new_wording_are_both_there(self):
        body = changes.render(changes.compare(facts(station()), facts(station(LIFT)), {"BOYLE": [NOTICE]}))
        self.assertIn("Stations changed: 1. Verdicts changed: 1.", body)
        self.assertIn("> Footbridge to platform 2", body)
        self.assertIn("> Lift to platform 2", body)

    def test_a_new_station_shows_what_its_page_says(self):
        body = changes.render(changes.compare(facts(), facts(station(LIFT)), {}))
        self.assertIn("> Lift to platform 2", body)
        self.assertNotIn("Before:", body)

    def test_markup_from_the_page_is_escaped(self):
        body = changes.render(changes.compare(facts(), facts(station(stationName="<img>")), {}))
        self.assertIn("### &lt;img&gt;", body)

    def test_a_body_github_would_refuse_is_cut_short_and_says_so(self):
        field = changes.FieldChange("To the platforms", "old " * 5000, "new " * 5000)
        change = changes.StationChange("Boyle", "kept", [field], [])
        body = changes.render([change] * 3)
        self.assertLess(len(body), 65_536)
        self.assertIn("Stations that changed but didn't fit here: 2.", body)


class TheChangesCommand(QuietTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data_dir = Path(temporary.name)

    def _write_snapshot(self, date, platform_access):
        payload = [
            {},
            [],
            {"station-station/boyle-en-ie": 3},
            {"stationCode": 4, "stationName": 5, "platformAccess": 6},
            "BOYLE",
            "Boyle",
            {"html": 7},
            platform_access,
        ]
        record = {"slug": "boyle", "body": json.dumps(payload)}
        fetch.write_snapshot(self.data_dir / "stations" / f"irishrail-{date}.jsonl", [record])

    def _run(self):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            status = cli.main(["--data-dir", str(self.data_dir), "changes"])
        return status, printed.getvalue()

    def test_it_compares_the_two_newest_snapshots(self):
        Store(self.data_dir).conn.close()
        self._write_snapshot("20261001", FOOTBRIDGE)
        self._write_snapshot("20261101", LIFT)
        self.assertIn("> Lift to platform 2", self._run()[1])
        self._write_snapshot("20261201", LIFT)
        self.assertEqual(self._run(), (0, ""))

    def test_it_fails_rather_than_looking_quiet_with_no_database(self):
        self._write_snapshot("20261001", FOOTBRIDGE)
        self._write_snapshot("20261101", LIFT)
        self.assertEqual(self._run(), (1, ""))


class RefreshingTwiceInOneDay(QuietTestCase):
    def test_the_first_snapshot_is_never_overwritten(self):
        with (
            tempfile.TemporaryDirectory() as data_dir,
            mock.patch.object(cli, "datetime") as clock,
            mock.patch.object(fetch, "fetch_stations", side_effect=AssertionError("fetched")),
        ):
            clock.now.return_value = datetime(2026, 10, 1, tzinfo=UTC)
            first = fetch.write_snapshot(Path(data_dir) / "stations" / "irishrail-20261001.jsonl", [{"slug": "boyle"}])
            before = first.read_text()
            self.assertEqual(cli.main(["--data-dir", data_dir, "refresh"]), 1)
            self.assertEqual(first.read_text(), before)


if __name__ == "__main__":
    unittest.main()
