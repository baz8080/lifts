"""What the monthly workflow puts in front of a reviewer, and when it stays quiet."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from lift_access import __main__ as cli
from lift_access import changes, fetch, model, snapshot
from lift_status.store import Store
from tests.helpers import QuietTestCase

FOOTBRIDGE = "<p>Level to platform 1<br>Footbridge to platform 2</p>"
LIFT = "<p>Level to platform 1<br>Lift to platform 2</p>"
NOTICE = ("BOYLE", "lift", "Boyle - Lift out of order", "The lift on platform 2 is out of service.")


def station(platform_access=FOOTBRIDGE, **fields):
    node = {"stationCode": "BOYLE", "stationName": "Boyle", "platformAccess": {"html": platform_access}, **fields}
    return model.station_from_node(node, "boyle")


def facts(*stations):
    return snapshot.Facts({station.code: station for station in stations})


class ComparingSnapshots(unittest.TestCase):
    def test_a_field_the_site_never_reads_is_not_a_change(self):
        new = facts(station(alert="Ticket machine out of order"))
        self.assertEqual(changes.compare(facts(station()), new, [NOTICE]), [])

    def test_a_reworded_page_shows_both_wordings_and_the_moved_verdict(self):
        (change,) = changes.compare(facts(station()), facts(station(LIFT)), [NOTICE])
        self.assertEqual([field.label for field in change.fields], ["To the platforms"])
        self.assertIn("does not mention a lift", change.verdicts[0].before)
        self.assertIn("Platform 2 is reached by lift", change.verdicts[0].after)

    def test_one_notice_posted_twice_is_one_verdict(self):
        (change,) = changes.compare(facts(station()), facts(station(LIFT)), [NOTICE, NOTICE])
        self.assertEqual(len(change.verdicts), 1)

    def test_a_reworded_entrance_is_a_change_with_no_verdict(self):
        new = facts(station(ticketOfficeAccess={"html": "<p>Ramp from the street</p>"}))
        (change,) = changes.compare(facts(station()), new, [])
        self.assertEqual([field.label for field in change.fields], ["Into the station"])
        self.assertEqual(change.verdicts, [])

    def test_a_station_added_or_removed_is_a_change(self):
        (added,) = changes.compare(facts(), facts(station()), [])
        (removed,) = changes.compare(facts(station()), facts(), [])
        self.assertEqual((added.listing, removed.listing), ("added", "removed"))


class WritingThePullRequest(unittest.TestCase):
    def test_no_changes_is_no_text(self):
        # The workflow reads an empty file as "nothing to review".
        self.assertEqual(changes.render([]), "")

    def test_the_old_and_new_wording_are_both_there(self):
        body = changes.render(changes.compare(facts(station()), facts(station(LIFT)), [NOTICE]))
        self.assertIn("Stations changed: 1. Verdicts changed: 1.", body)
        self.assertIn("> Footbridge to platform 2", body)
        self.assertIn("> Lift to platform 2", body)

    def test_markup_from_the_page_is_escaped(self):
        body = changes.render(changes.compare(facts(), facts(station(stationName="<img>")), []))
        self.assertIn("### &lt;img&gt;", body)

    def test_a_body_github_would_refuse_is_cut_short_and_says_so(self):
        field = changes.FieldChange("To the platforms", "old " * 5000, "new " * 5000)
        change = changes.StationChange("Boyle", "kept", [field], [])
        body = changes.render([change] * 3)
        self.assertLess(len(body), 65_536)
        self.assertIn("Stations left out because this got too long: 2.", body)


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

    def test_it_fails_rather_than_looking_quiet_when_it_cannot_compare(self):
        self._write_snapshot("20261001", FOOTBRIDGE)
        self._write_snapshot("20261101", LIFT)
        self.assertEqual(self._run(), (1, ""))


if __name__ == "__main__":
    unittest.main()
