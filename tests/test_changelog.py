"""The entries in `changelog/`, and `scripts/changelog.py`, which puts them into CHANGELOG.md."""
import contextlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path

from tests.repos import commit_file, git, init_bare

ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("changelog_script", ROOT / "scripts" / "changelog.py")
script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)

CHANGELOG = """# Changelog

## Unreleased

See [changelog/](changelog/).

## 0.3.0

Older.
"""


def entry(new="- **One:** a change.", to_do="nothing", claim="unchanged."):
    to_do = to_do if to_do == "nothing" else f"\n\n{to_do}"
    return (f"What you have to do: {to_do}\n\nWhat is new:\n\n{new}\n\n"
            f"Claim format: {claim}\n")


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "changelog").mkdir()
        (self.root / "changelog" / "README.md").write_text("Not an entry.\n")
        (self.root / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8", newline="\n")

    def add(self, name, text):
        (self.root / "changelog" / name).write_text(text, encoding="utf-8", newline="\n")

    def changelog(self):
        return (self.root / "CHANGELOG.md").read_text(encoding="utf-8")

    def test_the_section_has_the_form_of_a_released_version(self):
        self.add("wq-00000001.md", entry("- **One:** a change.\n  It goes on.",
                                         "- **If you use it:** copy the files.",
                                         "one new field, `x`."))
        self.add("wq-00000002.md", entry("- **Two:** another."))
        self.assertEqual(script.release(self.root, "0.4.0", "2027-01-02"), """## 0.4.0

Released on 2027-01-02.

**What you have to do:**

- **If you use it:** copy the files.

**What is new:**

- **One:** a change.
  It goes on.
- **Two:** another.

Claim format: one new field, `x`.

""")

    def test_nothing_to_do_and_an_unchanged_format_are_said_once_or_not_at_all(self):
        self.add("a.md", entry())
        self.add("b.md", entry(claim="unchanged"))
        added = script.release(self.root, "0.4.0", "2027-01-02")
        self.assertNotIn("What you have to do", added)
        self.assertIn("\nClaim format: unchanged.\n", added)

    def test_it_changes_nothing_unless_told_to(self):
        self.add("a.md", entry())
        added = script.release(self.root, "0.4.0", "2027-01-02")
        self.assertEqual(self.changelog(), CHANGELOG)
        self.assertTrue((self.root / "changelog" / "a.md").exists())
        script.release(self.root, "0.4.0", "2027-01-02", write=True)
        self.assertEqual(self.changelog(), CHANGELOG.replace("## 0.3.0", added + "## 0.3.0"))
        self.assertEqual([path.name for path in (self.root / "changelog").iterdir()],
                         ["README.md"])

    def test_what_cannot_be_released_is_refused_and_nothing_changes(self):
        for version, name, message in (("0.4.0", None, "nothing to release"),
                                       ("0.3.0", "a.md", "has 0.3.0 already"),
                                       ("next", "a.md", "not a version")):
            with self.subTest(message=message):
                if name:
                    self.add(name, entry())
                with self.assertRaisesRegex(script.BadEntry, message):
                    script.release(self.root, version, "2027-01-02", write=True)
                self.assertEqual(self.changelog(), CHANGELOG)

    def test_a_file_that_is_not_an_entry_is_named_with_what_is_wrong(self):
        cases = {
            "plain.md": "Just a line.\n",
            "no-claim.md": entry().partition("Claim format")[0],
            "prose.md": entry("A change without a list."),
            "empty-list.md": entry(""),
            "entry.txt": entry(),
        }
        for name, text in cases.items():
            self.add(name, text)
        with self.assertRaises(script.BadEntry) as caught:
            script.release(self.root, "0.4.0", "2027-01-02", write=True)
        for name in cases:
            self.assertIn(f"changelog/{name}: ", str(caught.exception))
        self.assertEqual(self.changelog(), CHANGELOG)

    def test_the_command_refuses_a_bad_version_with_status_1(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(script.main(["next"]), 1)
        self.assertIn("not a version", err.getvalue())


class MergeTest(unittest.TestCase):
    def test_two_branches_with_one_entry_each_merge_without_a_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            init_bare(root / "remote.git", "--initial-branch=trunk")
            commit_file(root / "remote.git", "trunk", "changelog/README.md", "Entries.\n")
            base = git(root / "remote.git", "rev-parse", "trunk")
            for name in ("one", "two"):
                git(root / "remote.git", "branch", name, base)
                commit_file(root / "remote.git", name, f"changelog/{name}.md", entry())
            clone = root / "clone"
            git(root, "clone", "--quiet", str(root / "remote.git"), str(clone))
            git(clone, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge",
                "--quiet", "--no-ff", "--no-edit", "origin/one")
            git(clone, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge",
                "--quiet", "--no-ff", "--no-edit", "origin/two")
            self.assertEqual(sorted(path.name for path in (clone / "changelog").iterdir()),
                             ["README.md", "one.md", "two.md"])


if __name__ == "__main__":
    unittest.main()
