"""What changed between two station snapshots that the site uses.

The raw files differ every month, because irishrail.ie reorders its payload and
edits fields the site never uses. The Markdown here is the description of the
pull request that asks for a review.
"""

from __future__ import annotations

import html
from typing import NamedTuple

from . import model
from .questionnaire import quote_block

# GitHub refuses a body over 65,536 characters. The gap is for the link the workflow adds.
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
    presence: str  # 'added' | 'removed' | 'kept'
    fields: list[FieldChange]
    verdicts: list[VerdictChange]


def compare(old_facts, new_facts, notices_by_code):
    """Every station whose facts or verdicts differ, in code order.

    `notices_by_code` maps a station code to its (kind, head, text) notices.
    """
    station_changes = []
    for code in sorted(old_facts.stations.keys() | new_facts.stations.keys()):
        old_station, new_station = old_facts.station(code), new_facts.station(code)
        fields = _field_changes(old_station, new_station)
        verdicts = _verdict_changes(code, old_facts, new_facts, notices_by_code.get(code, []))
        if fields or verdicts:
            name = (new_station or old_station).name
            station_changes.append(StationChange(name, _presence(old_station, new_station), fields, verdicts))
    return station_changes


def _presence(old_station, new_station):
    if old_station is None:
        return "added"
    if new_station is None:
        return "removed"
    return "kept"


def _field_changes(old_station, new_station):
    old_fields, new_fields = _fields_the_site_uses(old_station), _fields_the_site_uses(new_station)
    labels = old_fields or new_fields  # both the same, unless a station was added or removed
    return [
        FieldChange(label, old_fields.get(label), new_fields.get(label))
        for label in labels
        if old_fields.get(label) != new_fields.get(label)
    ]


def _fields_the_site_uses(station):
    if station is None:
        return {}
    return {
        "Name": station.name,
        "Page address": station.slug,
        **model.access_legs(station),
        # The station page shows this even when no lift is out, so the verdicts would miss it.
        "Step-free way without the lift": model.step_free_note(station) or "",
    }


def _verdict_changes(code, old_facts, new_facts, station_notices):
    # The same wording always gets the same verdict, so each is compared once.
    head_by_wording = {(kind, text): head for kind, head, text in station_notices}
    verdict_changes = []
    for (kind, text), head in head_by_wording.items():
        before = old_facts.verdict(code, kind, text).detail
        after = new_facts.verdict(code, kind, text).detail
        if before != after:
            verdict_changes.append(VerdictChange(head, before, after))
    return verdict_changes


def render(station_changes):
    """The changes as Markdown, or nothing at all when there are none."""
    if not station_changes:
        return ""
    verdict_count = sum(len(change.verdicts) for change in station_changes)
    body = (
        f"Stations changed: {len(station_changes)}. Verdicts changed: {verdict_count}.\n\n"
        "A verdict is what the site says a broken lift does to step-free access.\n\n"
        "Merge this if everything below looks right. If a verdict is wrong, fix it in the lifts repo first.\n"
    )
    for position, change in enumerate(station_changes):
        section = _render_station(change)
        if len(body) + len(section) > BODY_LIMIT:
            return f"{body}\nMore stations changed but didn't fit here: {len(station_changes) - position}.\n"
        body += section
    return body


def _render_station(change):
    section = f"\n### {html.escape(change.name)}\n"
    if change.presence == "added":
        section += "\nIrish Rail has added this station.\n"
    if change.presence == "removed":
        section += "\nIrish Rail no longer lists this station.\n"
    for field in change.fields:
        section += _render_before_and_after(field.label, field.before, field.after)
    for verdict in change.verdicts:
        section += _render_before_and_after(f"Verdict: {verdict.head}", verdict.before, verdict.after)
    return section


def _render_before_and_after(title, before, after):
    section = f"\n**{html.escape(title)}**\n"
    if before is not None:
        section += f"\nBefore:\n{quote_block(html.escape(before))}"
    if after is not None:
        section += f"\nNow:\n{quote_block(html.escape(after))}"
    return section
