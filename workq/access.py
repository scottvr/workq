"""Explain a push that GitHub refused because the user has no write access to the repo.

GitHub is asked only after such a refusal, so nothing here slows down a push that works.
"""
import re

from workq.github import GitHubError, Repo, invitations, login

_DENIED = re.compile(r"Permission to (\S+?)(?:\.git)? denied to (?!deploy key)([][\w-]+)")
# GitHub also answers so for other reasons, such as an archived repo or a token that is too narrow.
_MAYBE_DENIED = re.compile(r"Write access to repository not granted|returned error: 403")
_CAN_WRITE = ("write", "maintain", "admin")


def push_error(repo, remote, error):
    """Return what to tell the user about a failed push, whose output from Git was `error`.

    That is Git's own message unless write access is what is missing. The words are checked first,
    because Git may push with another login than the one `gh` has: what `gh` may do does not show
    that a protected branch or a broken connection was about access.
    """
    unchanged = f"git push failed: {error}"
    denied = _DENIED.search(error)
    if not denied and not _MAYBE_DENIED.search(error):
        return unchanged
    name, pusher = denied.groups() if denied else (None, None)
    try:
        access = Repo(repo, remote).access()
        name, can_write, page = access.name, access.can_write, f"{access.url}/invitations"
    except GitHubError:
        can_write, page = None, None
    user = _ask(login)
    other = pusher if user and pusher and pusher.lower() != user.lower() else None
    if not (can_write is False or denied and (can_write is None or other)):
        return unchanged

    said = [f"GitHub refused the push: {other or user or pusher or 'your login'} does not have "
            f"write access to {name}. Claiming and submitting tasks need write "
            "access, but not admin access."]
    if user:
        said.append(f"`gh` is logged in as {user}" + (f", but Git pushed as {other}." if other
                                                      else "."))
    else:
        said.append("`gh auth status` shows who you are logged in as.")
    if can_write:
        said.append(f"{user} has write access there, so make Git use that login: over HTTPS, "
                    "`gh auth setup-git` does it.")
        return " ".join(said)
    invitation = next((found for found in _ask(invitations) or ()
                       if found.repo.lower() == name.lower() and found.access in _CAN_WRITE), None)
    if invitation:
        said.append(f"An invitation is waiting for {user or 'you'}: accept it at {invitation.url} "
                    "and run this again.")
    else:
        said.append("An invitation might be waiting to be accepted: look "
                    f"{f'at {page}' if page else 'on GitHub'}. If there is none, ask the project's "
                    "lead for write access.")
    return " ".join(said)


def admin_needed(action):
    """Return why `action` was refused to somebody without admin access."""
    return (f"{action} needs admin access to the GitHub repo, to protect its branches. Only the "
            "project's lead needs that. A worker does not: write access is enough to claim and "
            "submit tasks")


def _ask(question):
    try:
        return question()
    except GitHubError:
        return None
