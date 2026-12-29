"""Ask GitHub about pull requests, through the `gh` command and its login."""
import json
import subprocess

_LIMIT = 1000


class GitHubError(Exception):
    """GitHub could not be asked, so nothing is known about its pull requests."""


class PullRequests:
    """The pull requests of the GitHub repo that `remote` of the clone at `repo` points to.

    Each list is fetched when it is first needed, in one `gh` command, and then remembered. Make a
    new object to ask again.
    """

    def __init__(self, repo, remote="origin"):
        self.repo = repo
        self.remote = remote
        self._lists = {}

    def open_for(self, task):
        """Return the number of an open pull request from any attempt at `task`, or None."""
        for number, branch in self._list("open"):
            if branch.startswith(f"workq/{task}/"):
                return number
        return None

    def all_open(self, task):
        """Return the (number, branch) of every open pull request from an attempt at `task`."""
        return [(number, branch) for number, branch in self._list("open")
                if branch.startswith(f"workq/{task}/")]

    def merged(self, claim):
        """Whether the pull request of `claim` has been merged."""
        return any(number == claim.pr if claim.pr is not None else branch == claim.branch
                   for number, branch in self._list("merged"))

    def _list(self, state):
        if state not in self._lists:
            # Name the repo, because gh might choose another remote of the clone.
            url = _run("git", "-C", self.repo, "remote", "get-url", self.remote).strip()
            output = _run("gh", "pr", "list", "--repo", url, "--state", state,
                          "--limit", str(_LIMIT), "--json", "number,headRefName")
            try:
                pulls = [(pull["number"], pull["headRefName"]) for pull in json.loads(output)]
            except (ValueError, KeyError, TypeError) as error:
                raise GitHubError(f"cannot read the output of gh pr list: {error!r}") from error
            if len(pulls) >= _LIMIT:
                raise GitHubError(f"there are too many {state} pull requests to check them all")
            self._lists[state] = pulls
        return self._lists[state]


def _run(*command):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise GitHubError(f"workq needs `{command[0]}`, which is not installed") from None
    if result.returncode != 0:
        raise GitHubError(f"{' '.join(command[:3])} failed: {result.stderr.strip()}")
    return result.stdout
