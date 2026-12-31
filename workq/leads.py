"""Keep a lead's commands to the logins in `[lead]` of the repo's settings.

This prevents mistakes. It is not protection: whoever may write to the repo can still push with Git,
and agents that share a login cannot be told apart.
"""
from workq import settings
from workq.claims import ClaimsError
from workq.github import GitHubError, login

_ASK = "A worker leaves this to a lead"


class LeadError(ClaimsError):
    """The command is a lead's, and this login is not known to be one. Nothing was changed."""


def require(queue, command, instead=_ASK):
    """Refuse `command` unless there is no `[lead]` table or `gh` is logged in as a lead.

    `instead` says what a worker does about it.
    """
    branch, lead = settings.read_lead(queue)
    if lead is None:
        return
    start = f"`{command}` is for this repo's leads"
    if lead.errors:
        raise LeadError(
            f"{start}, but who they are cannot be read:\n" + "\n".join(lead.errors)
            + f'\nTo repair it, give [lead] in {settings.REPO_PATH} a list such as logins = '
              f'["name"], in a pull request to {branch} that you merge on GitHub. {instead}. '
              "Nothing was changed")
    names = ", ".join(lead.logins)
    try:
        name = login()
    except GitHubError as error:
        raise LeadError(
            f"{start}: {names}. Who `gh` is logged in as cannot be found out: {error}\n"
            "Check `gh auth status`, log in with `gh auth login` if needed, and run this again. "
            f"{instead}. Nothing was changed") from error
    if not lead.includes(name):
        raise LeadError(f"{start}: {names}. `gh` is logged in as {name}. {instead}. Nothing was "
                        "changed")
