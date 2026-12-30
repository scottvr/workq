import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from workq import __version__, cli, commands, versioning


class CliTest(unittest.TestCase):
    def test_version_from_module_entry_point(self):
        result = subprocess.run([sys.executable, "-m", "workq", "--version"],
                                capture_output=True, text=True)
        self.assertEqual(result.stdout, f"workq {versioning.current_version()}\n")
        self.assertEqual(result.returncode, 0)

    def test_no_command_prints_help_and_fails(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main([]), 2)
        self.assertIn("usage: workq", out.getvalue())

    def test_command_module_is_discovered(self):
        source = (
            "def register(subparsers):\n"
            "    parser = subparsers.add_parser('probe')\n"
            "    parser.set_defaults(run=lambda args: 7)\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "probe_for_test.py").write_text(source)
            self.addCleanup(sys.modules.pop, "workq.commands.probe_for_test", None)
            with mock.patch.object(commands, "__path__", [directory]):
                self.assertEqual(cli.main(["probe"]), 7)


if __name__ == "__main__":
    unittest.main()
