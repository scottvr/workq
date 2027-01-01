"""The parallel runner, on small suites written for each test."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
    def run_suite(self, slowest=0, part=(1, 1), **files):
        """Run a suite made of these files, and return whether it passed and what was printed."""
        with tempfile.TemporaryDirectory() as directory:
            # Names of their own, because discovery imports them into this process.
            for name, source in files.items():
                Path(directory, f"test_{name}_for_parallel.py").write_text(source)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), isolated_imports():
                ok = parallel.run(directory, directory, 2, slowest=slowest, part=part)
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

    def test_a_part_runs_its_own_tests_and_fails_on_their_problems_only(self):
        # In the order of their names: Good.test_a, Good.test_b, Dies.test_dies.
        files = {"a": PASS, "b": DIES}
        ok, err = self.run_suite(part=(2, 2), **files)
        self.assertTrue(ok, err)
        self.assertIn("OK: 1 of 1 tests in part 2 of 2 passed", err)
        ok, err = self.run_suite(part=(1, 2), **files)
        self.assertFalse(ok)
        self.assertRegex(err, r"did not run and pass: .*\.test_dies\n")
        ok, err = self.run_suite(part=(4, 4), **files)
        self.assertFalse(ok, "a part without tests must not pass")
        self.assertIn("found no tests", err)

    def test_a_file_that_cannot_be_loaded_fails_every_part(self):
        for number in (1, 2):
            ok, err = self.run_suite(part=(number, 2), good=PASS, unloadable="import no_such_module")
            self.assertFalse(ok)
            self.assertIn("no_such_module", err)

    def test_the_parts_together_are_all_tests_with_none_twice(self):
        here = Path(__file__).parent
        tests, errors = parallel.discover(str(here), str(here.parent))
        self.assertEqual(errors, [])
        everything = sorted(test.id() for test in tests)
        for count in (1, 2, 4, 7):
            parts = [[test.id() for test in parallel.select(tests, number, count)]
                     for number in range(1, count + 1)]
            self.assertEqual(sorted(name for part in parts for name in part), everything)
            # The order in which a machine finds the tests makes no difference.
            for number, part in enumerate(parts, 1):
                again = [test.id() for test in parallel.select(tests[::-1], number, count)]
                self.assertEqual(sorted(again), sorted(part))

    def test_tests_with_a_shared_fixture_are_in_the_same_part(self):
        with tempfile.TemporaryDirectory() as directory, isolated_imports():
            Path(directory, "test_shared_for_parallel.py").write_text(SHARED)
            Path(directory, "test_good_for_parallel.py").write_text(PASS)
            tests, _ = parallel.discover(directory, directory)
            sizes = [len(parallel.select(tests, number, 3)) for number in (1, 2, 3)]
        self.assertEqual(sizes, [1, 1, 2])

    def test_a_part_that_does_not_exist_is_refused(self):
        for part in ("0/4", "5/4", "1/0", "2", "-1/4", "a/b", "1/4/2", ""):
            with self.subTest(part), mock.patch.object(parallel, "run") as run:
                err = io.StringIO()
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stopped:
                    parallel.main([f"--part={part}"])
                self.assertEqual(stopped.exception.code, 2)
                self.assertIn("argument --part", err.getvalue())
                run.assert_not_called()
        with self.assertRaisesRegex(ValueError, "no part 5 of 4"):
            parallel.select([], 5, 4)

    def test_the_command_runs_the_part_it_is_given(self):
        for args, part in (["--part", "2/4"], (2, 4)), ([], (1, 1)):
            with mock.patch.object(parallel, "run", return_value=True) as run:
                self.assertEqual(parallel.main(args), 0)
            self.assertEqual(run.call_args.args[-1], part)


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
