"""`scripts/release.py`, with a local bare repo as the remote and a stand-in for `gh`."""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from tests.repos import clone, commit_file, git, init_bare, link_program

ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("release_script", ROOT / "scripts" / "release.py")
script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)

# Keeps its state in gh.json beside it.
FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
from urllib.parse import parse_qs, urlparse
path = pathlib.Path(__file__).parent / "gh.json"
state = json.loads(path.read_text())
args = sys.argv[1:]
def value(name):
    return args[args.index(name) + 1]
if args[:2] == ["pr", "list"]:
    print(json.dumps([{{**pull, "isCrossRepository": False}} for pull in state["pulls"]
                      if pull["head"] == value("--head")]))
elif args[:2] == ["pr", "create"]:
    state["pulls"].append({{"number": len(state["pulls"]) + 1, "state": "OPEN",
                            "head": value("--head"), "baseRefName": value("--base"),
                            "body": sys.stdin.read()}})
    print("https://github.com/o/r/pull/%d" % len(state["pulls"]))
elif args[:2] == ["release", "view"]:
    release = state["releases"].get(args[2])
    if not release:
        sys.exit("release not found")
    print("https://github.com/o/r/releases/tag/" + args[2])
    print("false")
elif args[:2] == ["release", "create"]:
    if state.pop("fail_release", False):
        path.write_text(json.dumps(state))
        sys.exit("HTTP 502")
    state["releases"][args[2]] = {{"title": value("--title"), "notes": sys.stdin.read()}}
    print("https://github.com/o/r/releases/tag/" + args[2])
elif args[0] == "api" and "/runs?" in args[1]:
    commit = parse_qs(urlparse(args[1]).query)["head_sha"][0]
    run = state["runs"].get(commit)
    print(json.dumps({{"workflow_runs": [
        {{"id": 7, "head_sha": commit, "status": run[0], "conclusion": run[1],
          "html_url": "https://github.com/o/r/actions/runs/7"}}] if run else []}}))
elif args[0] == "api":
    print(json.dumps({{"full_name": "o/r", "html_url": "https://github.com/o/r"}}))
else:
    sys.exit("unexpected: " + " ".join(args))
path.write_text(json.dumps(state))
"""

CHANGELOG = """# Changelog

## Unreleased

See [changelog/](changelog/).

## 0.3.0

Older.
"""
ENTRY = ("What you have to do: nothing\n\nWhat is new:\n\n- **One:** see [the page](docs/page.md), "
         "[above](#030), [main](https://github.com/o/r/blob/main/docs/page.md#part), "
         "[elsewhere](https://example.invalid/x) and `[code](nowhere)`.\n\n"
         "Claim format: unchanged.\n")


class ReleaseScriptTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        link_program(self.bin / "gh", FAKE_GH)
        self.save({"pulls": [], "releases": {}, "runs": {}})
        patched = unittest.mock.patch.dict(
            "os.environ", {"PATH": f"{self.bin}{script.os.pathsep}{script.os.environ['PATH']}"})
        patched.start()
        self.addCleanup(patched.stop)
        self.remote = self.root / "remote.git"
        init_bare(self.remote, "--initial-branch=main")
        git(self.remote, "config", "user.name", "remote")  # merge_release commits in it
        git(self.remote, "config", "user.email", "remote@example.invalid")
        for path, text in (("workq/__init__.py", '__version__ = "0.3.0"\n'),
                           ("CHANGELOG.md", CHANGELOG), ("docs/page.md", "Page.\n"),
                           ("changelog/README.md", "Not an entry.\n"),
                           ("changelog/wq-00000001.md", ENTRY)):
            commit_file(self.remote, "main", path, text)
        commit_file(self.remote, "work-queue", ".workq/config.json", '{"target": "main"}\n')
        self.clone = self.root / "lead"
        clone(self.remote, self.clone)

    def save(self, state):
        (self.bin / "gh.json").write_text(json.dumps(state))

    def state(self):
        return json.loads((self.bin / "gh.json").read_text())

    def change(self, **changes):
        self.save({**self.state(), **changes})

    def run_script(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = script.main(list(args), root=self.clone)
        self.assertEqual(result, code, out.getvalue() + err.getvalue())
        return out.getvalue() + err.getvalue()

    def refs(self):
        return git(self.remote, "for-each-ref", "--format=%(refname) %(objectname)")

    def show(self, revision):
        return git(self.remote, "show", revision)

    def merge_release(self, branch="main"):
        """Squash the release's branch into `branch`, as a lead does on GitHub."""
        commit = git(self.remote, "commit-tree", "release/0.4.0^{tree}", "-p", branch, "-m",
                     "Release 0.4.0 (#1)")
        git(self.remote, "update-ref", f"refs/heads/{branch}", commit)
        pulls = self.state()["pulls"]
        pulls[0]["state"] = "MERGED"
        self.change(pulls=pulls)
        return commit

    def test_status_says_the_next_step_and_changes_nothing(self):
        before = self.refs(), self.state()
        out = self.run_script("0.4.0")
        self.assertIn("main has 0.3.0 and 1 changelog entries", out)
        self.assertIn("release.py 0.4.0 --prepare", out)
        self.assertEqual((self.refs(), self.state()), before)

    def test_prepare_makes_the_pull_request_once(self):
        self.run_script("0.4.0", "--prepare", "--date", "2027-01-02", "--summary", "It is new.")
        self.assertEqual(self.show("release/0.4.0:workq/__init__.py"), '__version__ = "0.4.0"')
        text = self.show("release/0.4.0:CHANGELOG.md")
        self.assertIn("## 0.4.0\n\nReleased on 2027-01-02. It is new.\n", text)
        self.assertEqual(git(self.remote, "ls-tree", "--name-only", "release/0.4.0", "changelog/"),
                         "changelog/README.md")
        pull, = self.state()["pulls"]
        self.assertEqual((pull["head"], pull["baseRefName"]), ("release/0.4.0", "main"))
        self.assertIn("already", self.run_script("0.4.0", "--prepare"))
        self.assertIn("PR 1 prepares 0.4.0", self.run_script("0.4.0"))
        self.assertEqual(len(self.state()["pulls"]), 1)

    def test_prepare_goes_on_after_the_branch_was_pushed(self):
        self.run_script("0.4.0", "--prepare")
        head = git(self.remote, "rev-parse", "release/0.4.0")
        self.change(pulls=[])
        self.run_script("0.4.0", "--prepare")
        self.assertEqual(git(self.remote, "rev-parse", "release/0.4.0"), head)
        self.assertEqual(len(self.state()["pulls"]), 1)
        self.change(pulls=[])
        commit_file(self.remote, "main", "changelog/wq-00000002.md", ENTRY)
        self.assertIn("delete it", self.run_script("0.4.0", "--prepare", code=1))
        self.assertEqual(self.state()["pulls"], [])

    def test_prepare_refuses_without_changing_anything(self):
        self.assertIn("not newer", self.run_script("0.2.0", "--prepare", code=1))
        self.assertIn("not a version", self.run_script("v0.4", "--prepare", code=1))
        commit_file(self.remote, "main", "changelog/wq-00000001.md", None)
        self.assertIn("nothing to release", self.run_script("0.4.0", "--prepare", code=1))
        self.assertNotIn("release/", self.refs())
        self.assertEqual(self.state()["pulls"], [])

    def test_publish_refuses_until_the_release_is_on_the_default_branch(self):
        self.assertIn("does not have 0.4.0", self.run_script("0.4.0", "--publish", code=1))
        self.run_script("0.4.0", "--prepare")
        self.assertIn("does not have 0.4.0", self.run_script("0.4.0", "--publish", code=1))
        self.assertNotIn("refs/tags", self.refs())

    def test_publish_needs_the_tests_of_that_very_commit(self):
        self.run_script("0.4.0", "--prepare")
        commit = self.merge_release()
        later = commit_file(self.remote, "main", "docs/page.md", "Changed.\n")
        for run, said in ((None, "no run"), (["in_progress", None], "still running"),
                          (["completed", "failure"], "did not pass")):
            with self.subTest(said):
                self.change(runs={later: ["completed", "success"], **({commit: run} if run else {})})
                self.assertIn(said, self.run_script("0.4.0", "--publish", code=1))
                self.assertNotIn("refs/tags", self.refs())
                self.assertEqual(self.state()["releases"], {})

    def test_publish_tags_that_commit_and_can_run_again_after_a_failure(self):
        self.run_script("0.4.0", "--prepare", "--date", "2027-01-02")
        commit = self.merge_release()
        commit_file(self.remote, "main", "docs/page.md", "Changed.\n")
        self.change(runs={commit: ["completed", "success"]}, fail_release=True)
        self.assertIn(f"from commit {commit}", self.run_script("0.4.0"))
        self.assertIn("HTTP 502", self.run_script("0.4.0", "--publish", code=1))
        self.assertEqual(git(self.remote, "rev-parse", "v0.4.0"), commit)
        self.assertIn("The GitHub release is not", self.run_script("0.4.0"))
        self.run_script("0.4.0", "--publish")
        release = self.state()["releases"]["v0.4.0"]
        self.assertEqual(release["title"], "workq 0.4.0")
        page = "https://github.com/o/r/blob/v0.4.0/docs/page.md"
        self.assertTrue(release["notes"].startswith("Released on 2027-01-02."), release["notes"])
        self.assertIn(f"[the page]({page})", release["notes"])
        self.assertIn(f"[main]({page}#part)", release["notes"])
        self.assertIn("[above](https://github.com/o/r/blob/v0.4.0/CHANGELOG.md#030)",
                      release["notes"])
        self.assertIn("[elsewhere](https://example.invalid/x) and `[code](nowhere)`",
                      release["notes"])
        self.assertNotIn("Older.", release["notes"])
        self.assertIn("is released already", self.run_script("0.4.0", "--publish"))
        self.assertIn("Nothing is left to do", self.run_script("0.4.0"))

    def test_publish_refuses_a_link_that_leads_nowhere_and_a_tag_elsewhere(self):
        commit_file(self.remote, "main", "docs/page.md", None)
        self.run_script("0.4.0", "--prepare")
        commit = self.merge_release()
        self.change(runs={commit: ["completed", "success"]})
        self.assertIn("lead nowhere", self.run_script("0.4.0", "--publish", code=1))
        self.assertNotIn("refs/tags", self.refs())
        commit_file(self.remote, "main", "docs/page.md", "Back.\n")
        git(self.remote, "update-ref", "refs/tags/v0.4.0", "main")
        self.assertIn("lead nowhere", self.run_script("0.4.0", "--publish", code=1))
        self.assertEqual(self.state()["releases"], {})

    def test_status_follows_a_sprint_to_its_delivery(self):
        git(self.remote, "branch", "sprint/next", "main")
        commit_file(self.remote, "work-queue", ".workq/config.json", '{"target": "sprint/next"}\n')
        self.run_script("0.4.0", "--prepare")
        self.assertEqual(self.state()["pulls"][0]["baseRefName"], "sprint/next")
        self.merge_release("sprint/next")
        out = self.run_script("0.4.0")
        self.assertIn("has not reached main", out)
        self.assertIn("workq sprint close", out)
        commit_file(self.remote, "work-queue", ".workq/config.json",
                    '{"target": null, "closing": "sprint/next"}\n')
        out = self.run_script("0.4.0")
        self.assertNotIn("sprint close", out)
        self.assertIn("workq sprint deliver", out)
        self.assertIn("does not have 0.4.0", self.run_script("0.4.0", "--publish", code=1))
        # The next sprint starts at the delivery's head, so it has the version too.
        head = git(self.remote, "rev-parse", "sprint/next")
        git(self.remote, "branch", "sprint/after", head)
        commit_file(self.remote, "work-queue", ".workq/config.json", json.dumps(
            {"target": "sprint/after", "after": {"sprint": "sprint/next", "head": head}}) + "\n")
        delivery = {"number": 2, "state": "OPEN", "head": "sprint-close/next",
                    "baseRefName": "main", "body": ""}
        self.change(pulls=[*self.state()["pulls"], delivery])
        out = self.run_script("0.4.0")
        self.assertIn("sprint/next, which has not reached main", out)
        self.assertIn("workq sprint deliver", out)
        self.assertNotIn("sprint close", out)
        # A delivery that was closed unmerged ships when the next sprint closes.
        self.change(pulls=[{**delivery, "state": "CLOSED"}])
        out = self.run_script("0.4.0")
        self.assertIn("sprint/after, which has not reached main", out)
        self.assertIn("workq sprint close", out)


if __name__ == "__main__":
    unittest.main()
