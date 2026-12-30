"""The parallel runner, on small suites written for each test."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from tests import parallel

PASS = """
import unittest

class Good(unittest.TestCase):
    def test_a(self): pass
    def test_b(self): pass
"""
SHARED = """
import unittest

class Shared(unittest.TestCase):
    count = 0
    @classmethod
    def setUpClass(cls): cls.count += 1
    def test_a(self): self.assertEqual(self.count, 1)
    def test_b(self): self.assertEqual(self.count, 1)
"""
# One problem of each kind. All but the last leave the process alive.
BAD = """
import os, unittest

class Bad(unittest.TestCase):
    def test_fails(self): self.fail("on purpose")
    def test_part_fails(self):
        with self.subTest("part"): self.fail("in part")
    @unittest.skip("not today")
    def test_skipped(self): pass
    @unittest.expectedFailure
    def test_unexpected(self): pass

class Broken(unittest.TestCase):
    @classmethod
    def setUpClass(cls): raise OSError("no fixture")
    def test_never_starts(self): pass
"""
DIES = """
import os, unittest

class Dies(unittest.TestCase):
    def test_dies(self): os._exit(0)
"""
SLOW = """
import time, unittest

class Slow(unittest.TestCase):
    def test_fast(self): pass
    def test_slow(self): time.sleep(0.05)
"""


class ParallelTest(unittest.TestCase):
    def run_suite(self, slowest=0, **files):
        """Run a suite made of these files, and return whether it passed and what was printed."""
        with tempfile.TemporaryDirectory() as directory:
            # Names of their own, because discovery imports them into this process.
            for name, source in files.items():
                Path(directory, f"test_{name}_for_parallel.py").write_text(source)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), isolated_imports():
                ok = parallel.run(directory, directory, 2, slowest=slowest)
        return ok, err.getvalue()

    def test_everything_passes(self):
        ok, err = self.run_suite(good=PASS, shared=SHARED)
        self.assertTrue(ok, err)
        self.assertIn("OK: 4 of 4 tests passed", err)

    def test_every_kind_of_problem_fails_and_is_named(self):
        ok, err = self.run_suite(good=PASS, bad=BAD)
        self.assertFalse(ok)
        for part in ("on purpose", "in part", "not today", "expected to fail", "no fixture"):
            self.assertIn(part, err)
        for name in ("fails", "part_fails", "skipped", "unexpected", "never_starts"):
            self.assertRegex(err, rf"did not run and pass: .*\.test_{name}\n")
        self.assertIn("FAILED: 2 of 7 tests passed", err)

    def test_slowest_prints_tests_and_files(self):
        ok, err = self.run_suite(good=PASS, slow=SLOW, slowest=5)
        self.assertTrue(ok, err)
        self.assertIn("slowest tests (up to 5):", err)
        self.assertIn("slowest test files (up to 5):", err)
        self.assertRegex(err, r"\d+\.\d+s\s+.*test_slow\b")
        self.assertRegex(err, r"\d+\.\d+s\s+test_slow_for_parallel\.py")
        ok, err = self.run_suite(good=PASS)
        self.assertNotIn("slowest", err)

    def test_a_process_that_dies_fails_the_run(self):
        ok, err = self.run_suite(dies=DIES)
        self.assertFalse(ok)
        self.assertRegex(err, r"did not run and pass: .*\.test_dies\n")

    def test_a_file_that_cannot_be_loaded_or_no_tests_at_all(self):
        ok, err = self.run_suite(good=PASS, unloadable="import no_such_module")
        self.assertFalse(ok)
        self.assertIn("no_such_module", err)
        ok, err = self.run_suite()
        self.assertFalse(ok)
        self.assertIn("found no tests", err)


@contextlib.contextmanager
def isolated_imports():
    """Undo what discovery does to this process's imports."""
    path, modules = list(parallel.sys.path), set(parallel.sys.modules)
    try:
        yield
    finally:
        parallel.sys.path[:] = path
        for name in set(parallel.sys.modules) - modules:
            if name.endswith("_for_parallel"):
                del parallel.sys.modules[name]


if __name__ == "__main__":
    unittest.main()
