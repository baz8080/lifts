"""What changed between two station snapshots, as far as the site can tell.

The raw files differ every month, because irishrail.ie reorders its payload and
edits fields the site never reads. This compares what the site does read, and
writes it up as the description of the pull request that asks for a review.
"""

from __future__ import annotations

import html
from typing import NamedTuple

from . import model

# GitHub refuses a pull request body over 65,536 characters.
BODY_LIMIT = 60_000


class FieldChange(NamedTuple):
    label: str
    before: str | None  # None when the station was not listed then
    after: str | None


class VerdictChange(NamedTuple):
    head: str
    before: str
    after: str


class StationChange(NamedTuple):
    name: str
    listing: str  # 'added' | 'removed' | 'kept'
    fields: list[FieldChange]
    verdicts: list[VerdictChange]


def compare(old_facts, new_facts, notices):
    """Every station whose facts or verdicts differ, in code order.

    `notices` are the tuples `golden.notices` returns.
    """
    notices_by_code = {}
    for code, kind, head, text in notices:
        notices_by_code.setdefault(code, {})[kind, text] = head
    station_changes = []
    for code in sorted(old_facts.stations.keys() | new_facts.stations.keys()):
        old_station, new_station = old_facts.station(code), new_facts.station(code)
        fields = _field_changes(old_station, new_station)
        verdicts = _verdict_changes(code, old_facts, new_facts, notices_by_code.get(code, {}))
        listing = _listing(old_station, new_station)
        if fields or verdicts or listing != "kept":
            name = (new_station or old_station).name
            station_changes.append(StationChange(name, listing, fields, verdicts))
    return station_changes


def _listing(old_station, new_station):
    if old_station is None:
        return "added"
    return "removed" if new_station is None else "kept"


def _field_changes(old_station, new_station):
    old_fields, new_fields = _fields_the_site_reads(old_station), _fields_the_site_reads(new_station)
    return [
        FieldChange(label, old_fields.get(label), new_fields.get(label))
        for label in old_fields or new_fields
        if old_fields.get(label) != new_fields.get(label)
    ]


def _fields_the_site_reads(station):
    """What the site takes from a station, under the headings its page uses."""
    if station is None:
        return {}
    return {
        "Name": station.name,
        "Page address": station.slug,
        "Into the station": station.ticket_office_access,
        "To the platforms": station.platform_access,
        # A reworded page can withdraw this without moving any verdict.
        "Step-free way that avoids the lift": model.step_free_note(station) or "",
    }


def _verdict_changes(code, old_facts, new_facts, station_notices):
    verdict_changes = []
    for (kind, text), head in station_notices.items():
        before = old_facts.verdict(code, kind, text)
        after = new_facts.verdict(code, kind, text)
        if before != after:
            verdict_changes.append(VerdictChange(head, before.detail, after.detail))
    return verdict_changes


def render(station_changes):
    """The changes as Markdown, or nothing at all when there are none."""
    if not station_changes:
        return ""
    verdict_count = sum(len(change.verdicts) for change in station_changes)
    body = (
        f"Stations changed: {len(station_changes)}. Verdicts changed: {verdict_count}.\n\n"
        "Merge this if everything below looks right. If a verdict is wrong, fix it in the lifts repo first.\n"
    )
    for position, change in enumerate(station_changes):
        section = _render_station(change)
        if len(body) + len(section) > BODY_LIMIT:
            return f"{body}\nStations left out because this got too long: {len(station_changes) - position}.\n"
        body += section
    return body


def _render_station(change):
    section = f"\n### {html.escape(change.name)}\n"
    if change.listing == "added":
        section += "\nIrish Rail has added this station.\n"
    if change.listing == "removed":
        section += "\nIrish Rail no longer lists this station.\n"
    for field in change.fields:
        section += _render_before_and_after(field.label, field.before, field.after)
    for verdict in change.verdicts:
        section += _render_before_and_after(f"Verdict: {verdict.head}", verdict.before, verdict.after)
    return section


def _render_before_and_after(title, before, after):
    section = f"\n**{html.escape(title)}**\n"
    if before is not None:
        section += f"\nBefore:\n{_quote(before)}\n"
    if after is not None:
        section += f"\nNow:\n{_quote(after)}\n"
    return section


def _quote(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(f"> {html.escape(line)}" for line in lines or ["(blank)"])
