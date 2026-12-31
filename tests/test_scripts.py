import os
import subprocess
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).resolve().parent.parent / "scripts" / "lift-wrapper.sh"


class TestWrapper(unittest.TestCase):
    """lift-wrapper.sh with stand-ins for id and runuser that record what runuser got."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.bin = Path(temporary.name)
        (self.bin / "id").write_text("#!/bin/sh\necho 0\n")
        (self.bin / "runuser").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$RECORD.argv"\nenv > "$RECORD.env"\n')
        # sudo logs every setting it is handed, so a wrapper that calls it fails here.
        (self.bin / "sudo").write_text("#!/bin/sh\nexit 1\n")
        for name in ("id", "runuser", "sudo"):
            (self.bin / name).chmod(0o755)

    def _run_wrapper(self, settings):
        """The arguments and the environment that runuser got, as lists of lines."""
        record = self.bin / "record"
        inherited = {name: value for name, value in os.environ.items() if not name.startswith("LIFT_STATUS_")}
        path = f"{self.bin}:{os.environ['PATH']}"
        env = {**inherited, **settings, "RECORD": str(record), "PATH": path}
        subprocess.run(["sh", str(WRAPPER), "stats"], env=env, check=True, timeout=30)
        return [Path(f"{record}.{kind}").read_text().splitlines() for kind in ("argv", "env")]

    def test_secrets_reach_the_collector_in_the_environment_and_never_through_sudo(self):
        secrets = {
            "LIFT_STATUS_ALERT_WEBHOOK": "https://ntfy.example/secret-topic",
            "LIFT_STATUS_API_KEY": "secret-key",
        }
        argv, passed = self._run_wrapper(secrets)
        self.assertNotIn("secret", "\n".join(argv))
        self.assertIn("stats", argv)
        for name, value in secrets.items():
            self.assertIn(f"{name}={value}", passed)

    def test_a_setting_that_is_not_set_is_not_passed_on(self):
        _, passed = self._run_wrapper({})
        self.assertFalse([line for line in passed if line.startswith("LIFT_STATUS_GRACE_MISSES")])

    def test_a_grace_that_is_set_is_passed_on(self):
        _, passed = self._run_wrapper({"LIFT_STATUS_GRACE_MISSES": "3"})
        self.assertIn("LIFT_STATUS_GRACE_MISSES=3", passed)


if __name__ == "__main__":
    unittest.main()
