"""What a command says when a push fails, against a remote that refuses it and a stand-in for `gh`.
"""
import json
import sys
import unittest
from unittest import mock

from tests import test_submitting
from tests.repos import link_program, link_script
from tests.test_choosing import BASE
from workq import claims
from workq.claims import GitError, LostRace

# Answers questions about access from access.json beside it, where a missing answer is a failure,
# and logs them. It passes anything else on to the stand-in for submitting.
FAKE_GH = f"""#!{sys.executable} -IS
import json, os, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
if args[0] != "api":
    os.execv(here / "gh-pulls", [str(here / "gh-pulls"), *args])
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
answers = json.loads((here / "access.json").read_text())
if args[1] not in answers:
    sys.exit("gh: Not Found (HTTP 404)")
print(json.dumps(answers[args[1]]))
"""

# Refuses every push with the words in refusal.txt, if there is one.
REFUSING_HOOK = """#!/bin/sh
[ ! -e ../refusal.txt ] || { cat ../refusal.txt >&2; exit 1; }
"""

REPO, USER = "repos/{owner}/{repo}", "user"
INVITATIONS = "user/repository_invitations?per_page=100"
PAGE = "https://github.com/lead/project"
DENIED = "ERROR: Permission to lead/project.git denied to alice."
NOT_GRANTED = "remote: Write access to repository not granted."
FORBIDDEN = f"fatal: unable to access '{PAGE}.git/': The requested URL returned error: 403"
PROTECTED = "error: GH006: Protected branch update failed for refs/heads/work-queue."
NETWORK = f"fatal: unable to access '{PAGE}.git/': Could not resolve host: github.com"


def invitation(repo="Lead/Project", permissions="write", expired=False):
    return {"repository": {"full_name": repo}, "permissions": permissions, "expired": expired,
            "html_url": f"https://github.com/{repo}/invitations"}


class AccessTest(test_submitting.SubmittingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh-pulls", test_submitting.FAKE_GH)
        link_program(self.bin / "gh", FAKE_GH)
        hook = self.remote / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        link_script(hook, REFUSING_HOOK)
        self.access()

    def access(self, *invitations, push=False, login="alice", without=()):
        answers = {REPO: {"full_name": "lead/project", "html_url": PAGE,
                          "permissions": {"admin": False, "push": push}},
                   USER: {"login": login}, INVITATIONS: invitations}
        (self.bin / "access.json").write_text(json.dumps(
            {name: answer for name, answer in answers.items() if name not in without}))

    def refuse(self, words):
        (self.root / "refusal.txt").write_text(words + "\n")

    def asked(self):
        return [call[1] for call in self.gh_calls() if call[0] == "api"]

    def fail_to_claim(self, words):
        """Claim with a push refused in these words, and return what the command says."""
        self.tasks("- [ ] One.")
        self.refuse(words)
        before = self.tip()
        code, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((code, out, self.tip()), (1, "", before))
        return err

    def assert_explained(self, err, name="alice"):
        self.assertIn(f"{name} does not have write access to lead/project", err)
        self.assertIn("need write access, but not admin access", err)
        self.assertNotIn("git push failed", err)

    def assert_kept(self, err, words):
        self.assertIn("git push failed", err)
        self.assertIn(words, err)
        self.assertNotIn("write access,", err)

    def test_missing_write_access_is_explained_however_git_puts_it(self):
        for words in (DENIED, NOT_GRANTED, FORBIDDEN):
            with self.subTest(words):
                err = self.fail_to_claim(words)
                self.assert_explained(err)
                self.assertIn("`gh` is logged in as alice.", err)
                self.assertIn(f"might be waiting to be accepted: look at {PAGE}/invitations", err)

    def test_submitting_explains_it_too(self):
        self.start()
        self.refuse(DENIED)
        code, out, err = self.submit()
        self.assertEqual((code, out), (1, ""))
        self.assert_explained(err)
        self.assertEqual((self.created(), self.record().state), (0, "claimed"))

    def test_creating_a_branch_explains_it_too(self):
        self.tasks("- [ ] One.")
        commit = self.queue.fetch_branch("trunk")
        self.refuse(DENIED)
        with self.assertRaisesRegex(GitError, "alice does not have write access"):
            self.queue.push_branch(commit, "new")

    def test_a_pending_invitation_is_named(self):
        self.access(invitation("other/project"), invitation())
        err = self.fail_to_claim(DENIED)
        self.assert_explained(err)
        self.assertIn("An invitation is waiting for alice: accept it at "
                      "https://github.com/Lead/Project/invitations", err)

    def test_an_invitation_that_would_not_help_is_not_offered(self):
        self.access(invitation("other/project"), invitation(expired=True),
                    invitation(permissions="read"))
        err = self.fail_to_claim(DENIED)
        self.assertNotIn("is waiting for", err)
        self.assertIn("ask the project's lead for write access", err)

    def test_git_may_push_with_another_login_than_gh(self):
        self.access(push=True, login="work-alice")
        err = self.fail_to_claim(DENIED)
        self.assert_explained(err)
        self.assertIn("`gh` is logged in as work-alice, but Git pushed as alice", err)
        self.assertIn("gh auth setup-git", err)

    def test_what_github_does_not_answer_is_left_out(self):
        self.access(without=(REPO, USER, INVITATIONS))
        err = self.fail_to_claim(DENIED)
        self.assert_explained(err)
        self.assertIn("gh auth status", err)
        self.assertIn("might be waiting to be accepted", err)
        # These words alone do not show that access is what is missing.
        self.assert_kept(self.fail_to_claim(FORBIDDEN), FORBIDDEN)

    def test_a_refusal_despite_write_access_keeps_its_message(self):
        self.access(push=True)
        archived = "remote: This repository was archived so it is read-only.\n" + FORBIDDEN
        for words in (archived, "ERROR: Permission to lead/project.git denied to deploy key"):
            with self.subTest(words):
                self.assert_kept(self.fail_to_claim(words), words.splitlines()[0])

    def test_a_protected_branch_and_a_network_failure_keep_their_messages(self):
        # Even if the login of `gh` has no write access, because Git can use another.
        for words in (PROTECTED, NETWORK):
            with self.subTest(words):
                self.assert_kept(self.fail_to_claim(words), words)
        self.assertEqual(self.asked(), [])

    def test_these_refusals_are_immediate(self):
        for words in (DENIED, PROTECTED, NETWORK):
            with self.subTest(words), mock.patch.object(claims.time, "sleep") as sleep:
                self.fail_to_claim(words)
                sleep.assert_not_called()

    def test_a_lost_race_keeps_its_message(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        snapshot = self.queue.load()
        self.hold("Two.")
        self.refuse(DENIED)
        with self.assertRaisesRegex(LostRace, "the queue changed before"):
            self.queue.claim(snapshot, ["Work"], "One.", BASE, "alice")
        self.assertEqual(self.asked(), [])

    def test_nothing_is_asked_when_pushes_work(self):
        self.start()
        self.assertEqual(self.submit()[0], 0)
        self.assertEqual(self.workq("claim", "--worker", "alice")[0], 0)
        self.assertEqual(self.asked(), [])


if __name__ == "__main__":
    unittest.main()
