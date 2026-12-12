from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "style_check.py"
spec = importlib.util.spec_from_file_location("style_check", SCRIPT)
style_check = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = style_check
spec.loader.exec_module(style_check)

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
}


class RepositoryCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, env=GIT_ENV, check=True, capture_output=True)

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source))

    def commit(self, message="commit"):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def findings(self):
        return [
            (finding.line, finding.message)
            for finding in style_check.check(style_check.default_base(cwd=self.root), cwd=self.root)
        ]


class TestChangedLinesOnly(RepositoryCase):
    def test_an_untouched_one_letter_name_is_left_alone(self):
        self.write("module.py", "x = 1\n")
        self.commit()
        self.git("checkout", "-q", "-b", "feature")
        self.write("module.py", "x = 1\ntotal = 2\n")
        self.assertEqual(self.findings(), [])

    def test_a_new_one_letter_name_is_refused(self):
        self.write("module.py", "total = 1\n")
        self.commit()
        self.git("checkout", "-q", "-b", "feature")
        self.write("module.py", "total = 1\nx = 2\n")
        self.assertEqual(self.findings(), [(2, "one-letter name 'x' in an assignment")])

    def test_committed_lines_on_the_branch_count(self):
        self.commit("root")
        self.git("checkout", "-q", "-b", "feature")
        self.write("module.py", "x = 2\n")
        self.commit()
        self.assertEqual(self.findings(), [(1, "one-letter name 'x' in an assignment")])

    def test_an_untracked_file_counts_in_full(self):
        self.commit("root")
        self.write("new.py", "def f(a):\n    return a\n")
        self.assertEqual(self.findings(), [(1, "one-letter name 'a' in a parameter")])

    def test_diff_settings_in_the_user_config_do_not_hide_changes(self):
        self.write("module.py", "total = 1\n")
        self.commit()
        self.write("module.py", "total = 1\nx = 2\n")
        for setting in ("diff.mnemonicPrefix", "diff.noprefix"):
            config = {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": setting,
                "GIT_CONFIG_VALUE_0": "true",
            }
            with self.subTest(setting=setting), mock.patch.dict(os.environ, config):
                self.assertEqual(self.findings(), [(2, "one-letter name 'x' in an assignment")])

    def test_names_with_spaces_and_accents_are_read(self):
        self.write("a module.py", "total = 1\n")
        self.write("dún.py", "total = 1\n")
        self.commit()
        self.write("a module.py", "total = 1\nx = 2\n")
        self.write("dún.py", "total = 1\ny = 2\n")
        self.write("új.py", "z = 3\n")
        paths = [
            finding.path
            for finding in style_check.check(style_check.default_base(cwd=self.root), cwd=self.root)
        ]
        self.assertEqual(sorted(paths), ["a module.py", "dún.py", "új.py"])

    def test_a_base_that_does_not_exist_cannot_be_looked_at(self):
        with self.assertRaises(style_check.CouldNotLook):
            style_check.check("no-such-ref", cwd=self.root)


class TestNames(unittest.TestCase):
    def names(self, source):
        source = textwrap.dedent(source)
        lines = set(range(1, source.count("\n") + 2))
        return [
            finding.message.split(" in ", 1)[1]
            for finding in style_check.name_findings("module.py", source, lines)
        ]

    def test_one_line_comprehensions_and_lambdas_are_allowed(self):
        self.assertEqual(
            self.names("codes = [o.code for o in outages]\nkey = lambda o: o.code\n"), []
        )

    def test_a_comprehension_spread_over_lines_is_not(self):
        source = """\
        codes = [
            o.code
            for o in outages
        ]
        """
        self.assertEqual(self.names(source), ["a multi-line comprehension"])

    def test_loop_counters_are_allowed_and_other_loop_names_are_not(self):
        self.assertEqual(
            self.names("for i in range(3):\n    pass\nfor o in outages:\n    pass\n"), ["a for"]
        )

    def test_every_other_binding_is_checked(self):
        source = """\
        import json as j
        def load(p, *, q=None):
            with open(p) as f:
                try:
                    return j.load(f)
                except ValueError as e:
                    raise
        """
        self.assertEqual(
            sorted(self.names(source)),
            sorted(["an import alias", "a parameter", "a parameter", "a with", "an except"]),
        )

    def test_underscore_is_allowed(self):
        self.assertEqual(self.names("_ = compute()\nfor _ in range(3):\n    pass\n"), [])


class TestComments(unittest.TestCase):
    def messages(self, source):
        return [
            finding.message for finding in style_check.comment_findings("module.py", source, {1})
        ]

    def test_an_issue_or_pr_number_is_refused(self):
        for comment in ("# see issue #53", "# from PR 12", "# baz8080/lifts#7", "# pull/66"):
            with self.subTest(comment=comment):
                self.assertEqual(len(self.messages(comment + "\n")), 1)

    def test_a_handle_beside_a_date_is_refused(self):
        self.assertEqual(len(self.messages("# asked for by @someone on 2026-08-29\n")), 1)

    def test_a_station_or_the_operator_beside_a_date_is_not_a_person(self):
        self.assertEqual(self.messages("# reworded by Irish Rail on 2026-09-14\n"), [])
        self.assertEqual(self.messages("# split by Pearse in August 2026\n"), [])

    def test_a_date_alone_and_a_colour_are_fine(self):
        self.assertEqual(self.messages("# the first poll landed on 2026-08-08\n"), [])
        self.assertEqual(self.messages("# matches #333 in the stylesheet\n"), [])


if __name__ == "__main__":
    unittest.main()
