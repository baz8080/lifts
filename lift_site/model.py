"""Turning the message database into per-station, per-month statistics.

The feed is a list of every service-message banner Irish Rail currently shows,
of which a handful are "<Station> - Lift out of order". This module picks those
out (and the escalator ones), files them under the station they name, and works
out for every day of every month whether a notice was listed.

That is the whole measurement. The feed carries no magnitude - a notice is
either listed or it is not - so a day cell says only that, and the grade counts
those days: the share of the days watched on which no lift notice was listed.
The words the site uses are "listed" and "no longer listed", never "fixed": a
notice vanishing means Irish Rail took it down, which is usually but not
provably the same thing.

Every interval measured here is the one the notice was *listed* for. The start
date Irish Rail writes on a notice is shown but never measured: it routinely
predates the listing by months, over days the feed was watched and the notice
was not there. See notes/site.md for the numbers behind that.
"""

from __future__ import annotations

import calendar
import json
import re
import sqlite3
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple

from lift_status.parse import DUBLIN

# The first poll landed at 2026-08-08T21:30:55Z. The feed only ever shows the
# notices currently up, so nothing before this instant exists anywhere and days
# before it are rendered as "no data", never as "in service".
COLLECTION_START = datetime(2026, 8, 8, 21, 30, 55, tzinfo=UTC)

# What a step-free-access notice looks like in `head`, as observed live:
# "Rush and Lusk - Lift out of order", "Skerries - Lifts out of order",
# "Thurles - Lift out of service", "Connolly - Escalator out of order".
# Everything else in the feed - delays, cancellations, "Station currently
# closed" - is not this site's subject and is ignored.
KIND_PATTERNS = (
    ("lift", re.compile(r"\blifts?\b.*\bout of (order|service)\b", re.IGNORECASE)),
    ("escalator", re.compile(r"\bescalators?\b.*\bout of (order|service)\b", re.IGNORECASE)),
)

# "temporarily unavailable due to planned works" versus "currently out of
# service" - the one distinction the notice text draws that a reader cares
# about. "planned maintenance" and "engineering works" are the same claim in
# different words - the delays site's cause reader groups all three as
# planned, and the corpus carries all three (issue #53).
PLANNED_MARKERS = ("planned works", "planned maintenance", "engineering works")

# Day-cell codes. One character per day of the month, packed into a string.
# A bar carries one kind - a station gets a lift bar and, in a month it had an
# escalator notice, an escalator bar - so the code says what was listed and the
# bar it sits in says which kind. There is no escalator code any more.
DAY_CLEAR = 0  # nothing listed at this station
DAY_OUT = 1  # a notice that is not planned works
DAY_PLANNED = 5  # planned works still inside their grace
DAY_PLANNED_LONG = 6  # planned works that outran the grace, and so count
DAY_NO_DATA = 8  # outside the window the collector actually covered
DAY_FUTURE = 9

# When two notices cover one day the cell shows the worst of them: a fault
# outranks works that overran, which outrank works still inside their grace.
DAY_SEVERITY = {DAY_PLANNED: 1, DAY_PLANNED_LONG: 2, DAY_OUT: 3}

# Which kinds were listed at the horizon, as a bitmask in one stats field: the
# overview row and the station header say "Lift out" from it, and a bool there
# could only have said that something was.
NOW_KIND = {"lift": 1, "escalator": 2}

# What a notice about this site's subject looks like anywhere in a message,
# head or text. Broader than KIND_PATTERNS on purpose: this one finds the
# notices the classifier would miss if Irish Rail reworded a head, and it has
# to be wider than the thing it is checking.
MENTION = re.compile(r"\b(lifts?|elevators?|escalators?)\b", re.IGNORECASE)

# A day was polled every 30 minutes, so a full day is 48 successful runs. Below
# this the day's cells were built from a fraction of it and nothing on the page
# says so; the build does.
FULL_DAY_RUNS = 40

# How long a planned-works notice may stand before its days count against
# availability. A week is a plausible maintenance window; the notices that sit
# for months are unavailability with a label on it, and Irish Rail's own end
# dates are placeholders, so the listing is the only measure of the works.
# Past it the days count in full and change colour: one blue bar for works that
# both do and do not count said opposite things in the same shade.
PLANNED_GRACE = timedelta(days=7)

# The scale is this site's own. There is no Irish or EU target to grade
# against: the PRM TSI (Regulation (EU) 1300/2014) sets lift and escalator
# design rules and a duty on the station manager to hold a written access
# policy, not a number, and Irish Rail's charter promises only "every effort".
# So the bands are calibrated in days a reader can count: over a 31-day month,
# B is one day listed, C two or three, D up to a week, E up to half the month.
GRADE_BANDS = ((100, "A"), (95, "B"), (90, "C"), (75, "D"), (50, "E"), (0, "F"))

# Notices are re-issued when Irish Rail edits the wording or corrects a start
# time; the collector sees that as the old notice closing and a new one opening
# in the same poll (the README's "identity drift"). Those are one outage to a
# reader. A notice that reappears a poll or more later is a separate row: the
# gap is real information, since it is exactly what the site is measuring.
# `merge_edits` folds only the same-poll case; the gap it must not fold
# arrives already split, one outage per `listings` span.


def parse_utc(value):
    if not value:
        return None
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _local(instant):
    """An instant as Dublin wall-clock, which is the clock the site files by."""
    return instant.astimezone(DUBLIN)


def _month_start(instant):
    """The Dublin midnight that begins `dt`'s month."""
    return _local(instant).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_bounds(year_month):
    year, month = int(year_month[:4]), int(year_month[5:7])
    lo = datetime(year, month, 1, tzinfo=DUBLIN)
    hi = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=DUBLIN)
    return lo, hi


def month_list(start, end):
    # From the month `start` falls in, by Dublin months. The time of day is
    # dropped deliberately: keeping COLLECTION_START's 21:30 would hide a month
    # from every build that ran earlier in the day than that on the 1st.
    # The month collection began in is always one of them, even for a build
    # clock earlier than the first poll: every caller indexes this list, and no
    # months at all is not a shorter answer, it is an IndexError.
    months, cur = [], _month_start(start)
    while cur <= end or not months:
        months.append(f"{cur.year:04d}-{cur.month:02d}")
        cur = _month_start(cur + timedelta(days=32))
    return months


def classify(head):
    """'lift', 'escalator', or None for a notice that is neither."""
    if not head:
        return None
    for kind, pattern in KIND_PATTERNS:
        if pattern.search(head):
            return kind
    return None


def is_planned(text):
    if not text:
        return False
    lowered = text.lower()
    return any(marker in lowered for marker in PLANNED_MARKERS)


def station_of(row):
    """(code, display name) for a message row.

    Every lift/escalator notice observed so far names exactly one location
    code, and its `eventStops[0].sStop` carries the full station name ("Dublin
    Connolly" where the head says just "Connolly"). The code is the identity;
    the name is for display, and the head's prefix is the fallback when a
    notice arrives without stops.
    """
    codes = json.loads(row["location_codes"]) if row["location_codes"] else []
    code = codes[0] if codes else "?"
    name = None
    if row["event_stops"]:
        try:
            stops = json.loads(row["event_stops"])
        except (TypeError, ValueError):
            stops = None
        if isinstance(stops, list) and stops and isinstance(stops[0], dict):
            candidate = stops[0].get("sStop")
            if isinstance(candidate, str) and candidate.strip():
                name = candidate.strip()
    if not name:
        head = row["head"] or ""
        name = head.split(" - ", 1)[0].strip() or code
    return code, name


class Outage(NamedTuple):
    """One notice's life on the feed.

    Two clocks, and the site is careful which it uses. `first_seen` to `end` is
    the interval the notice was *listed*, as observed - that is what the day
    bars, the month filing and the durations measure. `start` is the date Irish
    Rail wrote on the notice, which routinely predates the listing by months
    (Ballybrophy: "since 5 May", listed 13-14 August); it is shown on the
    outage as Irish Rail's claim and measured nowhere, because the feed was
    watched on the days between and the notice was not there.
    """

    id: int  # the listings span it was built from; the first one, once merged
    message_id: int  # the notice the span belongs to; spans of one notice share it
    code: str
    station: str
    kind: str  # 'lift' | 'escalator'
    planned: bool
    start: datetime  # Irish Rail's reported start; may predate collection
    first_seen: datetime  # the poll this site first saw the notice at
    end: datetime  # first poll it was absent from, or the horizon if still up
    ongoing: bool
    listed_end: datetime | None  # Irish Rail's `end`, shown but not trusted
    head: str
    text: str | None
    updates: tuple  # ((when, head, text), ...) for notices folded in by merge_edits
    # ((first_seen, end, planned), ...), one per notice folded in. A merged
    # outage takes its wording and works flag from the newest notice, but a day
    # is coloured by what was listed *that* day - so a planned-works notice
    # replaced by a fault does not repaint the planned days red.
    segments: tuple = ()
    # The notice's planned time over all its stretches. A gap splits what is
    # measured; it must not refresh what the grace excuses.
    planned_total: timedelta = timedelta()


def observed_until(conn):
    """The last instant the collector is known to have read the feed.

    Taken from runs that reached the API and parsed it, not from the notices:
    a poll that listed no lift outages still observed that none were listed.
    Deliberately not `now` - the build clock keeps moving whether or not the
    Raspberry Pi is still polling, and a site that treats "no data" as "in
    service" publishes a clean bill of health for days nobody watched.

    Nothing falls back to the notices: a message row is only ever written
    between `begin_run_success` (which stamps outcome='ok') and `finalize_run`,
    in one transaction, so a message can never outlive the ok run that saw it.
    """
    row = conn.execute("SELECT MAX(started_at_utc) AS t FROM runs WHERE outcome = 'ok'").fetchone()
    return parse_utc(row["t"])


def _outage_from_row(row, until):
    """One listing span as an outage.

    A row is a span joined to its notice, not the notice: one that came back
    after a gap has a row per stretch, and each is its own outage.
    """
    kind = classify(row["head"])
    if kind is None:
        return None
    code, station = station_of(row)
    first_seen = parse_utc(row["opened_at_utc"])
    # An unparseable start falls back to when the notice was first listed.
    start = parse_utc(row["start_utc"]) or first_seen
    ongoing = row["closed_at_utc"] is None
    end = until if ongoing else parse_utc(row["closed_at_utc"])
    if end is None:
        # A closed span always has closed_at_utc; guard anyway rather than
        # publish an outage with no end.
        end = parse_utc(row["last_seen_at_utc"])
    planned = is_planned(row["text_raw"])
    return Outage(
        id=row["id"],
        message_id=row["message_id"],
        code=code,
        station=station,
        kind=kind,
        planned=planned,
        start=start,
        first_seen=first_seen,
        end=end,
        ongoing=ongoing,
        listed_end=parse_utc(row["end_utc"]),
        head=row["head"],
        text=row["text_raw"],
        updates=(),
        segments=((first_seen, end, planned),),
        planned_total=(end - first_seen) if planned else timedelta(),
    )


def merge_edits(outages):
    """Fold a notice that replaced another in the same poll into one outage.

    Same station, same kind, and the newer notice first seen at the very poll
    the older one went missing - the collector's `closed_at_utc` is that poll's
    timestamp, so equality is exact rather than a tolerance. Two notices open at
    the same station at once (one per lift) are left as two rows: the older is
    still listed when the newer appears, so the equality never holds.

    The merged outage is listed from the first notice's appearance to the last
    one's removal, keeps the earliest reported start, takes its wording,
    kind-of-works and listed end from the newest notice, and records each
    replacement as an update for the timeline.
    """
    by_station = defaultdict(list)
    for outage in outages:
        by_station[(outage.code, outage.kind)].append(outage)

    merged = []
    for group in by_station.values():
        group.sort(key=lambda outage: (outage.first_seen, outage.id))
        # Every chain stays open for a successor, not just the most recent one:
        # a second notice still listed at the station (one lift per notice)
        # sorts between a closed notice and its replacement, and comparing only
        # against the last chain would leave that replacement unmerged.
        chains = []
        for outage in group:
            for chain in chains:
                prev = chain[-1]
                if not prev.ongoing and outage.first_seen == prev.end:
                    chain.append(outage)
                    break
            else:
                chains.append([outage])
        merged.extend(_fold(chain) for chain in chains)
    merged.sort(key=lambda outage: (outage.first_seen, outage.id), reverse=True)
    return merged


def _fold(chain):
    if len(chain) == 1:
        return chain[0]
    first, last = chain[0], chain[-1]
    return first._replace(
        station=last.station,
        start=min(outage.start for outage in chain),
        end=last.end,
        ongoing=last.ongoing,
        planned=last.planned,
        listed_end=last.listed_end,
        head=last.head,
        text=last.text,
        updates=tuple((outage.first_seen, outage.head, outage.text) for outage in chain[1:]),
        segments=tuple(seg for outage in chain for seg in outage.segments),
        # By notice, not by span: `load_outages` already pooled each notice's
        # spans, and a chain can hold two of them (A reissued as B, then back
        # to A) which would count A's total twice.
        planned_total=sum(
            {outage.message_id: outage.planned_total for outage in chain}.values(), timedelta()
        ),
    )


def load_outages(db_path, now):
    """Every stretch a lift/escalator notice was listed, newest first, and the horizon.

    One outage per `listings` span, so a notice that came back is two outages
    with the gap intact.

    `now` is only used when the run log is empty and there is nothing else to
    end the window at; everything measured stops at the horizon.
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        until = observed_until(conn) or now
        rows = conn.execute(
            """SELECT l.id AS id, l.message_id AS message_id,
                      l.opened_at_utc, l.last_seen_at_utc, l.closed_at_utc,
                      m.head, m.text_raw, m.start_utc, m.end_utc,
                      m.location_codes, m.event_stops
               FROM listings l JOIN messages m ON m.id = l.message_id
               ORDER BY l.opened_at_utc, l.id"""
        ).fetchall()
    finally:
        conn.close()
    outages = [
        outage for outage in (_outage_from_row(r, until) for r in rows) if outage is not None
    ]
    # The grace belongs to the notice, not to the stretch, so pool before
    # the spans go their separate ways.
    pooled = defaultdict(timedelta)
    for outage in outages:
        pooled[outage.message_id] += outage.planned_total
    outages = [outage._replace(planned_total=pooled[outage.message_id]) for outage in outages]
    return merge_edits(outages), until


def station_index(outages):
    """{code: name}, name taken from the newest notice, ordered by name."""
    names = {}
    for outage in sorted(outages, key=lambda outage: outage.first_seen):
        names[outage.code] = outage.station
    return dict(sorted(names.items(), key=lambda item: (item[1], item[0])))


def partial_days(until):
    """The days at either end of collection that were watched for only part of.

    Their cells are built from less time than the days beside them, so a lift
    that failed late on the last day reads as a quiet day. The colour still says
    what was seen; these dates let the page say the day was short.
    """
    days = {_local(COLLECTION_START).date(), _local(until - timedelta(microseconds=1)).date()}
    return sorted(day_of_month.isoformat() for day_of_month in days)


def observed_window(year_month, until):
    """The part of month `ym` this site actually watched."""
    lo, hi = month_bounds(year_month)
    return max(lo, COLLECTION_START), min(hi, until)


def listed_in(outage, lo, hi):
    """Was the notice listed at any point in [lo, hi)?

    Half-open, like every window here, with one exception: a notice first seen
    at the very last poll is listed for zero minutes - `first_seen`, `end` and
    the horizon coincide - and a half-open test would drop it from the month
    it plainly belongs to. It counts in the horizon's month, and nowhere else.
    """
    if outage.end <= lo:
        return False
    if outage.first_seen < hi:
        return True
    return outage.ongoing and outage.first_seen == outage.end == hi


def _span_days(start, end, lo, hi, ongoing):
    """The Dublin dates covered by [start, end) inside [lo, hi).

    Dublin, not UTC: the outage's own text is rendered in Dublin wall-clock
    (see render._short), so bucketing by UTC date would colour 31 August for a
    notice whose summary says it was first listed at 00:15 on 1 September.
    """
    cur, stop = max(start, lo), min(end, hi)
    if ongoing and cur == stop:
        # Seen at the last poll and never before: on the feed at the horizon,
        # for no measurable time. That is still a listing on that day.
        yield _local(cur).date()
        return
    while cur < stop:
        yield _local(cur).date()
        cur = (_local(cur) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def day_marks(outage, lo, hi):
    """(date, planned, counts) per day the notice was listed inside [lo, hi).

    `counts` is False only for planned works that ran inside `PLANNED_GRACE`
    in total - every planned stretch of the notice added up, because works
    reissued every few days, or dropped from the feed for an afternoon, are
    still works that ran for a month. Only the planned stretches:
    a fault that replaces the works and runs for a fortnight is the fault's
    fault, and must not retract the grace the works had earned. It is a
    property of the notice rather than of the month, too, so a fortnight of
    works spanning a month end counts in both halves.
    """
    last = len(outage.segments) - 1
    for i, (seg_start, seg_end, seg_planned) in enumerate(outage.segments):
        counts = not seg_planned or outage.planned_total > PLANNED_GRACE
        for day in _span_days(seg_start, seg_end, lo, hi, outage.ongoing and i == last):
            yield day, seg_planned, counts


def availability(observed, against):
    """Days available as a whole percent, or None for a month nobody watched.

    Floored, not rounded, so 100% cannot round up from a day that counted. It
    does not mean nothing was listed: works inside their grace are on the bar
    and off the total, which is why the legend says "100% available" rather
    than "no days listed".
    """
    if not observed:
        return None
    return (observed - against) * 100 // observed


def grade(avail):
    """The band an availability falls in, or None when there is nothing to grade."""
    if avail is None:
        return None
    return next(letter for floor, letter in GRADE_BANDS if avail >= floor)


def _cells(marks, month_lo, now, until):
    """One kind's day bar for the month, and which of its days were watched."""
    cells, observed = [], set()
    for day_of_month in range(1, calendar.monthrange(month_lo.year, month_lo.month)[1] + 1):
        day = date(month_lo.year, month_lo.month, day_of_month)
        day_lo = datetime(day.year, day.month, day.day, tzinfo=DUBLIN)
        if day_lo >= now:
            cells.append(DAY_FUTURE)
        elif day_lo + timedelta(days=1) <= COLLECTION_START or day_lo >= until:
            # Either side of the collected window is "no data": a day the
            # collector never reached is not a day the lift worked.
            cells.append(DAY_NO_DATA)
        else:
            cells.append(marks.get(day, DAY_CLEAR))
            observed.add(day)
    return "".join(str(c) for c in cells), observed


def station_month(outages, year_month, now, until):
    """Statistics for one station in one month.

    `outages` is the station's full list; the selection happens here so the
    arithmetic and the filter live in one place. `now` decides only what is
    still in the future; everything measured ends at `until`.

    The grade is the lift bar's alone. An escalator notice paints its own bar
    and counts nothing, because an escalator was never a step-free route.
    """
    lo, hi = observed_window(year_month, until)
    month_lo = month_bounds(year_month)[0]

    faults = planned = lifts = escalators = listed_now = 0
    ongoing = False
    marks = {"lift": {}, "escalator": {}}
    against = set()  # lift days that count against availability

    for outage in outages:
        if not listed_in(outage, lo, hi):
            continue
        if outage.planned:
            planned += 1
        else:
            faults += 1
        if outage.kind == "lift":
            lifts += 1
        else:
            escalators += 1
        # Only meaningful for the month the horizon falls in, which is the
        # only month an open notice can overlap the end of.
        if outage.ongoing and outage.end == hi:
            ongoing = True
            listed_now |= NOW_KIND[outage.kind]

        kind_marks = marks[outage.kind]
        for day, day_planned, counts in day_marks(outage, lo, hi):
            code = DAY_OUT
            if day_planned:
                code = DAY_PLANNED_LONG if counts else DAY_PLANNED
            if DAY_SEVERITY[code] > DAY_SEVERITY.get(kind_marks.get(day), 0):
                kind_marks[day] = code
            if counts and outage.kind == "lift":
                against.add(day)

    cells, observed = _cells(marks["lift"], month_lo, now, until)
    # A day listed but not watched is not a day off the total: the window ends
    # at the horizon, and the bar ends at `now`, which can be the earlier of the
    # two when the collector's clock is ahead of the builder's. Counting those
    # days against a total that excludes them takes availability below zero.
    against &= observed
    # No escalator notice, no escalator bar: an empty second strip on every
    # station would say "no escalator here", which the feed never says.
    esc_cells = _cells(marks["escalator"], month_lo, now, until)[0] if marks["escalator"] else None
    avail = availability(len(observed), len(against))

    return {
        "cells": cells,
        "esc_cells": esc_cells,
        "faults": faults,
        "planned": planned,
        "lifts": lifts,
        "escalators": escalators,
        "observed": len(observed),
        "against": len(against),
        "avail": avail,
        "grade": grade(avail),
        "ongoing": ongoing,
        "now": listed_now,
    }


def national_month(outages, year_month, now, until):
    """The overview's headline for one month, across every station.

    The availability is aggregated over the stations listed that month, and
    only those: the feed names a station when something is wrong with it, so
    the site has no roll of the stations that have a lift at all, and a
    denominator of "every station" would be invented.
    """
    lo, hi = observed_window(year_month, until)
    live = [outage for outage in outages if listed_in(outage, lo, hi)]
    by_code = defaultdict(list)
    for outage in live:
        by_code[outage.code].append(outage)
    # Through station_month, so the headline cannot disagree with the rows.
    per_station = [station_month(rows, year_month, now, until) for rows in by_code.values()]
    return {
        "stations": len(by_code),
        "outages": len(live),
        "faults": sum(1 for outage in live if not outage.planned),
        "planned": sum(1 for outage in live if outage.planned),
        "avail": availability(
            sum(s["observed"] for s in per_station), sum(s["against"] for s in per_station)
        ),
        # Still listed when the window closed: the listing outran `hi`, or is
        # open at the horizon (where its `end` sits exactly on `hi`). A closed
        # notice with `end == hi` came down at the poll on the boundary, so it
        # does not count - listings are half-open like every window here.
        # Requiring `o.ongoing and o.end == hi` alone measured "open at the
        # horizon, in the horizon's month": 0 for every fully past month.
        "ongoing": len(
            {
                outage.code
                for outage in live
                if outage.end > hi or (outage.ongoing and outage.end == hi)
            }
        ),
    }


def unclassified_mentions(db_path):
    """Notices that talk about a lift or escalator and that `classify` rejects.

    The classifier reads the head, and the head is Irish Rail's wording. A
    reworded head ("Lift unavailable") would drop every such notice from the
    site with nothing failing, and the cells it should have coloured would read
    as nothing listed. This is the check for that, over the whole corpus, and a
    real-corpus test asserts it comes back empty. A hit is not necessarily a
    bug: read the notice, then either widen KIND_PATTERNS or leave it out.
    """
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute("SELECT head, text_raw FROM messages ORDER BY id").fetchall()
    finally:
        conn.close()
    return [
        (head, text)
        for head, text in rows
        if classify(head) is None and (MENTION.search(head or "") or MENTION.search(text or ""))
    ]


def thin_days(db_path, until, minimum=FULL_DAY_RUNS):
    """Dublin dates the collector reached the feed fewer than `minimum` times.

    A day with two successful polls and a day with forty-eight paint the same
    cells, and so does a day with none: `_cells` paints every day between the
    start and the horizon, so the walk is over the calendar and not over the
    runs, or the worst gap of all is the one never named. The days at either
    end of collection are short by nature and are left out. Returns
    [(date, runs)], oldest first.
    """
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT started_at_utc FROM runs WHERE outcome = 'ok' ORDER BY started_at_utc"
        ).fetchall()
    finally:
        conn.close()
    per_day = defaultdict(int)
    for (started,) in rows:
        per_day[_local(parse_utc(started)).date()] += 1
    first, last = _local(COLLECTION_START).date(), _local(until).date()
    out, day = [], first + timedelta(days=1)
    while day < last:
        if per_day.get(day, 0) < minimum:
            out.append((day, per_day.get(day, 0)))
        day += timedelta(days=1)
    return out
