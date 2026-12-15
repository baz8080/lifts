# Code style

2026-12-12. The aim is code that reads as if a careful person wrote it. A
cleanup gets there in small commits, and each one provably changes only what it
says it changes. `CLAUDE.md` already covers comments and punctuation. This file
covers the rest.

## Rules

1. **Names say what a thing is.** No one-letter names, except:
   - a one-line comprehension, like `[o.code for o in outages]`, or a lambda;
   - an `i`, `j` or `k` loop counter.

   Everywhere else, `o` is `outage`, `g` is `graph` and `e` is `error`. Two-letter
   codes such as `ym`, `cm` or `ch` break the same rule, and so do short fixture
   names. Name a function for what it returns or what it does.
2. **One name, one job.** Two functions that share a name must do the same
   thing. Before writing a helper, look here for one that already exists:
   - `lift_status.parse.DUBLIN`: the Europe/Dublin zone;
   - `lift_status.store.utc_now_iso`: now, as the collector stamps it;
   - `lift_access.survey.dumps`: one observation as a sorted JSON line;
   - `lift_site.model.month_bounds` and `month_list`: calendar months;
   - `html.escape`: every value interpolated into the site's HTML.
3. **A function fits on a screen**, about 50 lines. Pull steps out into helpers
   whose names read as an outline of the work.
4. **One thing per line.** `ruff format` owns layout. CI checks it, and a Claude
   Code hook runs it on every edited file. Do not pack logic into one long
   expression.
5. **Comments give the reason** in a line or two (`CLAUDE.md` § Comments). Who,
   when, and issue or PR numbers go in the commit message. A deliberate owner's
   rule stays as a plain sentence, so nobody undoes it.
6. **No dead code**, no stale comments and no commented-out code.
7. **CSS reuses shared looks.** The tokens and components come from statusui.
   `lift_site/site.css` names classes with words and takes its sizes from the
   shared scale.

Tidy the code a change touches, not the whole file. When a fix touches lines
that break rule 1, rename the names on those lines in the same change, and
offer the rest of the file as its own change.

## The check

`scripts/style_check.py` reads only the lines a branch adds or changes, against
`HEAD^1` in CI and against the merge-base with `main` locally. It refuses:

- one-letter names in assignments, parameters, `for` targets, `with` targets,
  `except` clauses and import aliases (the exceptions under rule 1 still apply);
- comprehensions that span more than one line and bind a one-letter name;
- comments that cite an issue or PR number, or tag a person (`@name`) beside a
  date. A name in plain words is not refused: to a regex, a station such as
  "by Pearse" looks the same as a person.

It exits 1 on findings and 2 when it could not look. A renamed line counts as a
changed line, so renaming a name means renaming every use of it.

## Keeping a sweep safe

- **Formatting and renames:** compare each module's AST before and after, with
  identifiers blanked for a rename, then run the suite with
  `LIFT_STATUS_DATA_DIR` set.
- **One kind of change per commit:** format only, move only, rename only, or
  behaviour. Never mix a move with an edit.
