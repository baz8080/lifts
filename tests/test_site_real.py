"""The whole pipeline against the real corpus.

Skipped unless LIFT_STATUS_DATA_DIR points at a data directory holding a
rebuilt `lift_status.db` (normally a checkout of `lifts-data` after
`python -m lift_status --data-dir <it> rebuild`). CI sets it, so a change that
quietly drops notices on the floor or files them under the wrong month is
caught against data that has every wrinkle the synthetic tests do not.
"""

from __future__ import annotations

import calendar
import csv
import io
import json
import os
import re
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from lift_access import fetch, golden, graph, snapshot, survey
from lift_access import model as access_model
from lift_site import model, render
from lift_status.store import DB_FILENAME

DATA_DIR = os.environ.get("LIFT_STATUS_DATA_DIR")
DB_PATH = Path(DATA_DIR) / DB_FILENAME if DATA_DIR else None

# The station snapshot lives in the same data repository but lands separately,
# and the site is built to work without it. So these skip the way the rest of
# this file skips, rather than failing a checkout that has not got it yet.
SNAPSHOT_PATH = (
    fetch.latest_snapshot(Path(DATA_DIR) / snapshot.SNAPSHOT_DIR, snapshot.STATIONS_PREFIX)
    if DATA_DIR
    else None
)


@unittest.skipUnless(DB_PATH and DB_PATH.exists(), "LIFT_STATUS_DATA_DIR with a rebuilt database")
class TestRealCorpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.now = datetime.now(UTC)
        cls.outages, cls.until = model.load_outages(DB_PATH, cls.now)
        cls.conn = sqlite3.connect(str(DB_PATH))
        cls.conn.row_factory = sqlite3.Row
        cls._tmp = tempfile.TemporaryDirectory()
        cls.site = Path(cls._tmp.name)
        cls.facts = snapshot.load(DATA_DIR)
        cls.data = render.write(cls.site, cls.outages, cls.now, cls.until, cls.facts)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls._tmp.cleanup()

    def test_the_horizon_is_the_last_run_that_reached_the_feed(self):
        row = self.conn.execute(
            "SELECT MAX(started_at_utc) AS t FROM runs WHERE outcome = 'ok'"
        ).fetchone()
        self.assertEqual(self.until, model.parse_utc(row["t"]))
        self.assertLessEqual(model.COLLECTION_START, self.until)

    def test_every_listing_span_is_on_the_site_exactly_once(self):
        # Spans, not notices: a notice that came back must reach the site as
        # two outages, or the gap is republished as listed time.
        rows = self.conn.execute(
            """SELECT l.id AS id, m.head AS head
               FROM listings l JOIN messages m ON m.id = l.message_id"""
        ).fetchall()
        wanted = {r["id"] for r in rows if model.classify(r["head"])}
        # Merged reissues carry the id of their first span; the rest of the
        # chain is inside `updates`. Count the ids the outages account for.
        seen = []
        for o in self.outages:
            seen.append(o.id)
        self.assertEqual(len(seen), len(set(seen)))
        # Every outage on the site came from a notice that is a lift/escalator.
        self.assertTrue(set(seen) <= wanted)
        # And every such span is either an outage or folded into one.
        folded = sum(len(o.updates) for o in self.outages)
        self.assertEqual(len(seen) + folded, len(wanted))

    def test_the_shards_add_up_to_the_headline(self):
        for ym in self.data["months"]:
            n = self.data["national"][ym]
            listed = set()
            for code in self.data["stations"]:
                text = (self.site / "h" / f"{code}.js").read_text(encoding="utf-8")
                shard = json.loads(text.split("= ", 1)[1].rstrip(";\n"))
                for k in shard.get(ym, []):
                    listed.add(k[0])
            self.assertEqual(len(listed), n[1], ym)

    def test_the_station_list_and_the_stats_agree(self):
        for code, per_month in self.data["stats"].items():
            self.assertIn(code, self.data["stations"])
            for ym, m in per_month.items():
                year, month = int(ym[:4]), int(ym[5:7])
                self.assertEqual(len(m[0]), calendar.monthrange(year, month)[1])
                self.assertGreater(m[1] + m[2], 0)

    def test_the_first_day_of_collection_is_no_data_before_it_and_data_after(self):
        cells = self.data["blank"]["2026-08"]
        self.assertEqual(cells[:7], "8888888")
        self.assertIn(cells[7], "0")

    def test_initial_load_is_inside_the_budget(self):
        total, _ = render.size_report(self.site)
        self.assertLess(total, render.BUDGET_BYTES)

    def test_no_notice_about_a_lift_or_escalator_is_missed_by_the_classifier(self):
        # A reworded head would drop its notices from the site with nothing
        # failing. A hit here is a notice to read, not a test to loosen: either
        # widen model.KIND_PATTERNS or add the head to the ignore list below.
        ignored = set()
        missed = [
            (head, text)
            for head, text in model.unclassified_mentions(DB_PATH)
            if head not in ignored
        ]
        self.assertEqual(missed, [])

    def test_the_feeds_and_the_csv_carry_what_the_site_carries(self):
        ns = {"a": "http://www.w3.org/2005/Atom"}
        national = ET.parse(self.site / "feed.xml").getroot().findall("a:entry", ns)
        self.assertEqual(len(national), min(len(self.outages), render.FEED_ENTRIES))
        per_station = 0
        for code in self.data["stations"]:
            feed = ET.parse(self.site / "s" / f"{self.data['slugs'][code]}.xml").getroot()
            per_station += len(feed.findall("a:entry", ns))
        self.assertEqual(per_station, len(self.outages))
        text = (self.site / "outages.csv").read_text(encoding="utf-8")
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(len(rows), len(self.outages))
        self.assertEqual(
            sum(1 for r in rows if r["ongoing"] == "1"), sum(o.ongoing for o in self.outages)
        )


@unittest.skipUnless(DB_PATH and DB_PATH.exists() and SNAPSHOT_PATH, "a station snapshot")
class TestAccessVerdictsOnTheRealCorpus(unittest.TestCase):
    """Every verdict the site would publish today, checked against the snapshot.

    The rule this guards is one-directional: the site may understate access as
    often as it likes, and may say it cannot tell, but it may never tell a
    reader another step-free way exists unless Irish Rail's own prose says so at
    that platform. See notes/station-access.md.
    """

    @classmethod
    def setUpClass(cls):
        cls.now = datetime.now(UTC)
        cls.outages, cls.until = model.load_outages(DB_PATH, cls.now)
        cls.facts = snapshot.load(DATA_DIR)

    def test_the_snapshot_covers_the_network(self):
        # Every station on the railway, not the handful with a notice this month.
        self.assertGreater(len(self.facts.stations), 100)

    def test_every_notice_gets_a_verdict(self):
        states = {"lost", "alternative", "escalator", "unknown"}
        for o in self.outages:
            result = self.facts.verdict(o.code, o.kind, o.text)
            self.assertIn(result.state, states, o.head)

    def test_no_outage_claims_an_alternative_without_a_reviewed_entry(self):
        for o in self.outages:
            result = self.facts.verdict(o.code, o.kind, o.text)
            if result.state != "alternative":
                continue
            for platform in result.platforms:
                self.assertIn(
                    (o.code, platform),
                    access_model.STEP_FREE_ALTERNATIVES,
                    f"{o.code} platform {platform} claimed an alternative that nobody reviewed",
                )

    def test_every_reviewed_alternative_still_matches_the_live_page(self):
        # The entries quote sentences off station pages that are refetched every
        # month precisely because Irish Rail rewords them. This is the check that
        # notices; the model withdraws the claim on its own, but silently.
        for (code, platform), quoted in access_model.STEP_FREE_ALTERNATIVES.items():
            station = self.facts.station(code)
            if station is None:
                continue
            prose = " ".join((station.platform_access or "").split())
            self.assertIn(
                quoted,
                prose,
                f"{code} platform {platform}: the reviewed sentence is gone from the page. "
                "Read it again and update or drop the entry.",
            )

    def test_an_escalator_never_removes_step_free_access(self):
        for o in self.outages:
            if o.kind != "escalator":
                continue
            self.assertEqual(self.facts.verdict(o.code, o.kind, o.text).state, "escalator")

    def test_an_escalator_notice_only_lands_where_the_page_claims_a_lift(self):
        # An escalator that is the only powered way up is the one escalator
        # outage that should knock the grade, and no station has been of that
        # shape. notes/site.md § The grade is lift availability. A station
        # missing from the snapshot is "unknown", not "no", and is the previous
        # test's failure rather than this one's.
        for o in self.outages:
            if o.kind != "escalator":
                continue
            self.assertNotEqual(
                self.facts.has_lift(o.code),
                "no",
                f"{o.station} ({o.code}) has an escalator notice and a page that claims no "
                "lift: the only-powered-way-up case. Build the rule in "
                "lift_site.model.station_month rather than loosening this test.",
            )

    def test_every_station_with_a_lift_notice_is_in_the_snapshot(self):
        # locationCodes and irishrail.ie's stationCode are the same code space.
        # If that ever stops being true this is where it shows up.
        missing = sorted({o.code for o in self.outages} - set(self.facts.stations))
        self.assertEqual(missing, [], "notice codes with no station in the snapshot")

    def test_the_kept_platform_note_never_overclaims(self):
        # Issue #31's weaker claim, held to the same one-directional rule: the
        # sentence is on the live page, and neither the notice nor the page puts
        # the platform behind a lift.
        for o in self.outages:
            station = self.facts.station(o.code)
            result = self.facts.verdict(o.code, o.kind, o.text)
            if "kept step-free access" not in result.detail:
                continue
            self.assertEqual(result.state, "lost", o.head)
            self.assertNotIn(access_model.ALL_PLATFORMS, station.lift_platforms, o.head)
            for platform, sentence in access_model.step_free_platforms(station):
                if f'"{sentence}"' not in result.detail:
                    continue
                self.assertIn(sentence, station.platform_access, o.head)
                self.assertNotIn(platform, result.platforms, o.head)
                self.assertNotIn(platform, station.lift_platforms, o.head)
                self.assertNotIn(platform, access_model.affected_platforms(o.text), o.head)

    def test_only_a_lost_verdict_says_a_platform_kept_access(self):
        for o in self.outages:
            result = self.facts.verdict(o.code, o.kind, o.text)
            if result.state != "lost":
                self.assertNotIn("kept step-free access", result.detail, o.head)

    def test_every_escalator_verdict_names_who_lost_a_way_up(self):
        # Issue #33: the deduction alone read as nothing happened.
        for o in self.outages:
            if o.kind == "escalator":
                detail = self.facts.verdict(o.code, o.kind, o.text).detail
                self.assertIn("did lose a way up", detail, o.head)
                self.assertIn("Irish Rail's page", detail, o.head)

    def test_every_quoted_sentence_is_on_the_live_page(self):
        # Both legs now: the #31 check above reads only platformAccess.
        for o in self.outages:
            station = self.facts.station(o.code)
            detail = self.facts.verdict(o.code, o.kind, o.text).detail
            prose = " ".join(f"{station.platform_access} {station.ticket_office_access}".split())
            for quote in re.findall(r'"([^"]+)"', detail):
                self.assertIn(" ".join(quote.split()), prose, o.head)

    def test_an_entrance_lift_is_lost_only_where_the_page_puts_a_lift_there(self):
        for o in self.outages:
            result = self.facts.verdict(o.code, o.kind, o.text)
            if o.kind == "lift" and result.leg == access_model.ENTRANCE_LEG:
                station = self.facts.station(o.code)
                if result.state == "lost":
                    self.assertTrue(access_model.entrance_lift(station), o.head)
                else:
                    self.assertEqual(result.state, "unknown", o.head)

    def test_no_verdict_says_a_lift_remained(self):
        for o in self.outages:
            detail = self.facts.verdict(o.code, o.kind, o.text).detail.lower()
            for phrase in ("still had", "remains", "was working", "available", "unaffected"):
                self.assertNotIn(phrase, detail, o.head)

    def test_the_overlap_flag_is_set_from_the_stations_own_rows(self):
        # Asserted against what the station's own rows say, not against today's
        # count (zero: Pearse's lift came down at the poll its escalator went
        # up), so the first real overlap turns the sentence and not this test.
        months = model.month_list(model.COLLECTION_START, max(self.now, self.until))
        by_code = {}
        for o in self.outages:
            by_code.setdefault(o.code, []).append(o)
        for code, outages in by_code.items():
            if not any(o.kind == "escalator" for o in outages):
                continue
            # Its own interval arithmetic, not render's, so a wrong _overlaps
            # shows up here: listed at the same instant, or both still up.
            expected = {
                o.id: o.kind == "escalator"
                and any(
                    x.kind == "lift"
                    and (
                        max(x.first_seen, o.first_seen) < min(x.end, o.end)
                        or (x.ongoing and o.ongoing)
                    )
                    for x in outages
                )
                for o in outages
            }
            by_month = render.shard(outages, months, self.until, self.facts)
            for rows in by_month.values():
                for record in rows:
                    if record[1] != "escalator":
                        continue
                    detail = record[13][1]
                    if expected[record[0]]:
                        self.assertNotIn(' as well: "', detail, code)
                    else:
                        self.assertNotIn("overlapped this one", detail, code)

    def test_the_verdict_reaches_the_shard(self):
        months = model.month_list(model.COLLECTION_START, max(self.now, self.until))
        for o in self.outages[:5]:
            by_month = render.shard([o], months, self.until, self.facts)
            records = [r for rows in by_month.values() for r in rows]
            self.assertTrue(records, o.head)
            self.assertIsNotNone(records[0][13], o.head)


SURVEY_PATH = Path(DATA_DIR) / survey.SURVEY_DIR if DATA_DIR else None
PILOT = ("HZLCH", "PERSE", "CNLLY", "ATHY", "CNOCK")


@unittest.skipUnless(
    DB_PATH and DB_PATH.exists() and SNAPSHOT_PATH and SURVEY_PATH and SURVEY_PATH.is_dir(),
    "a station snapshot and a survey directory",
)
class TestTheSurveyOnTheRealCorpus(unittest.TestCase):
    """The observation log in lifts-data, replayed, against the snapshot and the notices.

    Same one-directional rule as the class above, from the other side: the
    graph may say "lost" where the prose says "alternative", and "unknown"
    anywhere, but it may say "another step-free way" only where the prose
    already does or a person has confirmed the route. See
    notes/step-free-graph.md.
    """

    @classmethod
    def setUpClass(cls):
        cls.facts = snapshot.load(DATA_DIR)
        cls.survey = survey.load(DATA_DIR)
        cls.notices = golden.notices(DB_PATH)
        cls.graphs = {
            code: graph.replay(observations, cls.facts.station(code))
            for code, observations in cls.survey.observations.items()
        }

    def test_every_file_validates_and_replays(self):
        self.assertEqual(self.survey.problems, [])
        for code, (_, problems) in self.graphs.items():
            self.assertEqual(problems, [], code)

    def test_every_surveyed_station_is_in_the_snapshot(self):
        for code in self.survey.observations:
            self.assertIn(code, self.facts.stations)

    def test_the_pilot_stations_are_surveyed(self):
        for code in PILOT:
            self.assertIn(code, self.survey.observations)

    def test_every_page_quote_is_still_on_the_page(self):
        # The `test_every_reviewed_alternative_still_matches_the_live_page` rule,
        # for every seeded line: a reworded page turns this red until somebody
        # reads the diff, which is what a page-sourced fact is for.
        for code, observations in self.survey.observations.items():
            station = self.facts.station(code)
            for o in observations:
                if o.source.get("kind") != "irishrail-page":
                    continue
                field = o.source["field"]
                prose = (
                    station.platform_access
                    if field == "platformAccess"
                    else station.ticket_office_access
                )
                quote = " ".join(o.source["quote"].split())
                if quote:
                    self.assertIn(quote, " ".join(prose.split()), f"{code} line {o.line}")
                else:
                    self.assertEqual(access_model._sentences(prose), [], f"{code} line {o.line}")

    def test_a_seeded_station_reads_the_page_the_way_the_prose_does(self):
        for code, (g, _) in self.graphs.items():
            station = self.facts.station(code)
            self.assertEqual(
                set(graph.lift_platforms(g)),
                set(station.lift_platforms) - {access_model.ALL_PLATFORMS},
                code,
            )
            if g.complete:
                page = {label for label, _ in access_model.step_free_platforms(station)}
                self.assertTrue(page <= set(graph.step_free_platforms(g)), code)

    def test_the_graph_never_says_more_than_the_prose_unless_a_person_did(self):
        human = {"survey", "irishrail-support", "foi", "photo"}
        for code, kind, _, text in self.notices:
            if code not in self.graphs:
                continue
            g, _ = self.graphs[code]
            ours = graph.verdict(g, kind, text)
            theirs = self.facts.verdict(code, kind, text)
            if ours.state == "alternative":
                confirmed = any(
                    e.source.get("kind") in human
                    for e in g.edges.values()
                    if e.confidence in graph.CONFIRMED
                )
                self.assertTrue(theirs.state == "alternative" or confirmed, (code, ours.detail))
            if ours.state == "lost" and theirs.state == "lost":
                self.assertTrue(
                    set(theirs.platforms) <= set(ours.platforms)
                    or set(ours.platforms) <= set(theirs.platforms),
                    (code, ours.detail),
                )

    def test_no_graph_verdict_says_a_lift_remained(self):
        for code, kind, _, text in self.notices:
            if code not in self.graphs:
                continue
            detail = graph.verdict(self.graphs[code][0], kind, text).detail.lower()
            for phrase in ("still had", "remains", "was working", "available", "unaffected"):
                self.assertNotIn(phrase, detail, code)

    def test_every_quote_in_a_graph_verdict_is_an_observation_quote(self):
        for code, kind, _, text in self.notices:
            if code not in self.graphs:
                continue
            quotes = {
                " ".join(str(o.source.get("quote", "")).split())
                for o in self.survey.observations[code]
            }
            detail = graph.verdict(self.graphs[code][0], kind, text).detail
            for quote in re.findall(r'"([^"]+)"', detail):
                self.assertIn(" ".join(quote.split()), quotes, code)

    def _graph_document(self):
        return golden.build_graph(self.facts, self.survey, self.notices, survey.digest(DATA_DIR))

    def _logged_codes(self):
        # Off the directory rather than `survey.load`, which is what these two
        # are checking: comparing a build against the loader that fed it would
        # hold however badly the loader broke.
        return {path.stem for path in SURVEY_PATH.glob("*.jsonl")}

    def test_every_station_with_a_log_reaches_the_graph_file(self):
        # `differences` compares what both documents describe, so a station the
        # build drops is not a difference there. The pilot test catches it only
        # while the surveyed set is the pilot set, which ends at the sixth.
        self.assertEqual(set(self._graph_document()["stations"]), self._logged_codes())

    def test_every_notice_at_a_logged_station_reaches_the_graph_file(self):
        keys = {(v["code"], v["kind"], v["text"]) for v in self._graph_document()["verdicts"]}
        logged = self._logged_codes()
        self.assertEqual(
            keys, {(code, kind, text) for code, kind, _, text in self.notices if code in logged}
        )

    def test_the_graph_golden_file_is_what_the_survey_says_today(self):
        stored = json.loads(golden.GRAPH_PATH.read_text(encoding="utf-8"))
        current = golden.build_graph(self.facts, self.survey, self.notices, survey.digest(DATA_DIR))
        changes = golden.differences(stored, current)
        self.assertEqual(
            changes,
            [],
            "the survey no longer matches tests/fixtures/graph-golden.json. If the change is "
            "intended (a code change, or a line appended to the log), regenerate with "
            "`python -m lift_access --data-dir <data-dir> golden`, read the diff, and commit "
            "it with the change:\n  " + "\n  ".join(changes),
        )


if __name__ == "__main__":
    unittest.main()
