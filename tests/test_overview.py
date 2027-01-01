"""`workq overview`, against a local bare repo and a stand-in for `gh`."""
import json
import sys
import unittest
from datetime import datetime, timezone

from tests import test_choosing
from tests.repos import link_program
from tests.test_choosing import BASE
from workq.table import display_width

# Answers from gh.json beside it and logs its arguments. With no gh.json it is logged out. It knows
# nothing of who may write, as for somebody who can only read the repo.
FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
if not (here / "gh.json").exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
state = json.loads((here / "gh.json").read_text())
if args[:2] in (["pr", "list"], ["issue", "list"]):
    options = dict(zip(args[2::2], args[3::2]))
    found = state["pulls" if args[0] == "pr" else "issues"]
    if options.get("--state") == "open":
        found = [item for item in found if item.get("state", "OPEN") == "OPEN"]
    if "--head" in options:
        found = [item for item in found if item["headRefName"] == options["--head"]]
    print(json.dumps([{{name: item[name] for name in options["--json"].split(",")}}
                      for item in found]))
elif args[0] == "api" and args[1].endswith("{{repo}}"):
    print(json.dumps({{"has_issues": True}}))
else:
    sys.exit("unexpected gh call: " + repr(args))
"""


class OverviewTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)
        self.github()
        self.tasks("- [ ] One.", "- [ ] Two.", "- [ ] Three.", "- [ ] Four.")

    def github(self, *pulls, issues=()):
        """Set the pull requests, each as (number, branch, state, check results), and issues."""
        (self.bin / "gh.json").write_text(json.dumps({
            "pulls": [{"number": number, "headRefName": branch, "state": state,
                       "mergedAt": None, "isCrossRepository": False, "baseRefName": "trunk",
                       "statusCheckRollup": [{"name": "tests", "conclusion": result}
                                             for result in checks]}
                      for number, branch, state, checks in pulls],
            "issues": [{"number": number, "title": title, "author": {"login": "carla"},
                        "body": "Do it.\n\n<!-- workq-idea 0123456789ab -->"}
                       for number, title in issues]}))

    def submitted(self, text, worker, pr):
        claim = self.queue.claim(self.queue.load(), ["Work"], text, BASE, worker, target="trunk")
        return self.queue.submit(claim.task, claim.attempt, pr)

    def overview(self, *args):
        status, out, err = self.workq("overview", *args)
        self.assertEqual(status, 0, err)
        return out

    def test_nothing_to_show_takes_one_line_for_each_empty_part(self):
        out = self.overview()
        self.assertIn("Waiting for a lead: nothing\n\nAt work: nobody\n\n", out)
        self.assertIn("No sprint is open; new work goes to trunk\n  4 available\n", out)
        self.assertIn("Latest: nothing in the last 24 hours", out)

    def test_the_four_parts_come_in_order_with_the_next_steps(self):
        one = self.submitted("One.", "ann", 7)
        two = self.submitted("Two.", "bob", 8)
        self.queue.revise(8, "Shorten it.")
        three = self.queue.claim(self.queue.load(), ["Work"], "Three.", BASE, "cat",
                                 target="trunk")
        four = self.queue.claim(self.queue.load(), ["Work"], "Four.", BASE, "dan", target="trunk")
        self.queue.pause(four.task, four.attempt, "Stuck.")
        self.github((7, one.branch, "OPEN", ["SUCCESS"]), (8, two.branch, "OPEN", ["FAILURE"]),
                    issues=[(9, "A better idea")])
        before = self.tip()
        out = self.overview()
        self.assertEqual(self.tip(), before)
        lead, work, sprint, latest = out.split("\n\n")
        self.assertIn("checks passed: One.  > workq review 7", lead)
        self.assertIn(f"> workq release {four.task} --maintainer --reason WHY", lead)
        self.assertIn("idea by carla: A better idea  > workq propose --show 9", lead)
        self.assertNotIn("review 8", lead)  # it waits for its worker
        self.assertIn("bob: changes requested to PR 8 for under a minute: Two.", work)
        self.assertIn("cat: working for under a minute: Three.", work)
        self.assertNotIn("dan", work)
        self.assertIn("No sprint is open", sprint)
        self.assertTrue(latest.startswith("Latest\n  under a minute ago: "), latest)
        self.assertIn("paused", latest.splitlines()[1])

        data = json.loads(self.overview("--json"))
        self.assertEqual([item["kind"] for item in data["waiting_for_lead"]],
                         ["review", "paused", "proposal"])
        self.assertEqual(data["waiting_for_lead"][0]["checks"], "passed")
        self.assertEqual([item["worker"] for item in data["working"]], ["bob", "cat"])
        self.assertEqual(data["events"][-1]["worker"], "ann")
        self.assertEqual((data["missing"], data["github_error"]), ([], None))
        self.assertIn(three.task, out + json.dumps(data))

    def test_lines_name_tasks_by_their_text_and_say_what_is_on_offer(self):
        one = self.submitted("One.", "ann", 7)
        two = self.submitted("Two.", "bob", 8)
        self.queue.revise(8, "Shorten it.", now=datetime(2020, 1, 1, tzinfo=timezone.utc))
        self.push("trunk", ".workq/settings.toml", "[takeover]\ntakeover_after = 24\n")
        self.github((7, one.branch, "MERGED", []), (8, two.branch, "OPEN", []),
                    (9, "ci/all-tests", "MERGED", []))
        state = json.loads((self.bin / "gh.json").read_text())
        for pull in state["pulls"]:
            if pull["state"] == "MERGED":
                pull["mergedAt"] = datetime.now(timezone.utc).isoformat()
        (self.bin / "gh.json").write_text(json.dumps(state))
        out = self.overview()
        self.assertIn("bob: changes requested to PR 8", out)
        self.assertRegex(out, r"for [^:]+, on offer: Two\.")
        self.assertIn("PR 7 was merged: One.", out)
        self.assertIn("PR 9 was merged (ci/all-tests)", out)
        data = json.loads(self.overview("--json"))
        self.assertEqual(data["working"][0]["on_offer_since"][:4], "2020")
        claimed = [event for event in data["events"] if event["event"] == "claimed"]
        self.assertEqual({(event["task"], event["text"]) for event in claimed},
                         {(one.task, "One."), (two.task, "Two.")})
        self.github()
        self.assertIn("bob submitted PR 8: Two.", self.overview())

    def test_long_parts_are_cut_and_say_how_many_more(self):
        texts = [f"Task number {n}, with a description that goes on well past what one line "
                 "of a terminal can hold." for n in range(9)]
        self.tasks(*(f"- [ ] {text}" for text in texts))
        pulls = []
        for number, text in enumerate(texts[:7], start=1):
            claim = self.submitted(text, f"worker-{number}", number)
            pulls.append((number, claim.branch, "OPEN", []))
        for number, text in enumerate(texts[7:]):
            self.queue.claim(self.queue.load(), ["Work"], text, BASE, f"busy-{number}",
                             target="trunk")
        self.github(*pulls, issues=[(20 + n, "An idea " * 20) for n in range(3)])
        lines = self.overview().splitlines()
        self.assertLessEqual(len(lines), 23, lines)
        self.assertLessEqual(max(map(display_width, lines)), 80)
        self.assertIn("  and 5 more: workq status, workq propose", lines)
        self.assertTrue(any(line.endswith("more: workq overview --json") for line in lines))
        data = json.loads(self.overview("--json"))
        self.assertEqual(len(data["waiting_for_lead"]), 10)
        self.assertIn("goes on well past", data["working"][0]["text"])

    def test_without_github_it_shows_what_the_queue_knows(self):
        self.submitted("One.", "ann", 7)
        (self.bin / "gh.json").unlink()
        status, out, err = self.workq("overview")
        self.assertEqual(status, 1)
        self.assertIn("missing: which pull requests are merged", out)
        self.assertIn("checks unknown: One.  > workq review 7", out)
        self.assertIn("ann submitted", out)
        self.assertIn("gh auth login", err)


if __name__ == "__main__":
    unittest.main()
