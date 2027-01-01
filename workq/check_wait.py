"""Wait until the checks of a pull request are done, for `workq merge` and `workq publish`."""
import time

from workq.claims import ClaimsError
from workq.github import GitHubError
from workq.watching import _PENDING

EVERY = 30  # seconds from one look to the next
UNREPORTED = 120  # seconds that GitHub gets to report a first check before there are taken to be none
MINUTES = 60  # how long to wait unless told otherwise

PASSED = {"SUCCESS", "SKIPPED", "NEUTRAL"}

sleep = time.sleep  # tests replace these, so that they do not wait
monotonic = time.monotonic


class Stopped(ClaimsError):
    """Waiting cannot help, or took too long. Nothing was merged."""


def judge(checks):
    """Return two lists, which describe the checks that are pending and those that failed."""
    pending, failed = [], []
    for check in checks:
        result = (check.result or "").strip().upper()
        if result in _PENDING:
            pending.append(f"{check.name} is {result or 'pending'}")
        elif result not in PASSED:
            failed.append(f"{check.name} is {result or 'not reported'}")
    return pending, failed


def wait(pulls, number, commit, minutes, note):
    """Return once every check of pull request `number` is done and none has failed.

    Raise Stopped at once if a check fails, the head is no longer `commit`, the branch conflicts or
    the pull request is no longer open, and after `minutes` minutes. `note` is told what is waited
    for, each time that changes. A GitHubError is raised only by the first look: later ones are
    tried again.

    GitHub can report a check a while after the others, so checks count as done when two looks in a
    row find the same ones done.
    """
    began = monotonic()
    end = began + minutes * 60
    said = done = None
    first = True
    while True:
        try:
            state, base, head, mergeable, checks = pulls.progress(number)
        except GitHubError as error:
            if first:
                raise
            waiting, done = f"GitHub to answer ({error})", None
        else:
            if state == "merged":
                raise Stopped(f"PR {number} is already merged")
            if state != "open":
                raise Stopped(f"PR {number} is {state}, not open")
            if head != commit:
                raise Stopped(f"PR {number} head is {head}, not {commit}")
            if mergeable == "CONFLICTING":
                raise Stopped(f"PR {number} conflicts with {base}")
            pending, failed = judge(checks)
            if failed:
                raise Stopped(f"PR {number} has a failed check: {'; '.join(failed)}")
            names = sorted(check.name for check in checks)
            if pending:
                waiting, done = "; ".join(pending), None
            elif not checks and monotonic() - began < UNREPORTED:
                waiting = "a check to be reported"
            elif mergeable != "MERGEABLE":
                waiting = "GitHub to say whether it conflicts"
            elif not checks or names == done:
                return
            else:
                waiting, done = "any further check to be reported", names
        first = False
        if waiting != said:
            note(f"waiting for PR {number}: {waiting}")
            said = waiting
        left = end - monotonic()
        if left <= 0:
            raise Stopped(f"PR {number} was not merged: after {minutes} minute(s) it still waits "
                          f"for {waiting}")
        sleep(min(EVERY, left))
