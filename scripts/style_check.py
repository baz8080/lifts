#!/usr/bin/env python3
"""Refuse new breaches of notes/code-style.md on the lines a branch changes.

    python3 scripts/style_check.py [--base REF] [FILE ...]

Exit 0 when clean, 1 with findings, 2 when it could not look.
"""

from __future__ import annotations

import argparse
import ast
import io
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

LOOP_COUNTERS = frozenset("ijk")
ARTICLE = {"assignment": "an", "except": "an", "import alias": "an"}
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")
ISSUE_REFERENCE = re.compile(
    r"\b(?:issues?|prs?|pull requests?)\s*#?\d+|\bpull/\d+|\b[\w.-]+/[\w.-]+#\d+", re.I
)
DATE = re.compile(
    r"\b20\d\d-\d\d(?:-\d\d)?\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+20\d\d\b"
)
# Only a handle: "by Pearse" and "Irish Rail said" are stations and the operator.
PERSON = re.compile(r"@[A-Za-z][\w-]+")


class CouldNotLook(Exception):
    pass


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    message: str

    def __str__(self):
        return f"{self.path}:{self.line}: {self.message}"


def git(*args, cwd=None):
    result = subprocess.run(
        ["git", "-c", "core.quotePath=false", *args], capture_output=True, text=True, cwd=cwd
    )
    if result.returncode != 0:
        raise CouldNotLook(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def default_base(cwd=None):
    """The merge-base with whichever of main and origin/main is newer."""
    candidates = []
    for ref in ("main", "origin/main"):
        try:
            stamp = int(git("log", "-1", "--format=%ct", ref, cwd=cwd))
        except CouldNotLook:
            continue
        candidates.append((stamp, ref))
    if not candidates:
        raise CouldNotLook("neither main nor origin/main exists; pass --base")
    newest = max(candidates)[1]
    return git("merge-base", "HEAD", newest, cwd=cwd).strip()


def changed_lines(base, cwd=None):
    """{path: set of line numbers} added or changed since base, working tree included."""
    changed: dict[str, set[int]] = {}
    path = None
    # Fixed prefixes and no external tool: diff.noprefix, diff.mnemonicPrefix and
    # diff.external would otherwise reshape the headers and pass every file unread.
    diff = git(
        "diff",
        "--no-ext-diff",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "-U0",
        "--no-color",
        base,
        "--",
        "*.py",
        cwd=cwd,
    )
    for line in diff.splitlines():
        if line.startswith("+++ "):
            # git ends the header with a tab when the name has a space in it
            path = line[6:].rstrip("\t") if line.startswith("+++ b/") else None
        elif path and (match := HUNK.match(line)):
            start, count = int(match[1]), int(match[2] or 1)
            changed.setdefault(path, set()).update(range(start, start + count))
    untracked = git("ls-files", "-z", "--others", "--exclude-standard", "--", "*.py", cwd=cwd)
    root = Path(cwd or ".")
    for name in filter(None, untracked.split("\0")):
        line_count = len((root / name).read_text().splitlines())
        changed[name] = set(range(1, line_count + 1))
    return {name: lines for name, lines in changed.items() if lines}


def _parents(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _short(name):
    return name is not None and len(name) == 1 and name != "_"


def _bound_names(tree):
    """(name, line, where) for every name the module binds."""
    parents = _parents(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            yield node.id, node.lineno, _binding_site(node, parents)
        elif isinstance(node, ast.arg):
            where = "lambda" if isinstance(parents[parents[node]], ast.Lambda) else "parameter"
            yield node.arg, node.lineno, where
        elif isinstance(node, ast.ExceptHandler) and node.name:
            yield node.name, node.lineno, "except"
        elif isinstance(node, ast.alias) and node.asname:
            yield node.asname, node.lineno, "import alias"


def _binding_site(node, parents):
    child, parent = node, parents.get(node)
    while parent is not None and isinstance(parent, (ast.Tuple, ast.List, ast.Starred)):
        child, parent = parent, parents.get(parent)
    if isinstance(parent, ast.comprehension):
        expression = parents[parent]
        one_line = expression.lineno == expression.end_lineno
        return "comprehension" if one_line else "multi-line comprehension"
    if isinstance(parent, (ast.For, ast.AsyncFor)) and parent.target is child:
        return "for"
    if isinstance(parent, ast.withitem):
        return "with"
    return "assignment"


def name_findings(path, source, lines):
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as error:
        return [Finding(path, error.lineno or 0, f"could not parse: {error.msg}")]
    findings = []
    for name, line, where in _bound_names(tree):
        if line not in lines or not _short(name):
            continue
        if where in ("comprehension", "lambda"):
            continue
        if where == "for" and name in LOOP_COUNTERS:
            continue
        findings.append(
            Finding(path, line, f"one-letter name {name!r} in {ARTICLE.get(where, 'a')} {where}")
        )
    return findings


def comment_findings(path, source, lines):
    findings = []
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, SyntaxError):
        return findings
    for token in tokens:
        if token.type != tokenize.COMMENT or token.start[0] not in lines:
            continue
        text = token.string
        if ISSUE_REFERENCE.search(text):
            findings.append(
                Finding(path, token.start[0], "comment cites an issue or PR; put it in the commit")
            )
        elif DATE.search(text) and PERSON.search(text):
            findings.append(
                Finding(path, token.start[0], "comment names who and when; put it in the commit")
            )
    return findings


def check(base, only=None, cwd=None):
    root = Path(cwd or ".")
    findings = []
    for path, lines in sorted(changed_lines(base, cwd=cwd).items()):
        if only is not None and path not in only:
            continue
        file = root / path
        if not file.exists():
            continue
        source = file.read_text()
        findings += name_findings(path, source, lines)
        findings += comment_findings(path, source, lines)
    return sorted(findings, key=lambda finding: (finding.path, finding.line))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", help="compare against this ref (CI passes HEAD^1)")
    parser.add_argument("files", nargs="*", help="limit the report to these paths")
    args = parser.parse_args(argv)
    try:
        root = git("rev-parse", "--show-toplevel").strip()
        base = args.base or default_base(cwd=root)
        only = {str(Path(name).resolve().relative_to(root)) for name in args.files} or None
        findings = check(base, only=only, cwd=root)
    except (CouldNotLook, OSError, ValueError) as error:
        print(f"style check could not look: {error}", file=sys.stderr)
        return 2
    for finding in findings:
        print(finding)
    if findings:
        print("see notes/code-style.md", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
