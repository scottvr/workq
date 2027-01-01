"""Reach GitHub through the `gh` command and its login."""
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

_LIMIT = 1000
_OWNER_AND_NAME = r"(?P<owner>[A-Za-z0-9._-]+)/+(?P<name>[A-Za-z0-9._-]+?)(?:\.git)?/*"
_SERVER_URL = re.compile(r"(?:https?|ssh|git)://(?:[^/\s]*@)?(?P<host>[^/\s@]+?)(?::\d*)?/"
                         + _OWNER_AND_NAME, re.IGNORECASE)
# `git@github.com:OWNER/NAME.git`. A host of one letter would be a drive of Windows.
_SSH_ADDRESS = re.compile(r"(?:[^@/:\s]+@)?(?P<host>[^@/:\s]{2,}):/?" + _OWNER_AND_NAME)


class GitHubError(Exception):
    """GitHub could not be asked, or refused."""


class TooManyIssues(GitHubError):
    """There are more issues than one listing returns."""


class NotOffered(GitHubError):
    """The plan of the repo does not have what was asked for, such as branch protection."""


@dataclass(frozen=True)
class PullRequest:
    number: int
    state: str  # "open", "merged", or "closed" if it was closed without merging
    base: str  # the branch it would be merged into


@dataclass(frozen=True)
class Result:
    """A pull request as the outcome of an attempt."""

    number: int
    branch: str
    state: str  # as for PullRequest
    merged_at: datetime | None


@dataclass(frozen=True)
class PullRequestDetails(PullRequest):
    branch: str  # the branch it comes from
    fork: bool  # whether that branch is in another repo
    comments: tuple  # the text of each comment


@dataclass(frozen=True)
class CheckResult:
    name: str
    result: str
    url: str | None = None
    time: str | None = None  # internal, for comparing with the target branch


@dataclass(frozen=True)
class Feedback:
    """One conversation comment, inline review comment or formal review on a pull request."""

    kind: str  # "comment", "review-comment" or "review"
    pr: int
    id: int | None  # GitHub's own ID, None if it is not known yet
    node_id: str | None
    author: str
    association: str  # as GitHub gives it, such as MEMBER, OWNER, CONTRIBUTOR or NONE
    state: str | None  # only for a review, such as APPROVED or CHANGES_REQUESTED
    time: datetime
    url: str | None
    text: str


@dataclass(frozen=True)
class HistoryFeedback:
    """One conversation comment or formal review in a pull request's history."""

    kind: str  # "comment" or "review"
    author: str
    time: datetime


@dataclass(frozen=True)
class PullRequestHistory:
    """What a finished pull request's history says about review rounds."""

    number: int
    author: str
    body: str
    merged_at: datetime | None
    feedback: tuple
    commits: tuple
    merged_by: str | None = None
    complete: bool = True


@dataclass(frozen=True)
class Issue:
    """An issue opened on GitHub."""

    number: int
    title: str
    body: str
    author: str


@dataclass(frozen=True)
class Access:
    """A repo, and whether the login of `gh` may push to it."""

    name: str  # OWNER/REPO
    url: str  # its page
    can_write: bool | None  # None if GitHub does not say


@dataclass(frozen=True)
class Invitation:
    """An invitation to a repo that the login of `gh` can still accept."""

    repo: str  # OWNER/REPO
    access: str  # "read", "triage", "write", "maintain" or "admin"
    url: str  # the page to accept it on


class PullRequests:
    """The pull requests of the GitHub repo that `remote` of the clone at `repo` points to.

    Each list of open or merged ones is fetched when it is first needed, in one `gh` command, and
    then remembered. Make a new object to ask again.
    """

    def __init__(self, repo, remote="origin"):
        self.repo = repo
        self.remote = remote
        self._lists = {}
        self._url_cache = None

    def open_checks(self):
        """Return {number: checks} for every open pull request, from one `gh` call."""
        output = _run("gh", "pr", "list", "--repo", self._url(), "--state", "open",
                      "--limit", str(_LIMIT), "--json", "number,statusCheckRollup")
        try:
            return {pull["number"]: self._checks(pull) for pull in json.loads(output)}
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise GitHubError(f"cannot read the output of gh pr list: {error!r}") from error

    def open_for(self, task, skip=None):
        """Return the number of an open pull request from any attempt at `task`, or None.

        The one numbered `skip` does not count.
        """
        return self.open_under(f"workq/{task}/", skip)

    def all_open(self, task):
        """Return the (number, branch) of every open pull request from an attempt at `task`."""
        return [(number, branch) for number, branch in self._list("open")
                if branch.startswith(f"workq/{task}/")]

    def merged(self, claim):
        """Whether the pull request of `claim` has been merged."""
        return any(number == claim.pr if claim.pr is not None else branch == claim.branch
                   for number, branch in self._list("merged"))

    def merge_of(self, claim):
        """Return the number of the merged pull request of `claim` and the UTC date it was merged,
        as YYYY-MM-DD. None if it has not been merged."""
        for number, branch, time in self._list("merged", "mergedAt"):
            if number == claim.pr if claim.pr is not None else branch == claim.branch:
                if not re.match(r"\d{4}-\d\d-\d\dT", str(time)):
                    raise GitHubError(f"gh does not say when PR {number} was merged")
                return number, time[:10]
        return None

    def open_under(self, prefix, skip=None):
        """Return the number of an open pull request from a branch that starts so, or None."""
        return next((number for number, branch in self._list("open")
                     if branch.startswith(prefix) and number != skip), None)

    def from_branch(self, branch):
        """Ask for every PullRequest from `branch`, whatever its state. This is not remembered.

        Those from a branch of the same name in a fork are left out.
        """
        output = _run("gh", "pr", "list", "--repo", self._url(), "--state", "all", "--head", branch,
                      "--limit", str(_LIMIT), "--json",
                      "number,state,baseRefName,isCrossRepository")
        try:
            return [PullRequest(pull["number"], pull["state"].lower(), pull["baseRefName"])
                    for pull in json.loads(output) if not pull["isCrossRepository"]]
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise GitHubError(f"cannot read the output of gh pr list: {error!r}") from error

    def results(self):
        """Return a Result for every pull request that is not from a fork, whatever its state."""
        if "results" not in self._lists:
            output = _run("gh", "pr", "list", "--repo", self._url(), "--state", "all",
                          "--limit", str(_LIMIT), "--json",
                          "number,headRefName,state,mergedAt,isCrossRepository")
            try:
                pulls = json.loads(output)
                results = [Result(pull["number"], pull["headRefName"], pull["state"].lower(),
                                  pull["mergedAt"] and datetime.fromisoformat(pull["mergedAt"]))
                           for pull in pulls if not pull["isCrossRepository"]]
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                raise GitHubError(f"cannot read the output of gh pr list: {error!r}") from error
            if len(pulls) >= _LIMIT:
                raise GitHubError("there are too many pull requests to check them all")
            self._lists["results"] = results
        return self._lists["results"]

    def create(self, branch, base, title, body):
        """Open a pull request from `branch`, already pushed, into `base`. Return its number.

        If this raises, the pull request may exist all the same. Ask `from_branch`.
        """
        # With --head, gh neither pushes nor asks where to push.
        output = _run("gh", "pr", "create", "--repo", self._url(), "--head", branch,
                      "--base", base, "--title", title, "--body-file", "-", input=body)
        url = re.search(r"/pull/(\d+)\s*$", output)
        if not url:
            raise GitHubError(f"gh pr create did not end with a pull request's URL: {output!r}")
        return int(url.group(1))

    def get(self, number):
        """Ask for the PullRequestDetails of one pull request. This is not remembered."""
        output = _run("gh", "pr", "view", str(number), "--repo", self._url(), "--json",
                      "number,state,baseRefName,headRefName,isCrossRepository,comments")
        try:
            pull = json.loads(output)
            return PullRequestDetails(
                pull["number"], pull["state"].lower(), pull["baseRefName"], pull["headRefName"],
                pull["isCrossRepository"], tuple(comment["body"] for comment in pull["comments"]))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise GitHubError(f"cannot read the output of gh pr view: {error!r}") from error

    def files(self, number):
        """Return the paths of the files changed by pull request `number`."""
        data = self._view(number, "files")
        try:
            files = data["files"]
            if not isinstance(files, list):
                raise TypeError("files is not a list")
            paths = []
            for item in files:
                if isinstance(item, str):
                    paths.append(item)
                elif isinstance(item, dict) and isinstance(item.get("path"), str):
                    paths.append(item["path"])
                else:
                    raise ValueError(f"unexpected file entry: {item!r}")
        except (KeyError, TypeError, ValueError) as error:
            raise GitHubError(f"cannot read the output of gh pr view for files: {error!r}") from error
        return tuple(paths)

    def merge_commit(self, number):
        """Return the merge commit of PR number, if GitHub reports one."""
        data = self._view(number, "mergeCommit")
        commit = data.get("mergeCommit")
        return commit.get("oid") if isinstance(commit, dict) else None

    def progress(self, number):
        """Return the state, base, head commit, mergeability and checks of PR `number`, from one
        `gh` call."""
        data = self._view(number, "state,baseRefName,headRefOid,mergeable,statusCheckRollup")
        checks = self._checks(data)
        try:
            return (data["state"].lower(), data["baseRefName"], data["headRefOid"],
                    data["mergeable"], checks)
        except (KeyError, AttributeError) as error:
            raise GitHubError(f"cannot read the output of gh pr view: {error!r}") from error

    def activity(self, number):
        """Return the checks, Feedback, author and mergeability of PR `number`, from one `gh` call.

        The reviews come without a numeric ID or link: `review_links` supplies them.
        """
        data = self._view(number, "statusCheckRollup,comments,reviews,author,mergeable")
        checks = self._checks(data)
        try:
            feedback = []
            for comment in data.get("comments") or []:
                url = comment.get("url")
                found = re.search(r"#issuecomment-(\d+)$", url or "")
                feedback.append(Feedback(
                    "comment", number, int(found.group(1)) if found else None,
                    comment.get("id"), _login(comment), _association(comment), None,
                    _time(comment["createdAt"]), url, comment.get("body") or ""))
            for review in data.get("reviews") or []:
                if not review.get("submittedAt"):
                    continue  # still pending, and seen by nobody else
                feedback.append(Feedback(
                    "review", number, None, review.get("id"), _login(review),
                    _association(review), str(review.get("state") or "").upper() or None,
                    _time(review["submittedAt"]), None, review.get("body") or ""))
            author = _login(data)
            mergeable = data.get("mergeable")
            if mergeable is not None and not isinstance(mergeable, str):
                raise TypeError("mergeable is not a string")
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise GitHubError(f"cannot read the output of gh pr view for feedback: {error!r}"
                              ) from error
        return checks, feedback, author, mergeable

    def inline_comments(self, since, number=None):
        """Return the Feedback of every inline review comment written since `since`, on pull request
        `number` or on any, from one paginated `gh api` call."""
        stamp = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        found = []
        where = "/pulls/comments" if number is None else f"/pulls/{number}/comments"
        for item in self._records(f"{where}?since={stamp}&per_page=100"):
            try:
                number = int(str(item["pull_request_url"]).rstrip("/").rsplit("/", 1)[1])
                found.append(Feedback(
                    "review-comment", number, int(item["id"]), item.get("node_id"),
                    str((item.get("user") or {}).get("login") or "ghost"),
                    str(item.get("author_association") or "NONE"), None,
                    _time(item["created_at"]), item.get("html_url"), item.get("body") or ""))
            except (KeyError, TypeError, ValueError, IndexError, AttributeError) as error:
                raise GitHubError(f"cannot read the output of gh api for review comments: "
                                  f"{error!r}") from error
        return found

    def review_links(self, number):
        """Return {node ID: (ID, link)} for each formal review of pull request `number`."""
        links = {}
        for item in self._records(f"/pulls/{number}/reviews?per_page=100"):
            try:
                links[item["node_id"]] = (int(item["id"]), item.get("html_url"))
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                raise GitHubError(f"cannot read the output of gh api for reviews: {error!r}"
                                  ) from error
        return links

    def may_write(self, user):
        """Whether `user` may write to the repo. Raises GitHubError if GitHub does not say."""
        path = f"repos/{{owner}}/{{repo}}/collaborators/{quote(user, safe='')}/permission"
        try:
            data = _api(path, env={**os.environ, "GH_REPO": self._url()})
        except GitHubError as error:
            if "not a user" in str(error).lower():
                return False  # a bot or deleted account is not a reviewer
            raise
        permission = data.get("permission")
        if not isinstance(permission, str):
            raise GitHubError(f"GitHub does not say what {user} may do")
        return permission in ("admin", "write")  # GitHub calls maintain "write", triage "read"

    def _records(self, path):
        output = _run("gh", "api", f"repos/{{owner}}/{{repo}}{path}", "--paginate", "--jq", ".[]",
                      env={**os.environ, "GH_REPO": self._url()})
        try:
            records = [json.loads(line) for line in output.splitlines() if line.strip()]
        except ValueError as error:
            raise GitHubError(f"cannot read the output of gh api: {error}") from error
        if not all(isinstance(record, dict) for record in records):
            raise GitHubError(f"unexpected output of gh api for {path}")
        return records

    def checks(self, number):
        """Return the GitHub checks reported for pull request `number`."""
        return self._checks(self._view(number, "statusCheckRollup"))

    @staticmethod
    def _checks(data):
        rollup = data.get("statusCheckRollup")
        if rollup is None:
            rollup = []
        if not isinstance(rollup, list):
            raise GitHubError("cannot read the output of gh pr view for status checks")
        checks = []
        try:
            for item in rollup:
                if not isinstance(item, dict):
                    raise TypeError(f"unexpected check: {item!r}")
                name = item.get("name") or item.get("context") or "check"
                result = (item.get("conclusion") or item.get("state")
                          or item.get("status") or "UNKNOWN")
                url = item.get("detailsUrl") or item.get("targetUrl")
                time = (item.get("startedAt") or item.get("completedAt")
                        or item.get("updatedAt") or item.get("createdAt"))
                checks.append(CheckResult(str(name), str(result),
                                          url if isinstance(url, str) else None,
                                          time if isinstance(time, str) else None))
        except (TypeError, ValueError) as error:
            raise GitHubError(f"cannot read the output of gh pr view for checks: {error!r}") from error
        return tuple(checks)

    def _view(self, number, fields):
        output = _run("gh", "pr", "view", str(number), "--repo", self._url(), "--json", fields)
        try:
            data = json.loads(output)
        except ValueError as error:
            raise GitHubError(f"cannot read the output of gh pr view: {error!r}") from error
        if not isinstance(data, dict):
            raise GitHubError("unexpected output of gh pr view")
        return data

    def histories(self, numbers, *, bodies=False, batch=100):
        """Return {number: PullRequestHistory} for `numbers`, in batched GraphQL requests.

        Each pull request's description is asked for only with `bodies`, and is "" without.
        """
        wanted = sorted(set(numbers))
        if not wanted:
            return {}
        found = {}
        for start in range(0, len(wanted), batch):
            chunk = wanted[start:start + batch]
            query = _history_query(chunk, bodies)
            output = _run("gh", "api", "graphql", "-F", "owner={owner}", "-F", "name={repo}",
                          "-f", f"query={query}",
                          env={**os.environ, "GH_REPO": self._url()})
            try:
                data = json.loads(output)
            except ValueError as error:
                raise GitHubError(f"cannot read the output of gh api graphql: {error!r}") from error
            if not isinstance(data, dict):
                raise GitHubError("unexpected output of gh api graphql")
            if data.get("errors"):
                raise GitHubError(f"cannot read pull request history: {data['errors']}")
            repository = (data.get("data") or {}).get("repository")
            if not isinstance(repository, dict):
                raise GitHubError("gh api graphql did not return the repository")
            for number in chunk:
                node = repository.get(f"pr_{number}")
                if node is None:
                    raise GitHubError(f"pull request {number} was not found on GitHub")
                if not isinstance(node, dict):
                    raise GitHubError(f"unexpected history for pull request {number}")
                try:
                    found[number] = _history(number, node)
                except (KeyError, TypeError, ValueError) as error:
                    raise GitHubError(f"cannot read the history of pull request {number}: "
                                      f"{error!r}") from error
        return found

    def logins(self, commits, numbers, *, batch=100):
        """Return two dicts with the login of each commit's author and each pull request's author.

        GitHub knows a commit's author by the email address in it. Those that it does not know are
        left out, as are authors whose account is gone.
        """
        wanted = [("commit", commit, f'object(oid: "{commit}") '
                   "{ ... on Commit { author { user { login } } } }")
                  for commit in sorted(set(commits))]
        wanted += [("pr", number, f"pullRequest(number: {number}) {{ author {{ login }} }}")
                   for number in sorted(set(numbers))]
        found = {"commit": {}, "pr": {}}
        for start in range(0, len(wanted), batch):
            chunk = wanted[start:start + batch]
            fields = "\n".join(f"    {kind}_{key}: {field}" for kind, key, field in chunk)
            query = ("query Logins($owner: String!, $name: String!) {\n"
                     f"  repository(owner: $owner, name: $name) {{\n{fields}\n  }}\n}}\n")
            output = _run("gh", "api", "graphql", "-F", "owner={owner}", "-F", "name={repo}",
                          "-f", f"query={query}",
                          env={**os.environ, "GH_REPO": self._url()})
            try:
                repository = json.loads(output)["data"]["repository"]
                for kind, key, _ in chunk:
                    author = (repository[f"{kind}_{key}"] or {}).get("author") or {}
                    user = (author.get("user") or {}) if kind == "commit" else author
                    if user.get("login"):
                        found[kind][key] = str(user["login"])
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                raise GitHubError(f"cannot read the output of gh api graphql: {error!r}") from error
        return found["commit"], found["pr"]

    def body(self, number):
        """Return the body of pull request `number`."""
        output = _run("gh", "pr", "view", str(number), "--repo", self._url(), "--json", "body")
        try:
            return json.loads(output)["body"] or ""
        except (ValueError, KeyError, TypeError) as error:
            raise GitHubError(f"cannot read the output of gh pr view: {error!r}") from error

    def allows_merge_commits(self):
        """Whether the repo's settings let a pull request be merged with a merge commit."""
        output = _run("gh", "repo", "view", self._url(), "--json", "mergeCommitAllowed")
        try:
            allowed = json.loads(output)["mergeCommitAllowed"]
            if type(allowed) is not bool:
                raise TypeError("mergeCommitAllowed is not true or false")
        except (ValueError, KeyError, TypeError) as error:
            raise GitHubError(f"cannot read the output of gh repo view: {error!r}") from error
        return allowed

    def merge(self, number, commit=None, *, merge_commit=False):
        """Merge pull request `number` on GitHub, or raise GitHubError if it refuses.

        It is squashed, or with `merge_commit` merged with a merge commit. With `commit`, GitHub
        must still see that commit as the pull request's head.
        """
        method = "--merge" if merge_commit else "--squash"
        command = ["gh", "pr", "merge", str(number), "--repo", self._url(), method]
        if commit is not None:
            command += ["--match-head-commit", commit]
        _run(*command)

    def comment(self, number, body):
        _run("gh", "pr", "comment", str(number), "--repo", self._url(), "--body-file", "-",
             input=body)

    def close(self, number):
        """Close a pull request without merging it. Its branch stays."""
        _run("gh", "pr", "close", str(number), "--repo", self._url())

    def web(self):
        """Return the address of the repo's page, or None if the remote does not tell it."""
        return web_url(self._url())

    def _url(self):
        if self._url_cache is None:
            self._url_cache = _url(self.repo, self.remote)
        return self._url_cache

    def _list(self, state, *more):
        """Return the number and branch, and any other fields named, of each pull request."""
        names = ("number", "headRefName", *more)
        if (state, more) not in self._lists:
            output = _run("gh", "pr", "list", "--repo", self._url(), "--state", state,
                          "--limit", str(_LIMIT), "--json", ",".join(names))
            try:
                pulls = [tuple(pull[name] for name in names) for pull in json.loads(output)]
            except (ValueError, KeyError, TypeError) as error:
                raise GitHubError(f"cannot read the output of gh pr list: {error!r}") from error
            if len(pulls) >= _LIMIT:
                raise GitHubError(f"there are too many {state} pull requests to check them all")
            self._lists[state, more] = pulls
        return self._lists[state, more]


class Issues:
    """The issues of the GitHub repo that `remote` of the clone at `repo` points to."""

    def __init__(self, repo, remote="origin"):
        self.repo = repo
        self.remote = remote
        self._url_cache = None

    def has_issues(self):
        """Whether GitHub says this repo has issues enabled, or None if it does not say."""
        data = _api("repos/{owner}/{repo}", env={**os.environ, "GH_REPO": self._url()})
        value = data.get("has_issues")
        if value is None:
            return None
        if not isinstance(value, bool):
            raise GitHubError("GitHub does not say whether issues are enabled")
        return value

    def list_open(self):
        """Return every open issue."""
        output = _run("gh", "issue", "list", "--repo", self._url(), "--state", "open",
                      "--limit", str(_LIMIT), "--json", "number,title,body,author")
        try:
            items = json.loads(output)
            if not isinstance(items, list):
                raise TypeError("issues is not a list")
            if len(items) >= _LIMIT:
                raise GitHubError("there are too many open issues to check them all")
            return [_issue(item) for item in items]
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise GitHubError(f"cannot read the output of gh issue list: {error!r}") from error

    def list_closed(self, search):
        """Return closed issues matching the GitHub search `search`, or all of them if it is None."""
        # GitHub search can omit HTML comments, so inspect bodies for ideas.
        query = ["--search", search] if search else []
        output = _run("gh", "issue", "list", "--repo", self._url(), "--state", "closed",
                      *query, "--limit", str(_LIMIT), "--json", "number,title,body")
        try:
            items = json.loads(output)
            if not isinstance(items, list):
                raise TypeError("issues is not a list")
            if len(items) >= _LIMIT:
                raise TooManyIssues("there are too many closed issues to check them all")
            found = []
            for item in items:
                if not isinstance(item, dict):
                    raise TypeError("issue is not an object")
                number, title = item["number"], item["title"]
                if not isinstance(number, int) or not isinstance(title, str):
                    raise TypeError("issue number or title is wrong")
                body = item.get("body") or ""
                if not isinstance(body, str):
                    raise TypeError("issue body is wrong")
                found.append(Issue(number, title, body, ""))
            return found
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise GitHubError(f"cannot read the output of gh issue list: {error!r}") from error

    def get(self, number):
        """Return issue `number`."""
        output = _run("gh", "issue", "view", str(number), "--repo", self._url(), "--json",
                      "number,title,body,author")
        try:
            return _issue(json.loads(output))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise GitHubError(f"cannot read the output of gh issue view: {error!r}") from error

    def create(self, title, body):
        """Open a new issue and return its number. If this raises, the issue may exist."""
        output = _run("gh", "issue", "create", "--repo", self._url(), "--title", title,
                      "--body-file", "-", input=body)
        url = re.search(r"/issues/(\d+)\s*$", output)
        if not url:
            url = re.search(r"#?(\d+)\s*$", output)
        if not url:
            raise GitHubError(f"gh issue create did not end with an issue URL: {output!r}")
        return int(url.group(1))

    def may_write(self, user):
        """Whether `user` may write to the repo. Raises GitHubError if GitHub does not say."""
        path = f"repos/{{owner}}/{{repo}}/collaborators/{quote(user, safe='')}/permission"
        try:
            data = _api(path, env={**os.environ, "GH_REPO": self._url()})
        except GitHubError as error:
            if "not a user" in str(error).lower():
                return False
            raise
        permission = data.get("permission")
        if not isinstance(permission, str):
            raise GitHubError(f"GitHub does not say what {user} may do")
        return permission in ("admin", "write")

    def _url(self):
        if self._url_cache is None:
            self._url_cache = _url(self.repo, self.remote)
        return self._url_cache


def _issue(data):
    if not isinstance(data, dict):
        raise TypeError("issue is not an object")
    number = data["number"]
    title = data["title"]
    body = data.get("body")
    author = data.get("author")
    if not isinstance(number, int) or not isinstance(title, str):
        raise TypeError("issue number or title is wrong")
    if body is None:
        body = ""
    if not isinstance(body, str):
        raise TypeError("issue body is not a string")
    if isinstance(author, dict):
        login = author.get("login")
    else:
        login = author
    if login is None:
        login = "ghost"
    if not isinstance(login, str):
        raise TypeError("issue author is wrong")
    return Issue(number, title, body, login)


class Repo:
    """The branch protection of the GitHub repo that `remote` of the clone at `repo` points to."""

    def __init__(self, repo, remote="origin"):
        self.repo = repo
        self.remote = remote
        self._url_cache = None

    def _url(self):
        if self._url_cache is None:
            self._url_cache = _url(self.repo, self.remote)
        return self._url_cache

    def access(self):
        data = self._api("")
        try:
            return Access(data["full_name"], data["html_url"],
                          data.get("permissions", {}).get("push"))
        except (KeyError, AttributeError) as error:
            raise GitHubError(f"unexpected output of gh api for the repo: {error!r}") from error

    def is_admin(self):
        return bool(self._api("").get("permissions", {}).get("admin"))

    def default_branch(self):
        """Return the name of the default branch, which an empty repo has before the branch exists.
        """
        name = self._api("").get("default_branch")
        if not isinstance(name, str) or not name:
            raise GitHubError("GitHub does not say what the default branch is")
        return name

    def protection(self, branch):
        """Return the protection of `branch` as `protect` takes it, or None if it has none.

        Raises GitHubError if it has a setting this module does not know how to copy.
        """
        try:
            report = self.protection_report(branch)
        except NotOffered:
            return None
        return None if report is None else _settings(report)

    def protection_report(self, branch):
        """Return the protection of `branch` as GitHub reports it, or None if it has none.

        A branch that does not exist has none. Raises NotOffered if no branch here can have any.
        """
        try:
            return self._api(f"/branches/{quote(branch, safe='')}/protection")
        except GitHubError as error:
            if "Branch not protected" in str(error) or "Branch not found" in str(error):
                return None
            raise

    def protect(self, branch, settings):
        """Protect `branch` with `settings`, and check that GitHub reports the same back."""
        path = f"/branches/{quote(branch, safe='')}/protection"
        body = {name: value for name, value in settings.items() if name != "required_signatures"}
        self._api(path, "PUT", body)
        if settings["required_signatures"]:
            self._api(f"{path}/required_signatures", "POST")
        if self.protection(branch) != settings:
            raise GitHubError(f"GitHub did not protect {branch} as asked; compare its settings")

    def rulesets(self, branch):
        """Return the IDs of the rulesets that apply to a branch of this name, existing or not."""
        return {rule["ruleset_id"] for rule in self.rules(branch)}

    def rules(self, branch):
        """Return the ruleset rules that apply to a branch of this name, existing or not.

        There are none on a repo whose plan has no rulesets.
        """
        try:
            return self._api(f"/rules/branches/{quote(branch, safe='')}?per_page=100", kind=list)
        except NotOffered:
            return []

    def _api(self, path, method="GET", body=None, kind=dict):
        # GH_REPO fills in the placeholders.
        try:
            return _api(f"repos/{{owner}}/{{repo}}{path}", method, body, kind,
                        env={**os.environ, "GH_REPO": self._url()})
        except GitHubError as error:
            # The answer for a private repo on a plan that lacks a feature.
            if "Upgrade to GitHub" in str(error):
                raise NotOffered(str(error)) from error
            raise


def login():
    """Return the name of the user that `gh` is logged in as."""
    name = _api("user").get("login")
    if not isinstance(name, str) or not name:
        raise GitHubError("GitHub does not say who is logged in")
    return name


def invitations():
    """Return the Invitations that wait for the user that `gh` is logged in as."""
    try:
        return [Invitation(found["repository"]["full_name"], found["permissions"],
                           found["html_url"])
                for found in _api("user/repository_invitations?per_page=100", kind=list)
                if not found.get("expired")]
    except (KeyError, TypeError, AttributeError) as error:
        raise GitHubError(f"cannot read the output of gh api: {error!r}") from error


def _api(endpoint, method="GET", body=None, kind=dict, env=None):
    command = ["gh", "api", endpoint, "--method", method]
    if body is not None:
        command += ["--input", "-"]
    output = _run(*command, input="" if body is None else json.dumps(body), env=env)
    try:
        data = json.loads(output)
    except ValueError as error:
        raise GitHubError(f"cannot read the output of gh api: {error}") from error
    if not isinstance(data, kind):
        raise GitHubError(f"unexpected output of gh api for {endpoint}")
    return data


_SWITCHES = ("required_linear_history", "allow_force_pushes", "allow_deletions", "block_creations",
             "required_conversation_resolution", "lock_branch", "allow_fork_syncing")
_REVIEW_SETTINGS = ("dismiss_stale_reviews", "require_code_owner_reviews",
                    "require_last_push_approval", "required_approving_review_count")


def standard_protection(pull_requests):
    """Settings for `Repo.protect` that block force pushes and deletion, for admins too.

    With `pull_requests`, they also require one for each change, without requiring an approval.
    """
    reviews = {**dict.fromkeys(_REVIEW_SETTINGS, False), "required_approving_review_count": 0}
    return {"required_status_checks": None, "restrictions": None,
            "required_pull_request_reviews": reviews if pull_requests else None,
            **dict.fromkeys(("required_signatures", *_SWITCHES), False), "enforce_admins": True}


def _settings(data):
    """Turn what GitHub reports about a branch's protection into what it accepts.

    The two differ: https://docs.github.com/en/rest/branches/branch-protection (read 2026-12-29).
    `required_signatures` is kept here too, though it is set by a request of its own.
    """
    _only_known(data, ("required_status_checks", "required_pull_request_reviews", "restrictions",
                       "enforce_admins", "required_signatures", *_SWITCHES))
    checks = data.get("required_status_checks")
    if checks is not None:
        _only_known(checks, ("strict", "contexts", "contexts_url", "checks", "enforcement_level"))
        # -1 accepts the check from any app. Leaving it out would let GitHub pick one.
        required = sorted(({"context": check["context"], "app_id": check["app_id"] or -1}
                           for check in checks["checks"]), key=lambda check: check["context"])
        checks = {"strict": checks["strict"], "checks": required,
                  "contexts": [check["context"] for check in required]}
    reviews = data.get("required_pull_request_reviews")
    if reviews is not None:
        actors = ("dismissal_restrictions", "bypass_pull_request_allowances")
        _only_known(reviews, (*_REVIEW_SETTINGS, *actors))
        reviews = ({name: reviews[name] for name in _REVIEW_SETTINGS if name in reviews}
                   | {name: _actors(reviews[name]) for name in actors if name in reviews})
    restrictions = data.get("restrictions")
    return {"required_status_checks": checks, "required_pull_request_reviews": reviews,
            "restrictions": None if restrictions is None else _actors(restrictions),
            **{name: bool(data.get(name, {}).get("enabled"))
               for name in ("enforce_admins", "required_signatures", *_SWITCHES)}}


def _actors(data):
    _only_known(data, ("users", "teams", "apps", "users_url", "teams_url", "apps_url"))
    return {"users": sorted(user["login"] for user in data.get("users", [])),
            "teams": sorted(team["slug"] for team in data.get("teams", [])),
            "apps": sorted(app["slug"] for app in data.get("apps", []))}


def _only_known(data, names):
    unknown = sorted(data.keys() - {"url", *names})
    if unknown:
        raise GitHubError("cannot copy this branch protection, because workq does not know the "
                          f"setting {', '.join(unknown)}")


def _login(item):
    return str((item.get("author") or {}).get("login") or "ghost")


def _association(item):
    return str(item.get("authorAssociation") or "NONE")


def _time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _history_query(numbers, bodies):
    # The fields are in a fragment, so that each pull request adds little to the query, which
    # goes on a command line and Windows limits that. Text takes time to fetch: ask for none
    # that is not read.
    pulls = "\n".join(f"    pr_{number}: pullRequest(number: {number}) {{ ...history }}"
                      for number in numbers)
    body = "  body\n" if bodies else ""
    return """query History($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
""" + pulls + """
  }
}
fragment history on PullRequest {
  number
  author { login }
""" + body + """  mergedAt
  mergedBy { login }
  comments(first: 50) {
    nodes { author { login } createdAt }
    pageInfo { hasNextPage }
  }
  reviews(first: 50) {
    nodes {
      author { login }
      submittedAt
      comments(first: 50) {
        nodes { createdAt }
        pageInfo { hasNextPage }
      }
    }
    pageInfo { hasNextPage }
  }
  commits(first: 50) {
    nodes { commit { committedDate } }
    pageInfo { hasNextPage }
  }
}
"""


def _nodes(connection, what):
    if not isinstance(connection, dict):
        raise TypeError(f"{what} is not a connection")
    complete = not bool((connection.get("pageInfo") or {}).get("hasNextPage"))
    nodes = connection.get("nodes")
    if not isinstance(nodes, list):
        raise TypeError(f"{what} is not a list")
    return nodes, complete


def _history(number, node):
    comments = node.get("comments") or {}
    reviews = node.get("reviews") or {}
    commits = node.get("commits") or {}
    complete = True
    feedback = []
    comment_nodes, ok = _nodes(comments, "comments")
    complete &= ok
    for comment in comment_nodes:
        feedback.append(HistoryFeedback(
            "comment", _login(comment), _time(comment["createdAt"])))
    review_nodes, ok = _nodes(reviews, "reviews")
    complete &= ok
    for review in review_nodes:
        submitted = review.get("submittedAt")
        if not submitted:
            continue
        times = [_time(submitted)]
        inline_nodes, ok = _nodes(review.get("comments") or {}, "review comments")
        complete &= ok
        for comment in inline_nodes:
            times.append(_time(comment["createdAt"]))
        feedback.append(HistoryFeedback("review", _login(review), max(times)))
    commit_nodes, ok = _nodes(commits, "commits")
    complete &= ok
    commit_times = []
    for item in commit_nodes:
        commit = item["commit"]
        commit_times.append(_time(commit["committedDate"]))
    merged = node.get("mergedAt")
    merged_by = node.get("mergedBy")
    merged_by_login = (merged_by or {}).get("login") if isinstance(merged_by, dict) else None
    body = node.get("body")
    return PullRequestHistory(
        number, _login(node), body if isinstance(body, str) else "",
        _time(merged) if isinstance(merged, str) and merged else None,
        tuple(feedback), tuple(sorted(commit_times)),
        str(merged_by_login) if merged_by_login else None, complete)


def web_url(remote):
    """Return the https address for a remote's address, without any login in it, or None."""
    found = _SERVER_URL.fullmatch(remote) or _SSH_ADDRESS.fullmatch(remote)
    if not found or "." not in found["host"]:
        return None
    return f"https://{found['host']}/{found['owner']}/{found['name']}"


def pushed_repo(repo, remote="origin"):
    """Return the (owner, name) of the GitHub repo that the clone at `repo` pushes to, or None.

    They are read from the URL, so GitHub is not asked. None if that is not the URL of a repo on a
    server, such as the path of a folder.
    """
    return _owner_and_name(_run("git", "-C", repo, "remote", "get-url", "--push", remote).strip())


def _owner_and_name(url):
    found = _SERVER_URL.fullmatch(url) or _SSH_ADDRESS.fullmatch(url)
    return (found["owner"], found["name"]) if found else None


def _url(repo, remote):
    # Name the repo, because gh might choose another remote of the clone.
    return _run("git", "-C", repo, "remote", "get-url", remote).strip()


def _run(*command, input="", env=None):
    try:
        result = subprocess.run(command, input=input, capture_output=True, env=env,
                                encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise GitHubError(f"workq needs `{command[0]}`, which is not installed") from None
    if result.returncode != 0:
        raise GitHubError(f"{' '.join(command[:3])} failed: {result.stderr.strip()}")
    return result.stdout
