# Code style

Adds to `.house/style/`. Everything there applies.

## Shared helpers

Before writing one of these again, use the one that exists:

- `lift_status.parse.DUBLIN`: the Europe/Dublin zone;
- `lift_status.store.utc_now_iso`: now, as the collector stamps it;
- `lift_access.survey.dumps`: one observation as a sorted JSON line;
- `lift_site.model.month_bounds` and `month_list`: calendar months;
- `html.escape`: every value interpolated into the site's HTML.

## Code copied between repos

Some files here are close copies of files in another repo. If you fix a bug in one, check the other.

- `client.py`, `alert.py` and `__main__.py` in `lift_status/`: copies are in `esb_outages/` in esb
- `lift_site/__main__.py`: a copy is in `esb_site/` in esb
- `scripts/install-native.sh` and `tests/test_site_css.py`: in esb
- `scripts/check-site.sh`: in esb and rail-delays
- `tests/test_ui_globals.py`: in esb and uisce
- `tests/test_site_cli.py`: in rail-delays

## The statusui pin

- **Owner's rule, pull-requests "Branch, draft, ready" 1:** the Build site workflow commits a new
  statusui pin to `main` without a PR, after this site's tests and build pass. The change was
  looked at in statusui's own PR. Nothing else in `uv.lock` moves this way.

## The monthly station pages

- **Owner's rule, pull-requests "Branch, draft, ready" 1:** the Refresh station facts workflow
  pushes a new snapshot to `lifts-data` `main` without a PR when nothing the site uses has
  changed. There is nothing in it to review (`notes/station-access.md`).

## CSS

The scale and colour variables are statusui's (`CLAUDE.md` § The UI is shared).
`lift_site/site.css` defines only `--row-cols` and `--stats-cols` (grid columns)
and `--kind-icon` (the bar glyphs).

## Dashes

Owner's rule, writing § Punctuation: no en dashes either, even in number ranges. Write a range with a
hyphen (`2019-2024`). The shared style check refuses both dashes on every changed line of every text
file.

## Proving a sweep safe

The house page's "affected test suites" means the full suite with
`LIFT_STATUS_DATA_DIR` set (`CLAUDE.md` says why).
