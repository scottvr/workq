"""Commands that run at the same time in one clone.

A hook stops one command while Git holds the lock on a ref, or just after Git has moved one, and
the other runs from start to finish meanwhile. So they collide every time.
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from tests.repos import git, link_script
from tests.test_choosing import ChoosingTest
from workq.claims import GitError, Queue

ROOT = Path(__file__).resolve().parent.parent

# How long to wait for a command. Only one that is stuck takes this long: on a busy Windows machine,
# starting one has taken more than 30 seconds.
PATIENCE = 120

# Git runs this at each step of moving refs, with the step as its argument and a line for each ref:
# the old commit, the new one and the name. It stops only the command that has HOLD set, once, and
# for longer than PATIENCE, so that it never lets go while the other command is still running.
HOOK = """#!/bin/sh
[ -n "$HOLD" ] && [ "$1" = "$HOLD_AT" ] && [ ! -e "$HOLD/held" ] || exit 0
grep -q "$HOLD_REF" || exit 0
: > "$HOLD/held"
tries=0
while [ ! -e "$HOLD/go" ] && [ $tries -lt 4800 ]; do
    sleep 0.05
    tries=$((tries + 1))
done
"""


class SharedCloneTest(ChoosingTest):
    def setUp(self):
        super().setUp()
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        link_script(hooks / "reference-transaction", HOOK)
        self.hold_dir = self.root / "hold"
        self.hold_dir.mkdir()

    def start(self, *args, **env):
        return subprocess.Popen([sys.executable, "-m", "workq", *args], cwd=self.repo, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env={**os.environ, "PYTHONPATH": str(ROOT), **env})

    def collide(self, held, other, *, at, ref):
        """Run the command `other` while `held` is stopped at a step of moving `ref`, a pattern.

        Returns whether `held` ever got to that step. Both commands must succeed.
        """
        first = self.start(*held, HOLD=str(self.hold_dir), HOLD_AT=at, HOLD_REF=ref)
        try:
            deadline = time.monotonic() + PATIENCE
            while not (self.hold_dir / "held").exists() and first.poll() is None:
                self.assertLess(time.monotonic(), deadline, "the first command is stuck")
                time.sleep(0.01)
            stopped = (self.hold_dir / "held").exists()
            second = self.start(*other)
            err = second.communicate(timeout=PATIENCE)[1]
            if stopped:
                self.assertIsNone(first.poll(), "the first command did not wait for the second")
            self.assertEqual(second.returncode, 0, err)
        finally:
            (self.hold_dir / "go").touch()
            err = first.communicate(timeout=PATIENCE)[1]
        self.assertEqual(first.returncode, 0, err)
        self.assertEqual(git(self.repo, "for-each-ref", "refs/workq/fetch"), "")
        return stopped

    def collide_claims(self, ref):
        """Let two workers claim while the first has `ref` locked, and check what they got."""
        base = self.tasks("- [ ] One.", "- [ ] Two.")
        stopped = self.collide(("claim", "--worker", "alice"), ("claim", "--worker", "bob"),
                               at="prepared", ref=f" {ref}$")
        claims = self.queue.load().claims.values()
        self.assertEqual({claim.worker for claim in claims}, {"alice", "bob"})
        self.assertEqual({claim.text for claim in claims}, {"One.", "Two."})
        self.assertEqual({(claim.base, claim.target) for claim in claims}, {(base, "trunk")})
        return stopped


class LockedRefTest(SharedCloneTest):
    def test_another_command_has_the_target_ref_locked(self):
        self.assertTrue(self.collide_claims("refs/workq/target"))

    def test_another_command_has_the_queue_ref_locked(self):
        self.assertTrue(self.collide_claims("refs/workq/work-queue"))

    def test_a_fetch_leaves_the_remote_tracking_branches_alone(self):
        # They are shared as well, so a fetch that moved them could find them locked.
        self.assertFalse(self.collide_claims("refs/remotes/origin/trunk"))


class OtherBranchTest(SharedCloneTest):
    def test_a_command_never_acts_on_a_commit_fetched_for_another_branch(self):
        base = self.tasks("- [ ] New.")
        self.tasks("- [ ] Old.", branch="sprint/old")
        old = self.hold("Old.", target="sprint/old")
        # `status` also reads sprint/old, after trunk, to find the box of the claim from there.
        self.assertTrue(self.collide(("claim", "--worker", "alice"), ("status",),
                                     at="committed", ref=f" {base} "))
        claims = self.queue.load().claims
        self.assertEqual(claims.pop(old.task), old)
        [claim] = claims.values()
        self.assertEqual((claim.text, claim.base, claim.target), ("New.", base, "trunk"))


class FailedFetchTest(ChoosingTest):
    def test_another_failure_is_reported_at_once_in_its_own_words(self):
        run, fetches = Queue._run, []

        def count(queue, *args, **kwargs):
            if args[0] == "fetch":
                fetches.append(args)
            return run(queue, *args, **kwargs)

        with mock.patch.object(Queue, "_run", count):
            for fetch in (lambda: self.queue.fetch_branch("missing"),
                          Queue(self.repo, branch="missing").load):
                with self.assertRaisesRegex(
                        GitError, re.escape("git fetch failed: fatal: couldn't find remote ref "
                                            "refs/heads/missing")):
                    fetch()
        self.assertEqual(len(fetches), 2)
