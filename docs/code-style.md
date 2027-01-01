# Code style

Adds to `.house/style/`. Everything there applies.

## Shared helpers

Before writing one of these again, use the one that exists:

- `lift_status.parse.DUBLIN`: the Europe/Dublin zone;
- `lift_status.store.utc_now_iso`: now, as the collector stamps it;
- `lift_access.survey.dumps`: one observation as a sorted JSON line;
- `lift_site.model.month_bounds` and `month_list`: calendar months;
- `html.escape`: every value interpolated into the site's HTML.

## The statusui pin

- **Owner's rule, pull-requests "Branch, draft, ready" 1:** the Build site workflow commits a new
  statusui pin to `main` without a PR, after this site's tests and build pass. The change was
  looked at in statusui's own PR. Nothing else in `uv.lock` moves this way.

## The monthly station pages

- **Owner's rule, pull-requests "Branch, draft, ready" 1:** the Refresh station facts workflow
  pushes a new snapshot to `lifts-data` `main` without a PR when nothing the site reads has
  changed. There is nothing in it to review (`notes/station-access.md`).

## CSS

The scale and colour variables are statusui's (`CLAUDE.md` § The UI is shared).
`lift_site/site.css` defines only `--row-cols` and `--stats-cols` (grid columns)
and `--kind-icon` (the bar glyphs).

## Dashes

`scripts/no-em-dash.sh` is stricter than `.house/style/writing.md` §
Punctuation: it refuses an en dash in a numeric range too, and stays a plain
byte grep. A range here is written with a hyphen (`2019-2024`).

## Proving a sweep safe

The house page's "affected test suites" means the full suite with
`LIFT_STATUS_DATA_DIR` set (`CLAUDE.md` says why).
