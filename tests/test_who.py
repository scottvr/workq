"""`workq who`, against a local bare repo and a stand-in for `gh`."""
import contextlib
import io
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from tests.test_choosing import BASE
from workq import cli
from workq.claims import MAINTAINER
from workq.github import PullRequests
from workq.who import who_is_here

NOW = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)

# Answers `gh pr list` and the question for logins from gh.json beside it, and logs its arguments.
# It knows the author of a commit by the email address in it, as GitHub does. With no gh.json it is
# logged out.
FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, re, subprocess, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
if not (here / "gh.json").exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
state = json.loads((here / "gh.json").read_text())
if args[:2] == ["pr", "list"]:
    options = dict(zip(args[2::2], args[3::2]))
    print(json.dumps([{{name: pull[name] for name in options["--json"].split(",")}}
                      for pull in state["pulls"]]))
elif args[:2] == ["api", "graphql"]:
    if state.get("no_logins"):
        sys.exit("gh: something went wrong")
    query = next(arg for arg in args if arg.startswith("query="))
    found = {{}}
    for commit in re.findall(r'object\\(oid: "(\\w+)"\\)', query):
        email = subprocess.run(["git", "-C", str(here.parent / "remote.git"), "log", "-1",
                                "--format=%ae", commit], check=True, capture_output=True,
                               text=True).stdout.strip()
        login = state["users"].get(email)
        found["commit_" + commit] = {{"author": {{"user": login and {{"login": login}}}}}}
    for number in re.findall(r"pullRequest\\(number: (\\d+)\\)", query):
        author = next(pull["author"] for pull in state["pulls"] if pull["number"] == int(number))
        found["pr_" + number] = {{"author": author and {{"login": author}}}}
    print(json.dumps({{"data": {{"repository": found}}}}))
else:
    sys.exit("unexpected gh call: " + repr(args))
"""


class WhoTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)
        self.github()
        self.tasks("- [ ] One.", "- [ ] Two.", "- [ ] Three.")

    def github(self, *pulls, users=None, **more):
        """Set the pull requests on GitHub, each as (number, branch, state, author), and the login
        for each email address."""
        (self.bin / "gh.json").write_text(json.dumps({
            "pulls": [{"number": number, "headRefName": branch, "state": state.upper(),
                       "mergedAt": "2026-01-10T11:00:00Z" if state == "merged" else None,
                       "isCrossRepository": False, "author": author}
                      for number, branch, state, author in pulls],
            "users": users or {}, **more}))

    @contextlib.contextmanager
    def by(self, name, ago, email=None):
        """Change the queue as somebody with this Git identity, so many minutes before NOW."""
        when = NOW - timedelta(minutes=ago)
        with mock.patch.dict(os.environ, {
                "GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email or f"{name}@example.invalid",
                "GIT_AUTHOR_DATE": when.isoformat(), "GIT_COMMITTER_DATE": when.isoformat()}):
            yield when

    def claim(self, worker, text, ago, name=None, email=None):
        with self.by(name or worker, ago, email) as when:
            return self.queue.claim(self.queue.load(), ["Work"], text, BASE, worker, now=when,
                                    target="trunk")

    def submit(self, claim, pr, ago, name=None):
        with self.by(name or claim.worker, ago):
            return self.queue.submit(claim.task, claim.attempt, pr)

    def look(self, **options):
        return who_is_here(self.queue, PullRequests(self.repo), now=NOW, **options)

    def facts(self, **options):
        return [(person.worker, person.last.kind) for person in self.look(**options).people]

    def who(self, *args):
        """Run the command as if it were NOW."""
        with mock.patch("workq.who.datetime", wraps=datetime) as clock:
            clock.now.return_value = NOW
            return self.workq("who", *args)


class ListTest(WhoTest):
    def test_everyone_is_listed_latest_first_with_login_last_change_and_time(self):
        one = self.claim("alice-1", "One.", 50)
        two = self.claim("bob-1", "Two.", 40)
        self.submit(one, 11, 30)
        self.github((11, one.branch, "open", "alice"), users={"bob-1@example.invalid": "bob"})
        code, out, err = self.who()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines(), [
            f"alice-1 (GitHub login alice): submitted {one.task} as PR 11, 30m ago",
            f"  waiting for review, PR 11: {one.task} One.",
            f"bob-1 (GitHub login bob): claimed {two.task}, 40m ago",
            f"  working on it: {two.task} Two."])
        self.assertEqual(self.facts(reverse=True),
                         [("bob-1", "claimed"), ("alice-1", "submitted")])
        _, out, _ = self.who("--reverse")
        self.assertTrue(out.startswith("bob-1 "))

    def test_only_recent_changes_count_unless_a_task_is_still_held(self):
        old = self.claim("old-1", "One.", 60 * 30)
        with self.by("old-1", 60 * 25):
            self.queue.release(old.task, old.attempt, "No time.")
        waiting = self.claim("waiting-1", "Two.", 60 * 50)
        self.submit(waiting, 12, 60 * 49)
        self.github((12, waiting.branch, "open", "w"))
        self.assertEqual(self.facts(), [("waiting-1", "submitted")])
        self.assertEqual(self.facts(recent=timedelta(hours=26)),
                         [("old-1", "released"), ("waiting-1", "submitted")])
        _, out, _ = self.who("--hours", "26")
        self.assertIn("old-1", out)

    def test_nobody(self):
        code, out, err = self.who()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "nobody changed the queue in the last 24 hours, and no worker holds "
                              "a task\n")

    def test_a_maintainer_is_not_taken_for_the_worker(self):
        one = self.claim("alice-1", "One.", 50)
        self.submit(one, 11, 40)
        with self.by("lead", 30) as when:
            self.queue.revise(11, "Add a test.", now=when)
        self.github((11, one.branch, "open", "alice"), users={"lead@example.invalid": "boss"})
        _, out, _ = self.who()
        self.assertEqual(out.splitlines()[:2], [
            f"lead (GitHub login boss, not as a worker): requested changes to PR 11 ({one.task}), "
            "30m ago",
            f"alice-1 (GitHub login alice): submitted {one.task} as PR 11, 40m ago"])

        with self.by("lead", 20):
            self.queue.reject(one.task, one.attempt, 11, "No.")
        self.assertEqual(self.facts(), [(None, "rejected"), ("alice-1", "submitted")])

    def test_whoever_stopped_a_running_attempt_is_told_by_the_commit(self):
        one = self.claim("alice-1", "One.", 50)
        two = self.claim("bob-1", "Two.", 45)
        with self.by("lead", 40):
            self.queue.pause(one.task, MAINTAINER, "Wait.")
        with self.by("bob-1", 30):
            self.queue.pause(two.task, two.attempt, "Too hard.")
        self.assertEqual(self.facts(), [("bob-1", "paused"), (None, "paused"),
                                        ("alice-1", "claimed")])
        with self.by("bob-1", 20):  # no worker holds a paused task, so this is a maintainer
            self.queue.release(two.task, MAINTAINER, "Try again.")
        self.assertEqual(self.facts()[:2], [(None, "released"), ("bob-1", "paused")])

    def test_a_change_of_the_config_file_is_told_by_its_message(self):
        with self.by("lead", 5):
            self.queue.write_config(self.queue.load(), {"target": "sprint/x"}, "Open sprint/x")
        self.push("sprint/x", "TASKS.md", "- [ ] One.\n")
        _, out, _ = self.who()
        self.assertEqual(out, "lead (GitHub login unknown, not as a worker): Open sprint/x, "
                              "5m ago\n")

    def test_a_claim_that_also_ends_a_hold_is_only_a_claim(self):
        self.config(json.dumps({"target": "trunk", "holds": [1]}))
        with self.by("alice-1", 5) as when:
            self.queue.claim(self.queue.load(), ["Work"], "One.", BASE, "alice-1", now=when,
                             change_config=lambda config: {"target": "trunk"})
        changes = self.queue.changes(self.queue.load())
        self.assertEqual(changes[-1].commit, changes[-2].commit)
        people = self.look().people
        self.assertEqual([person.name for person in people if person.worker is None], ["test"])
        self.assertEqual([person.last.kind for person in people if person.worker], ["claimed"])

    def test_one_login_without_a_worker_id_is_listed_once(self):
        for ago, email in ((9, "a@example.invalid"), (5, "b@example.invalid")):
            with self.by("lead", ago, email):
                self.queue.write_config(self.queue.load(), {"target": "trunk", "x": ago}, str(ago))
        self.assertEqual(len(self.look().people), 2)
        self.github(users={"a@example.invalid": "boss", "b@example.invalid": "boss"})
        [person] = self.look().people
        self.assertEqual((person.login, person.last.message), ("boss", "5"))

    def test_the_login_comes_from_the_private_address_if_github_cannot_tell(self):
        self.claim("alice-1", "One.", 5, email="123+ally@users.noreply.github.com")
        self.assertEqual(self.look().people[0].login, "ally")
        self.github(no_logins=True)
        code, out, err = self.who()
        self.assertEqual(code, 1)
        self.assertIn("alice-1 (GitHub login ally): claimed", out)
        self.assertIn("something went wrong", err)

    def test_an_unreadable_version_of_a_record_is_passed_over(self):
        one = self.claim("alice-1", "One.", 50)
        self.push("work-queue", f".workq/claims/{one.task}.json", "broken")
        with self.by("alice-1", 5):
            self.push("work-queue", f".workq/claims/{one.task}.json", one.to_json())
        self.assertEqual([worker for worker, _ in self.facts()], ["alice-1"])

    def test_control_characters_are_shown(self):
        self.claim("alice\x1b[2J", "One.", 5, name="alice")
        _, out, _ = self.who()
        self.assertNotIn("\x1b", out)
        self.assertIn("alice\\x1b[2J", out)


class HoldsTest(WhoTest):
    def held(self):
        return {person.worker: [(held.state, held.claim.task) for held in person.holds]
                for person in self.look().people if person.worker}

    def test_review_changes_requested_and_answered(self):
        one = self.claim("alice-1", "One.", 50)
        self.assertEqual(self.held(), {"alice-1": [("working", one.task)]})
        self.submit(one, 11, 40)
        self.github((11, one.branch, "open", "alice"))
        self.assertEqual(self.held(), {"alice-1": [("awaiting review", one.task)]})
        with self.by("lead", 30) as when:
            revise = self.queue.revise(11, "Add a test.", now=when).revise
        self.assertEqual(self.held(), {"alice-1": [("changes requested", one.task)]})
        _, out, _ = self.who()
        self.assertIn(f"  changes requested, PR 11: {one.task} One.", out)
        with self.by("alice-1", 20):
            self.queue.answer_revision(one.task, one.attempt, 11, revision_id=revise.id)
        self.assertEqual(self.held(), {"alice-1": [("awaiting review", one.task)]})
        self.assertEqual(self.facts()[0], ("alice-1", "answered"))

    def test_a_running_attempt_comes_before_those_in_review(self):
        one = self.claim("alice-1", "One.", 50)
        self.submit(one, 11, 40)
        two = self.claim("alice-1", "Two.", 30)
        self.github((11, one.branch, "open", "alice"))
        self.assertEqual(self.held(), {"alice-1": [("working", two.task),
                                                   ("awaiting review", one.task)]})

    def test_an_expired_claim_says_so(self):
        self.claim("alice-1", "One.", 90)
        _, out, _ = self.who()
        self.assertIn("  working on it, but the claim expired 30m ago: ", out)

    def test_a_merged_result_is_no_longer_held_and_a_closed_one_says_so(self):
        one, two = self.claim("alice-1", "One.", 50), self.claim("bob-1", "Two.", 45)
        self.submit(one, 11, 40)
        self.submit(two, 12, 35)
        self.github((11, one.branch, "merged", "alice"), (12, two.branch, "closed", "bob"))
        self.assertEqual(self.held(), {"alice-1": [], "bob-1": [("awaiting review", two.task)]})
        _, out, _ = self.who()
        self.assertIn("  waiting for review, PR 12, which was closed without merging: ", out)

    def test_without_github_a_checked_box_says_what_is_finished(self):
        one, two = self.claim("alice-1", "One.", 50), self.claim("bob-1", "Two.", 45)
        self.submit(one, 11, 40)
        self.submit(two, 12, 35)
        # The sprint has finished the first, and has not been delivered.
        self.tasks(f"- [x] One. <!-- workq:{one.task} -->", "- [ ] Two.", branch="sprint/x")
        self.config(json.dumps({"target": "sprint/x"}))
        (self.bin / "gh.json").unlink()
        code, out, err = self.who()
        self.assertEqual(code, 1)
        self.assertIn("gh auth login", err)
        self.assertIn(f"alice-1 (GitHub login unknown): submitted {one.task} as PR 11", out)
        self.assertEqual(self.held(), {"alice-1": [], "bob-1": [("awaiting review", two.task)]})


class CommandTest(WhoTest):
    def test_json_has_the_same_facts_and_nothing_changes(self):
        one = self.claim("alice-1", "One.", 50)
        self.submit(one, 11, 40)
        with self.by("lead", 30) as when:
            self.queue.revise(11, "Add a test.", now=when)
        self.github((11, one.branch, "open", "alice"))
        before = (git(self.remote, "for-each-ref"), git(self.repo, "status", "--porcelain"),
                  git(self.repo, "rev-parse", "HEAD"))
        code, out, err = self.who("--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual((data["checked_at"], data["since"], data["github_error"]),
                         ("2026-01-10T12:00:00Z", "2026-01-09T12:00:00Z", None))
        lead, alice = data["people"]
        self.assertEqual((lead["worker"], lead["login"], lead["name"], lead["last"]["event"]),
                         (None, None, "lead", "changes-requested"))
        self.assertEqual(alice, {
            "worker": "alice-1", "login": "alice", "name": "alice-1",
            "last": {"event": "submitted", "at": "2026-01-10T11:20:00Z", "task": one.task,
                     "pr": 11, "message": f"Submit {one.task} as PR 11 ({one.attempt})"},
            "holds": [{"state": "changes requested", "task": one.task, "heading": ["Work"],
                       "text": "One.", "attempt": one.attempt, "target": "trunk", "pr": 11,
                       "expires_at": "2026-01-10T12:10:00Z", "expired": False,
                       "pr_closed": False, "changes_requested": "Add a test."}]})
        self.assertNotIn("example.invalid", out)
        self.assertEqual(before, (git(self.remote, "for-each-ref"),
                                  git(self.repo, "status", "--porcelain"),
                                  git(self.repo, "rev-parse", "HEAD")))
        self.assertEqual([call[:2] for call in self.gh_calls()],
                         [["pr", "list"], ["api", "graphql"]])

    def test_a_bad_number_of_hours_is_refused(self):
        for value in ("0", "-1", "x"):
            with self.subTest(value), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit):
                cli.main(["who", "--hours", value])


if __name__ == "__main__":
    unittest.main()
