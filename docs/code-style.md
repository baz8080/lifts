# Code style

Adds to `.house/style/`. Everything there applies.

## Shared helpers

Before writing one of these again, use the one that exists:

- `lift_status.parse.DUBLIN`: the Europe/Dublin zone;
- `lift_status.store.utc_now_iso`: now, as the collector stamps it;
- `lift_access.survey.dumps`: one observation as a sorted JSON line;
- `lift_site.model.month_bounds` and `month_list`: calendar months;
- `html.escape`: every value interpolated into the site's HTML.

## CSS

The tokens, base CSS and row, bar and card components come from statusui
(`CLAUDE.md` § The UI is shared). `lift_site/site.css` is this site's own: it
names classes with words, takes its colours from the shared variables
(`--critical`, `--maint`, `--warning`, `--good`, `--cell-empty`, `--muted`) and
its sizes from the shared scale. Its own variables are the grid columns,
`--row-cols` and `--stats-cols`, and `--kind-icon` for the bar glyphs.

## The style check's blind spots

`scripts/style_check.py` is the house changed-lines check for this repo. Beyond
the house list it refuses a comment that cites an issue or PR number, with or
without a date. What it cannot see:

- **Only Python.** The site's script in `lift_site/site.html` and the CSS are
  not read; review catches those.
- **A person is a handle.** A name beside a date is refused only as `@name`: to
  a regex, a station such as "by Pearse" looks the same as a person.
- Two-letter codes, function length and a missed shared helper, as the house
  page says.

## Dashes

`scripts/no-em-dash.sh` is stricter than `.house/style/writing.md` §
Punctuation: it refuses an en dash in a numeric range too, so a range here is
written with a hyphen (`2019-2024`). It skips `.house/`, the hub's copy.

## Proving a sweep safe

The house page's "affected test suites" means the full suite with
`LIFT_STATUS_DATA_DIR` set: without it `tests/test_site_real.py` skips, and a
sweep that moved what the site publishes passes unseen.
