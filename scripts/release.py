"""Release workq: prepare the pull request, then tag the tested commit and publish it.

Run it in a clone as `python3 scripts/release.py VERSION`. That shows where the release stands and
the next step, and changes nothing. With `--prepare` it makes the pull request that puts the
changelog and the version in place. With `--publish`, once that has reached the default branch, it
tags the commit that brought it there and makes the GitHub release. Both can be run again after a
failure. It releases workq only, and needs no packages.
"""
import argparse
import datetime
import importlib.util
import os
import posixpath
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from workq import leads, sprints  # noqa: E402
from workq.claims import ClaimsError, Queue  # noqa: E402
from workq.github import GitHubError, PullRequests, Repo, _api, _run  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("changelog_script",
                                               Path(__file__).with_name("changelog.py"))
changelog = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(changelog)

VERSION_FILE = "workq/__init__.py"
WORKFLOW = "tests.yml"  # the workflow whose run on a push to the default branch tests a commit
_VERSION_LINE = re.compile(r'(?m)^__version__ = "([^"]*)"$')
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
_LINK = re.compile(r"(\]\()([^()\s]+)(?=\))")
_CODE = re.compile(r"(```.*?```|`[^`\n]*`)", re.DOTALL)
_SPRINT = "sprint/"


class Refused(Exception):
    """The release cannot go on. The message says why."""


def _key(version):
    return tuple(int(part) for part in version.split("."))


class Release:
    """One version of workq, as the clone at `root` and GitHub have it now."""

    def __init__(self, root, version):
        if not re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", version):
            raise Refused(f"not a version, such as 0.4.0: {version!r}")
        self.root = Path(root)
        self.version = version
        self.tag = f"v{version}"
        self.branch = f"release/{version}"
        self.queue = Queue(root)
        self.pulls = PullRequests(str(root))
        self.repo = Repo(str(root))

    def command(self, option):
        return f"python3 scripts/release.py {self.version} {option}"

    def git(self, *args, directory=None, ok=(0,)):
        result = subprocess.run(["git", "-C", str(directory or self.root), *args],
                                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                                errors="replace")
        if result.returncode not in ok:
            raise Refused(f"git {args[0]} failed: {result.stderr.strip()}")
        return result

    def _gh(self, *args, input=""):
        url = self.git("remote", "get-url", "origin").stdout.strip()
        return _run("gh", *args, "--repo", url, input=input)

    def version_at(self, commit):
        found = _VERSION_LINE.search(self.queue.read_file(commit, VERSION_FILE) or "")
        return found[1] if found else None

    def entries_at(self, commit):
        """Return the names of the changelog entries that `commit` has."""
        listed = self.git("ls-tree", "--name-only", commit, "changelog/").stdout.splitlines()
        return [name for name in listed
                if name != "changelog/README.md" and not name.startswith("changelog/.")]

    def release_commit(self, tip):
        """Return the commit that brought the version to the default branch, or None.

        It is the oldest of the commits on the first-parent line of `tip` that have the version: the
        delivery of the sprint, or the merge of the release's pull request.
        """
        changes = self.git("log", "--first-parent", "--format=%H", tip, "--",
                           VERSION_FILE).stdout.split()
        found = None
        for commit in changes:
            version = self.version_at(commit)
            if version == self.version:
                found = commit
            elif version is None or not re.fullmatch(r"\d+\.\d+\.\d+", version) \
                    or _key(version) < _key(self.version):
                break
        return found

    def published(self):
        """Return (URL, whether it is a draft) of the GitHub release, or None."""
        try:
            output = self._gh("release", "view", self.tag, "--json", "url,isDraft",
                              "--jq", ".url, .isDraft")
        except GitHubError as error:
            if "release not found" in str(error).lower():
                return None
            raise
        url, draft = output.split()
        return url, draft == "true"

    def tagged(self):
        """Return the commit that the remote's tag names, or None."""
        ref = f"refs/tags/{self.tag}"
        listed = self.git("ls-remote", "origin", ref, ref + "^{}").stdout.splitlines()
        found = {name: commit for commit, name in (line.split("\t") for line in listed)}
        return found.get(ref + "^{}", found.get(ref))

    def tests(self, commit, default):
        """Return (whether they passed on `commit`, what to say about them)."""
        data = _api(f"repos/{{owner}}/{{repo}}/actions/workflows/{WORKFLOW}/runs?head_sha={commit}"
                    f"&event=push&branch={default}&per_page=100",
                    env={**os.environ,
                         "GH_REPO": self.git("remote", "get-url", "origin").stdout.strip()})
        try:
            runs = [run for run in data["workflow_runs"] if run["head_sha"] == commit]
            if not runs:
                return False, (f"GitHub has no run of the tests for the push of {commit} to "
                               f"{default}")
            for run in runs:
                if run["status"] != "completed":
                    return False, f"the tests are still running on {commit}: {run['html_url']}"
                if run["conclusion"] != "success":
                    return False, (f"the tests did not pass on {commit}: {run['html_url']}\n"
                                   f"If that was bad luck, run `gh run rerun {run['id']} --failed` "
                                   "and try again. Otherwise fix it and release the next version")
        except (KeyError, TypeError) as error:
            raise GitHubError(f"cannot read the output of gh api for the tests: {error!r}"
                              ) from error
        return True, f"the tests passed on {commit}"

    def open_pull(self):
        return next((pull for pull in self.pulls.from_branch(self.branch) if pull.state == "open"),
                    None)

    def places(self):
        """Return the default branch, its tip and the queue's settings."""
        default = self.queue.default_branch()
        config = self.queue.config(self.queue.load()) or {"target": default}
        return default, self.queue.fetch_branch(default), config

    def prepared_on(self, default, config):
        """Return the sprint that has the version but has not delivered it, or None."""
        after = config.get("after")
        before = after.get("sprint") if isinstance(after, dict) else None
        # The open sprint started at the delivery of the one before, so it has that version too.
        # The one before comes first, unless its delivery was closed and the open sprint has to.
        if isinstance(before, str) and not any(
                pull.state in ("open", "merged")
                for pull in self.pulls.from_branch(sprints._side(before))):
            before = None
        for branch in (before, config.get("closing"), config.get("target")):
            if (isinstance(branch, str) and branch != default and branch.startswith(_SPRINT)
                    and self.queue.has_branch(branch)
                    and self.version_at(self.queue.fetch_branch(branch)) == self.version):
                return branch
        return None

    def check_new(self, commit, branch):
        """Refuse unless `branch` at `commit` can be given this version."""
        current = self.version_at(commit)
        if current is None:
            raise Refused(f"{branch} has no version in {VERSION_FILE}")
        if _key(self.version) <= _key(current):
            raise Refused(f"{self.version} is not newer than {current}, which {branch} has")
        if not self.entries_at(commit):
            raise Refused(f"there is nothing to release: changelog/ on {branch} has no entries")

    def notes(self, commit, web, default):
        """Return the release's text from the changelog of `commit`, with links that work there."""
        text = self.queue.read_file(commit, "CHANGELOG.md") or ""
        found = re.search(rf"(?ms)^## {re.escape(self.version)}$\n(.*?)(?=^## |\Z)", text)
        if not found:
            raise Refused(f"CHANGELOG.md of {commit} has no section for {self.version}")
        broken = []

        def pin(match):
            return match[1] + self._pinned(match[2], commit, web, default, broken)

        parts = _CODE.split(found[1].strip())
        parts[::2] = [_LINK.sub(pin, part) for part in parts[::2]]
        if broken:
            raise Refused(f"these links of the changelog lead nowhere at {commit}: "
                          + ", ".join(broken))
        return "".join(parts) + "\n"

    def _pinned(self, link, commit, web, default, broken):
        """Return `link`, written in CHANGELOG.md, as an address that holds at the tag."""
        if link.startswith("#"):
            return f"{web}/blob/{self.tag}/CHANGELOG.md{link}"
        own = re.match(rf"{re.escape(web)}/(?:blob|tree)/{re.escape(default)}/", link, re.I)
        if own:
            path = link[own.end():]
        elif _SCHEME.match(link) or link.startswith("//"):
            return link
        else:
            path = link.removeprefix("/")
        path, mark, anchor = path.partition("#")
        path = posixpath.normpath(path)
        kind = self.git("cat-file", "-t", f"{commit}:{unquote(path)}",
                        ok=(0, 128)).stdout.strip()
        if path.startswith("..") or kind not in ("blob", "tree"):
            broken.append(link)
            return link
        return f"{web}/{kind}/{self.tag}/{path}{mark}{anchor}"


def status(release):
    """Say where the release stands and what comes next. This changes nothing."""
    version = release.version
    published = release.published()
    if published:
        url, draft = published
        if draft:
            print(f"{version} has a draft release: {url}\nNext: publish or delete it on GitHub.")
        else:
            print(f"{version} is released: {url}\nNothing is left to do.")
        return
    default, tip, config = release.places()
    commit = release.release_commit(tip)
    if commit:
        tagged = release.tagged()
        print(f"{version} is on {default}, from commit {commit}.")
        if tagged and tagged != commit:
            raise Refused(f"the tag {release.tag} names {tagged}, not that commit; a person has to "
                          "look at it")
        print(f"The tag {release.tag} is there. The GitHub release is not." if tagged
              else "It is not tagged or released.")
        passed, said = release.tests(commit, default)
        print(said[0].upper() + said[1:] + ".")
        print(f"Next: {release.command('--publish')}" if passed
              else f"Next: once the tests have passed, {release.command('--publish')}")
        _warn_left(release, commit)
        return
    branch = release.prepared_on(default, config)
    if branch:
        print(f"{version} is merged into {branch}, which has not reached {default}.")
        if config.get("target") == branch:
            print('Next: python3 -m workq sprint close --test "python3 -m tests.parallel -j 2"')
            print("Then: python3 -m workq sprint deliver --yes")
        else:
            print("Next: python3 -m workq sprint deliver, and once it shows the right pull "
                  "request, the same with --yes")
        print(f"Then: {release.command('--publish')}")
        _warn_left(release, release.queue.fetch_branch(branch))
        return
    pull = release.open_pull()
    if pull:
        print(f"PR {pull.number} prepares {version} into {pull.base} and is open.")
        print("Next: review it, edit the changelog's entry on its branch if needed, and merge it.")
        return
    target = config.get("target")
    if target is None:
        print(f"{version} is not prepared, and no branch takes new work.")
        print("Next: deliver the closed sprint, then `python3 -m workq sprint end` or "
              "`python3 -m workq sprint open NAME`.")
        return
    base = release.queue.fetch_branch(target)
    release.check_new(base, target)
    print(f"{version} is not prepared. {target} has {release.version_at(base)} and "
          f"{len(release.entries_at(base))} changelog entries.")
    print(f"Next: {release.command('--prepare')}")


def _warn_left(release, commit):
    left = release.entries_at(commit)
    if left:
        print(f"Note: these entries are not in the changelog of {release.version}, although their "
              f"changes might ship with it: {', '.join(left)}")


def prepare(release, date, summary):
    """Make the pull request with the changelog and the version."""
    leads.require(release.queue, "scripts/release.py --prepare")
    default, tip, config = release.places()
    if (release.published() or release.release_commit(tip)
            or release.prepared_on(default, config)):
        print(f"{release.version} is prepared already; nothing was changed.")
        return status(release)
    pull = release.open_pull()
    if pull:
        print(f"PR {pull.number} prepares {release.version} already; nothing was changed.")
        return
    target = config.get("target")
    if target is None:
        raise Refused("no branch takes new work; deliver the closed sprint, then run `python3 -m "
                      "workq sprint end` or `python3 -m workq sprint open NAME`")
    base = release.queue.fetch_branch(target)
    release.check_new(base, target)
    if release.queue.has_branch(release.branch):  # an earlier run got this far
        head = release.queue.fetch_branch(release.branch)
        has_base = release.git("merge-base", "--is-ancestor", base, head, ok=(0, 1))
        if release.version_at(head) != release.version or has_base.returncode:
            raise Refused(f"{release.branch} exists and does not prepare {release.version} from "
                          f"the latest {target}. Save what you need from it, delete it with `git "
                          f"push origin --delete {release.branch}`, and run this again")
    else:
        head = _commit(release, base, date, summary)
        release.queue.push_branch(head, release.branch)
    body = (f"Prepares workq {release.version}: the version, and the changelog's entries under its "
            "heading.\n\nRead the section in `CHANGELOG.md` and edit it on this branch if needed. "
            "It becomes the text of the GitHub release.\n\nOnce this is merged, run `python3 "
            f"scripts/release.py {release.version}` to see the next step.\n")
    number = release.pulls.create(release.branch, target, f"Release {release.version}", body)
    print(f"PR {number} prepares {release.version} into {target}.")
    print("Next: review it, edit the changelog's entry on its branch if needed, and merge it.")


def _commit(release, base, date, summary):
    """Return a commit on `base` with the new changelog and version."""
    release.git("var", "GIT_COMMITTER_IDENT")
    with tempfile.TemporaryDirectory(prefix="workq-release-") as parent:
        directory = os.path.join(parent, "checkout")
        release.git("worktree", "add", "--quiet", "--detach", directory, base)
        try:
            changelog.release(directory, release.version, date, write=True)
            if summary:
                path = Path(directory, "CHANGELOG.md")
                released = f"## {release.version}\n\nReleased on {date}."
                path.write_text(path.read_text(encoding="utf-8").replace(
                    released, f"{released} {summary.strip()}", 1), encoding="utf-8", newline="\n")
            path = Path(directory, VERSION_FILE)
            path.write_text(_VERSION_LINE.sub(f'__version__ = "{release.version}"',
                                              path.read_text(encoding="utf-8")),
                            encoding="utf-8", newline="\n")
            release.git("add", "--all", directory=directory)
            release.git("commit", "--quiet", "-m", f"Release {release.version}",
                        directory=directory)
            return release.git("rev-parse", "HEAD", directory=directory).stdout.strip()
        finally:
            release.git("worktree", "remove", "--force", directory)


def publish(release):
    """Tag the commit that brought the version to the default branch, and make the release."""
    leads.require(release.queue, "scripts/release.py --publish")
    published = release.published()
    if published:
        url, draft = published
        if draft:
            raise Refused(f"there is a draft release already: {url}; publish or delete it")
        print(f"{release.version} is released already: {url}")
        return
    default, tip, _ = release.places()
    commit = release.release_commit(tip)
    if not commit:
        raise Refused(f"{default} does not have {release.version}; run `python3 scripts/release.py "
                      f"{release.version}` to see the next step")
    notes = release.notes(commit, release.repo.access().url, default)
    tagged = release.tagged()
    if tagged and tagged != commit:
        raise Refused(f"the tag {release.tag} names {tagged}, not {commit}, which brought "
                      f"{release.version} to {default}; a person has to look at it")
    passed, said = release.tests(commit, default)
    if not passed:
        raise Refused(said)
    _warn_left(release, commit)
    if not tagged:
        release.git("push", "--quiet", "origin", f"{commit}:refs/tags/{release.tag}")
        print(f"Tagged {commit} as {release.tag}.")
    output = release._gh("release", "create", release.tag, "--verify-tag", "--title",
                         f"workq {release.version}", "--notes-file", "-", input=notes)
    print(f"{release.version} is released: {output.strip()}")


def main(args=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("version", metavar="VERSION", help="the version's number, such as 0.4.0")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--prepare", action="store_true",
                        help="make the pull request with the changelog and the version")
    action.add_argument("--publish", action="store_true",
                        help="tag the tested commit and make the GitHub release")
    parser.add_argument("--date", metavar="DATE",
                        help="with --prepare, the day of the release as YYYY-MM-DD (default: today)")
    parser.add_argument("--summary", metavar="TEXT",
                        help="with --prepare, a sentence or two on what the release brings")
    options = parser.parse_args(args)
    if not options.prepare and (options.date or options.summary):
        parser.error("--date and --summary go with --prepare")
    try:
        release = Release(root, options.version)
        if options.prepare:
            prepare(release, options.date or datetime.date.today().isoformat(), options.summary)
        elif options.publish:
            publish(release)
        else:
            status(release)
    except (Refused, ClaimsError, GitHubError, changelog.BadEntry, OSError) as error:
        print(f"release: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
