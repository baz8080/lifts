"""CLI entry point: python -m lift_site"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from lift_access import snapshot
from lift_status.store import DB_FILENAME, DEFAULT_DATA_DIR

from . import model, render

DEFAULT_OUT = "out/site"


def _parse_now(value):
    """An ISO timestamp from the command line, as UTC.

    Accepts the trailing `Z` the collector itself writes - `fromisoformat` only
    learned it in 3.11, and this has to run on the 3.9 floor - and converts an
    explicit offset rather than overwriting it.
    """
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="lift_site", description="Build the static Irish Rail lift-outage status site."
    )
    parser.add_argument(
        "--data-dir",
        default=DEFAULT_DATA_DIR,
        help="collector storage root (env: LIFT_STATUS_DATA_DIR)",
    )
    parser.add_argument("--out", default=DEFAULT_OUT, help=f"output directory ({DEFAULT_OUT})")
    parser.add_argument(
        "--now",
        default=None,
        help="override the build clock, as an ISO UTC timestamp (for reproducible builds)",
    )
    args = parser.parse_args(argv)
    return args


def _report_sources(args, outages, data, facts):
    print(f"built {args.out} from {len(outages)} outages across {len(data['stations'])} stations")
    if data["network"]:
        network = data["network"]
        print(
            f"  station facts: {network['stations']} stations, {network['with_lift']} with a lift"
        )
        if facts.dropped:
            print(
                f"  WARNING: {facts.dropped} record(s) in {facts.path.name} read back as no "
                "station, so they are published as unknown and are out of the denominator",
                file=sys.stderr,
            )
    else:
        print(
            "  no station snapshot; the site says nothing about what a station has", file=sys.stderr
        )


def _report_horizon(data, now, until):
    # The horizon, not the clock: everything measured stops here, and a gap
    # between the two is a collector that has stopped rather than a quiet week.
    lag = now - until
    print(f"  data covers up to {until:%Y-%m-%d %H:%M}Z ({lag.total_seconds() / 3600:.1f}h behind)")
    if data["stale"]:
        print(
            "  WARNING: the collected data is stale; days past the horizon "
            "are published as no-data",
            file=sys.stderr,
        )
    current = data["current"]
    print(
        f"  listed at the horizon: {current['lifts']} lift and "
        f"{current['escalators']} escalator notice(s) "
        f"across {current['stations']} station(s)"
    )


def _report_budget(args):
    total, report = render.size_report(args.out)
    print(report)
    if total > render.BUDGET_BYTES:
        print(
            f"  WARNING: initial load is over the {render.BUDGET_BYTES // 1024} KB budget",
            file=sys.stderr,
        )


def _warn_silently_wrong(db_path, until):
    # Neither stops the build: the page is still right about what it shows.
    # Both name something it is silently wrong about, which is worse.
    missed = model.unclassified_mentions(db_path)
    if missed:
        print(
            f"  WARNING: {len(missed)} notice(s) mention a lift or escalator and are not on "
            "the site. Read them; widen model.KIND_PATTERNS if they belong:",
            file=sys.stderr,
        )
        for head, text in missed[:10]:
            print(f"    {head!r}: {(text or '')[:100]!r}", file=sys.stderr)
    thin = model.thin_days(db_path, until)
    if thin:
        print(
            f"  WARNING: {len(thin)} day(s) with under {model.FULL_DAY_RUNS} successful polls, "
            "painted like full days: " + ", ".join(f"{day} ({runs})" for day, runs in thin),
            file=sys.stderr,
        )


def main(argv=None) -> int:
    args = _parse_args(argv)

    db_path = Path(args.data_dir) / DB_FILENAME
    if not db_path.exists():
        print(
            f"no database at {db_path}\n"
            f"run: python -m lift_status --data-dir {args.data_dir} rebuild",
            file=sys.stderr,
        )
        return 1

    now = _parse_now(args.now) if args.now else datetime.now(UTC)

    outages, until = model.load_outages(db_path, now)
    if not outages:
        print("no lift or escalator notices in the database", file=sys.stderr)
        return 1

    # Optional: the site built without station facts for months and still
    # does, it just cannot say what a station has.
    facts = snapshot.load(args.data_dir)
    data = render.write(args.out, outages, now, until, facts)

    _report_sources(args, outages, data, facts)
    _report_horizon(data, now, until)
    _report_budget(args)
    _warn_silently_wrong(db_path, until)
    return 0


if __name__ == "__main__":
    sys.exit(main())
