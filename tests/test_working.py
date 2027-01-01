"""`workq worker --once`, with stand-in agents."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests import test_choosing
from workq import starting, working

ROOT = Path(__file__).resolve().parent.parent

# The stand-in: it keeps its prompt, writes a file, and then does what its argument says.
AGENT = f"""
import json, os, re, sys, time
sys.path.insert(0, {str(ROOT)!r})
from workq.claims import MAINTAINER, Queue

text = sys.stdin.read()
task = re.search(r"^Task: (\\S+)$", text, re.MULTILINE)[1]
attempt = os.environ["WORKQ_ATTEMPT"]
assert f"Attempt: {{attempt}}" in text
with open(sys.argv[2], "w", encoding="utf-8") as file:
    file.write(text)
with open("work.txt", "w", newline="\\n") as file:
    file.write("done\\n")
queue = Queue(".")
mode = sys.argv[1]
if mode == "finish":
    queue.submit(task, attempt, 5)
elif mode == "fail":
    sys.exit(2)
elif mode == "hang":
    while True:
        time.sleep(0.1)
elif mode == "lose":
    queue.release(task, MAINTAINER, "Taken over.")
    snapshot = queue.load()
    old = snapshot.claims[task]
    queue.claim(snapshot, old.heading, old.text, old.base, "bob", task=task, target=old.target)
elif mode == "waits-for-a-save":
    while True:
        queue = Queue(".")
        tip = queue.fetch_branch(queue.load().claims[task].branch, fresh=True) \\
            if queue.has_branch(queue.load().claims[task].branch) else None
        if tip and queue.read_file(tip, "work.txt"):
            break
        time.sleep(0.1)
    queue.submit(task, attempt, 6)
"""


class WorkerTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        (self.root / "agent.py").write_text(AGENT, encoding="utf-8")
        environment = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "XDG_STATE_HOME": str(self.root / "state"), "LOCALAPPDATA": str(self.root / "state")})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("WORKQ_ATTEMPT", None)
        self.prompt_file = self.root / "prompt.txt"
        self.pulls()
        self.tasks("- [ ] One.")

    def agent(self, mode, **settings):
        command = [sys.executable, str(self.root / "agent.py"), mode, str(self.prompt_file)]
        lines = "".join(f"{key} = {value}\n" for key, value in settings.items())
        (self.root / "config" / "workq").mkdir(parents=True, exist_ok=True)
        # A literal string of TOML, so that a path of Windows needs no escapes.
        words = ", ".join(f"'{word}'" for word in command)
        (self.root / "config" / "workq" / "settings.toml").write_text(
            f"[worker]\ncommand = [{words}]\n{lines}", encoding="utf-8")

    def work(self, mode, *options, **settings):
        self.agent(mode, **settings)
        return self.workq("worker", "--once", *(options or ("--worker", "w1")))

    def claim(self):
        [claim] = self.queue.load().claims.values()
        return claim

    def saved(self, claim, path="work.txt"):
        return self.queue.read_file(self.queue.fetch_branch(claim.branch, fresh=True), path)

    def test_an_agent_that_finishes(self):
        code, out, err = self.work("finish")
        self.assertEqual(code, 0, err)
        claim = self.claim()
        self.assertEqual((claim.state, claim.pr, claim.worker), ("submitted", 5, "w1"))
        [line] = out.splitlines()
        self.assertIn(f"{claim.task}: submitted as PR 5; the agent ran ", line)
        log = Path(line.rpartition("output: ")[2])
        self.assertTrue(log.is_file())
        self.assertIn(self.root / "state", log.parents)
        prompt = self.prompt_file.read_text(encoding="utf-8")
        for part in (claim.task, claim.attempt, claim.branch, "> One.", "Never start another"):
            self.assertIn(part, prompt)
        self.assertIn(f"Folder: {self.repo / '.workers' / 'w1' / 'attempts' / claim.attempt}",
                      prompt.replace(os.path.realpath(self.repo), str(self.repo)))

    def test_an_agent_that_fails_leaves_saved_work_and_a_paused_claim(self):
        code, out, err = self.work("fail")
        self.assertEqual(code, 1, err)
        claim = self.claim()
        self.assertEqual(claim.state, "paused")
        self.assertEqual(claim.reason, "the agent ended with status 2 without submitting")
        self.assertIn("paused, because the agent ended with status 2", out)
        self.assertEqual(self.saved(claim), "done\n")

    def test_an_agent_that_hangs_is_ended_when_its_time_is_up(self):
        with mock.patch.object(working, "MINUTE", 6.0):
            code, out, err = self.work("hang", minutes_per_task=1)
        self.assertEqual(code, 1, err)
        claim = self.claim()
        self.assertEqual((claim.state, claim.reason),
                         ("paused", "the agent used up its 1 minutes"))
        self.assertEqual(self.saved(claim), "done\n")

    def test_the_work_is_saved_while_the_agent_runs(self):
        with mock.patch.object(working, "MINUTE", 1.0), \
                mock.patch.object(working, "LOOK_EVERY", 0.2):
            code, out, err = self.work("waits-for-a-save", save_every=1, minutes_per_task=60)
        self.assertEqual(code, 0, err)
        self.assertIn("submitted as PR 6", out)

    def test_an_agent_that_loses_its_claim_changes_nothing(self):
        code, out, err = self.work("lose")
        self.assertEqual(code, 1, err)
        claim = self.claim()
        self.assertEqual((claim.state, claim.worker), ("claimed", "bob"))
        self.assertIn("another attempt has the task now", out)
        self.assertFalse(self.queue.has_branch(f"workq/{claim.task}/{claim.attempt}"))

    def test_the_claim_that_the_worker_holds_is_resumed(self):
        held = self.hold("One.", worker="w1", base=self.queue.fetch_branch("trunk"))
        code, _, err = self.work("finish")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.claim().attempt, held.attempt)

    def test_nothing_to_claim_starts_no_agent(self):
        self.hold("One.", worker="bob")
        code, out, err = self.work("finish")
        self.assertEqual((code, out), (3, ""), err)
        self.assertIn("nothing to claim", err)
        self.assertFalse(self.prompt_file.exists())

    def test_what_is_missing_is_said_before_a_task_is_taken(self):
        cases = [("give --once or --status", 2, ()), ("names no agent", 1, ("--once",))]
        for message, status, options in cases:
            with self.subTest(message=message):
                code, _, err = self.workq("worker", *options)
                self.assertEqual(code, status)
                self.assertIn(message, err)
        self.agent("finish")
        path = self.root / "config" / "workq" / "settings.toml"
        path.write_text("[worker]\ncommand = ['no-such-program-here']\n", encoding="utf-8")
        code, _, err = self.workq("worker", "--once")
        self.assertIn("cannot find the program", err)
        os.environ["WORKQ_ATTEMPT"] = "at-00000000"
        code, _, err = self.work("finish")
        self.assertEqual(code, 1)
        self.assertIn("does not start a worker", err)
        self.assertEqual(self.queue.load().claims, {})

    def test_an_id_is_picked_from_the_login_and_used_again(self):
        with mock.patch("workq.commands.worker.login", return_value="alice"):
            code, _, err = self.work("finish", "--once")
            self.assertEqual(code, 0, err)
            first = self.claim().worker
            self.assertRegex(first, r"^alice-[0-9a-f]{4}$")
            self.tasks("- [ ] One.", "- [ ] Two.")
            code, _, err = self.work("finish", "--once")
        self.assertEqual(code, 0, err)
        self.assertEqual({claim.worker for claim in self.queue.load().claims.values()}, {first})

    def test_two_that_run_at_once_get_different_ids(self):
        root = self.repo
        with working.worker_id(root, None, lambda: "alice", set) as first:
            with working.worker_id(root, None, lambda: "alice", set) as second:
                self.assertNotEqual(first, second)
                with self.assertRaisesRegex(working.CannotWork, "already running"):
                    with working.worker_id(root, first, None, None):
                        pass
        with working.worker_id(root, None, None, None) as again:
            self.assertIn(again, (first, second))

    def test_the_claim_is_renewed_between_saves(self):
        claim = self.hold("One.", worker="w1", base=self.queue.fetch_branch("trunk"))
        soon = (datetime.now(timezone.utc) + timedelta(minutes=5)).replace(microsecond=0)
        claim = self.write(claim, expires_at=soon)
        folder = starting.make_checkout(self.queue, self.repo, claim)
        with mock.patch.object(working, "CLAIM_EVERY", 0):
            working.Saver(folder, claim, 3600, note=self.fail)()
        self.assertGreater(self.claim().expires_at, soon + timedelta(minutes=30))
        self.assertFalse(self.queue.has_branch(claim.branch))

    def test_a_limit_ends_it_and_status_shows_the_run(self):
        code, _, err = self.work("finish", tasks_per_day=1)
        self.assertEqual(code, 0, err)
        self.tasks("- [ ] One.", "- [ ] Two.")
        code, out, err = self.work("finish", tasks_per_day=1)
        self.assertEqual((code, out), (3, ""), err)
        self.assertIn("tasks_per_day: 1 runs were started today", err)
        self.assertEqual(len(self.queue.load().claims), 1)
        code, out, err = self.workq("worker", "--status")
        self.assertEqual(code, 0, err)
        self.assertIn("runs today: 1 of 1", out)
        self.assertIn(f"{self.claim().task}  w1", out)

    def test_nothing_to_claim_is_not_counted(self):
        self.hold("One.", worker="bob")
        self.work("finish", tasks_per_day=1)
        _, out, _ = self.workq("worker", "--status")
        self.assertIn("runs today: 0 of 1", out)

    def test_the_command_in_the_prompt_runs_this_copy_of_workq(self):
        result = working.subprocess.run(f"{working.own_command()} --version", shell=True,
                                        cwd=self.root, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("workq", result.stdout)

    def test_a_save_waits_while_the_agents_git_is_at_work(self):
        claim = self.hold("One.", worker="w1", base=self.queue.fetch_branch("trunk"))
        folder = starting.make_checkout(self.queue, self.repo, claim)
        (folder / "work.txt").write_text("half\n", newline="\n")
        lock = Path(working.subprocess.run(
            ["git", "-C", str(folder), "rev-parse", "--git-path", "index.lock"],
            capture_output=True, encoding="utf-8").stdout.strip())
        lock = lock if lock.is_absolute() else folder / lock
        lock.touch()
        saver = working.Saver(folder, claim, 0, note=self.fail)
        self.assertFalse(saver.save())
        self.assertFalse(self.queue.has_branch(claim.branch))
        lock.unlink()
        self.assertTrue(saver.save())
        self.assertEqual(self.saved(claim), "half\n")


if __name__ == "__main__":
    unittest.main()
