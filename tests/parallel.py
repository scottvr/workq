"""Run every test in several processes: `python3 -m tests.parallel [-j JOBS]`.

It finds the same tests as `python3 -m unittest discover -s tests -t .` and succeeds only if each
of them ran and passed. A skipped test did not run, nor did one whose process died.
"""
import argparse
import multiprocessing
import os
import sys
import time
import unittest
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed


def discover(start, top):
    """Return every test, and a report on each file that could not be loaded."""
    loader = unittest.TestLoader()
    tests = list(_flatten(loader.discover(start, top_level_dir=top)))
    return tests, loader.errors


def _flatten(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _flatten(test)
        else:
            yield test


def batches(tests):
    """Group test IDs into units of work.

    Each test is its own, so that long ones spread out, except that tests sharing a class or module
    fixture stay together so that it is set up once.
    """
    groups = {}
    for test in tests:
        kind = type(test)
        if hasattr(sys.modules[kind.__module__], "setUpModule"):
            key = kind.__module__
        elif kind.setUpClass.__func__ is not unittest.TestCase.setUpClass.__func__:
            key = f"{kind.__module__}.{kind.__qualname__}"
        else:
            key = test.id()
        groups.setdefault(key, []).append(test.id())
    return list(groups.values())


class _Result(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.passed = []
        self.timings = []
        self._started = None

    def startTest(self, test):
        super().startTest(test)
        self._started = time.perf_counter()

    def stopTest(self, test):
        super().stopTest(test)
        if self._started is not None:
            self.timings.append((time.perf_counter() - self._started, test.id()))
            self._started = None

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.append(test.id())


def run_batch(ids):
    """Run tests in this process. Return passed IDs, problem reports and test timings."""
    result = _Result()
    unittest.TestLoader().loadTestsFromNames(ids).run(result)
    problems = [(str(test), details) for test, details in result.failures + result.errors]
    problems += [(str(test), f"skipped: {reason}\n") for test, reason in result.skipped]
    problems += [(str(test), "expected to fail\n") for test, _ in result.expectedFailures]
    problems += [(str(test), "passed, but was expected to fail\n")
                 for test in result.unexpectedSuccesses]
    return result.passed, problems, result.timings


def run(start, top, jobs, slowest=0):
    """Run every test below `start`, print what went wrong, and return whether all passed."""
    began = time.monotonic()
    top = os.path.abspath(top)
    if top not in sys.path:
        sys.path.insert(0, top)  # the other processes get a copy of this path
    tests, errors = discover(start, top)
    for error in errors:
        print(error, file=sys.stderr)
    if errors or not tests:
        print("FAILED: " + ("some tests could not be loaded" if errors else "found no tests"),
              file=sys.stderr)
        return False
    missing = Counter(test.id() for test in tests)
    modules = {test.id(): type(test).__module__ for test in tests}
    timings = []
    problems = 0
    # A new interpreter for each process, on every platform, so that they share nothing.
    import tempfile
    prepared = (tempfile.TemporaryDirectory(prefix="workq-prepared-shared-")
                if os.name == "nt" else None)
    previous = os.environ.get("WORKQ_PREPARED_DIR")
    if prepared is not None:
        os.environ["WORKQ_PREPARED_DIR"] = prepared.name
    try:
        with ProcessPoolExecutor(jobs, multiprocessing.get_context("spawn")) as pool:
            for future in as_completed([pool.submit(run_batch, batch) for batch in batches(tests)]):
                try:
                    passed, found, took = future.result()
                except Exception as error:  # the tests of this batch stay in `missing`
                    passed, found, took = [], [("a batch of tests was lost", f"{error}\n")], []
                missing.subtract(passed)
                timings += took
                problems += len(found)
                for name, details in found:
                    print(f"{'=' * 70}\n{name}\n{'-' * 70}\n{details}", file=sys.stderr)
    finally:
        if prepared is not None:
            if previous is None:
                os.environ.pop("WORKQ_PREPARED_DIR", None)
            else:
                os.environ["WORKQ_PREPARED_DIR"] = previous
            prepared.cleanup()
    unfinished = sorted(name for name, count in missing.items() if count)
    for name in unfinished:
        print(f"did not run and pass: {name}", file=sys.stderr)
    ok = not problems and not unfinished
    print(f"{'OK' if ok else 'FAILED'}: {len(tests) - len(unfinished)} of {len(tests)} tests "
          f"passed in {time.monotonic() - began:.1f}s with {jobs} processes", file=sys.stderr)
    if slowest:
        _show_slowest(timings, modules, top, slowest)
    return ok


def _show_slowest(timings, modules, top, count):
    def file_of(test_id):
        module = sys.modules.get(modules.get(test_id, ""))
        path = getattr(module, "__file__", None)
        if path:
            try:
                return os.path.relpath(path, top).replace(os.sep, "/")
            except ValueError:
                return path.replace(os.sep, "/")
        return modules.get(test_id, test_id.rsplit(".", 1)[0])

    print(f"slowest tests (up to {count}):", file=sys.stderr)
    for seconds, name in sorted(timings, key=lambda item: (-item[0], item[1]))[:count]:
        print(f"  {seconds:7.2f}s  {name}", file=sys.stderr)
    totals = Counter()
    for seconds, name in timings:
        totals[file_of(name)] += seconds
    print(f"slowest test files (up to {count}):", file=sys.stderr)
    for name, seconds in sorted(totals.items(), key=lambda item: (-item[1], item[0]))[:count]:
        print(f"  {seconds:7.2f}s  {name}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(prog="python3 -m tests.parallel", description="Run every "
                                     "test in several processes, and fail unless all pass.")
    per_cpu = 4 if os.name == "nt" else 1
    parser.add_argument("-j", "--jobs", type=int,
                        default=min(16, (os.cpu_count() or 1) * per_cpu),
                        help="how many processes to use (default: %(default)s; on Windows, "
                             "4 per CPU because starting Git is slow")
    parser.add_argument("--slowest", type=int, default=0, metavar="N",
                        help="print the N slowest tests and test files with their times")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.slowest < 0:
        parser.error("--slowest must be zero or more")
    here = os.path.dirname(os.path.abspath(__file__))
    return 0 if run(here, os.path.dirname(here), args.jobs, args.slowest) else 1


if __name__ == "__main__":
    sys.exit(main())
