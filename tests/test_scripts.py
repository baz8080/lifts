import os
import subprocess
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).resolve().parent.parent / "scripts" / "lift-wrapper.sh"


class TestWrapper(unittest.TestCase):
    """lift-wrapper.sh with stand-ins for id and sudo that record what sudo got."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.bin = Path(temporary.name)
        (self.bin / "id").write_text("#!/bin/sh\necho 0\n")
        (self.bin / "sudo").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$RECORD.argv"\nenv > "$RECORD.env"\n')
        for name in ("id", "sudo"):
            (self.bin / name).chmod(0o755)

    def _run_wrapper(self, settings):
        """The arguments and the environment that sudo got, as lists of lines."""
        record = self.bin / "record"
        inherited = {name: value for name, value in os.environ.items() if not name.startswith("LIFT_STATUS_")}
        path = f"{self.bin}:{os.environ['PATH']}"
        env = {**inherited, **settings, "RECORD": str(record), "PATH": path}
        subprocess.run(["sh", str(WRAPPER), "stats"], env=env, check=True, timeout=30)
        return [Path(f"{record}.{kind}").read_text().splitlines() for kind in ("argv", "env")]

    def test_secrets_reach_sudo_in_the_environment_not_its_command_line(self):
        secrets = {
            "LIFT_STATUS_ALERT_WEBHOOK": "https://ntfy.example/secret-topic",
            "LIFT_STATUS_API_KEY": "secret-key",
        }
        argv, passed = self._run_wrapper(secrets)
        self.assertNotIn("secret", "\n".join(argv))
        self.assertIn("stats", argv)
        [preserved] = [argument for argument in argv if argument.startswith("--preserve-env=")]
        for name, value in secrets.items():
            self.assertIn(name, preserved)
            self.assertIn(f"{name}={value}", passed)

    def test_an_unset_or_empty_grace_is_not_passed_on(self):
        for settings in ({}, {"LIFT_STATUS_GRACE_MISSES": ""}):
            with self.subTest(settings=settings):
                _, passed = self._run_wrapper(settings)
                self.assertFalse([line for line in passed if line.startswith("LIFT_STATUS_GRACE_MISSES")])

    def test_a_grace_that_is_set_is_passed_on(self):
        _, passed = self._run_wrapper({"LIFT_STATUS_GRACE_MISSES": "3"})
        self.assertIn("LIFT_STATUS_GRACE_MISSES=3", passed)


if __name__ == "__main__":
    unittest.main()
