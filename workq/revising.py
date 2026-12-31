"""Ask for changes to a submitted pull request through the queue and GitHub."""
from workq.claims import ClaimsError, Queue, retrying
from workq.github import GitHubError, PullRequests


class ReviseError(ClaimsError):
    """Changes cannot be requested for that pull request. Nothing was changed."""


def revise(repo, pr, reason):
    """Record a change request for submitted PR `pr` and comment it on GitHub."""
    if not isinstance(reason, str) or not reason.strip():
        raise ReviseError("a reason is required")
    queue = Queue(repo)
    pulls = PullRequests(repo)
    snapshot = queue.load()
    matches = [claim for claim in snapshot.claims.values() if claim.pr == pr]
    if not matches:
        raise ReviseError(f"no claim record names PR {pr}")
    if len(matches) > 1:
        tasks = ", ".join(sorted(claim.task for claim in matches))
        raise ReviseError(f"several claim records name PR {pr}: {tasks}")
    if matches[0].state != "submitted":
        claim = matches[0]
        raise ReviseError(f"PR {pr} belongs to {claim.task}, which is {claim.state}, not submitted")
    try:
        details = pulls.get(pr)
    except GitHubError as error:
        raise ReviseError(f"cannot check PR {pr}: {error}") from error
    if details.state == "merged":
        raise ReviseError(f"PR {pr} was merged, so changes cannot be requested")
    if details.state != "open":
        raise ReviseError(f"PR {pr} was closed without merging, so changes cannot be requested")
    claim = retrying(lambda: queue.revise(pr, reason))
    body = _comment(claim)
    marker = f"<!-- workq-revise {claim.revise.id} -->"
    if not any(marker in str(comment) for comment in details.comments):
        pulls.comment(pr, body)
    return claim


def _comment(claim):
    revision = claim.revise
    return f"{revision.reason}\n\n<!-- workq-revise {revision.id} -->\n"
