"""Reject an attempt's pull request, as the maintainer, by the rules under "Finishing" in
`docs/CLAIMS.md`.

The task is freed last. Freed sooner, it could be claimed again while its old pull request is still
open. Each step is skipped if GitHub or the record shows that it was done, so after a failure
anywhere the whole thing can be run again.
"""
import re

from workq.claims import ClaimsError, retrying

_BRANCH = re.compile(r"workq/(wq-[0-9a-f]{8})/(at-[0-9a-f]{8})")


class CannotReject(ClaimsError):
    """The pull request cannot be rejected as things stand. Nothing was changed."""


def reject(queue, pulls, number, reason, *, pause=False, note=lambda message: None):
    """Close pull request `number` and release or pause its task. Return the claim record.

    `note` is told what was already done.
    """
    pull = pulls.get(number)
    snapshot = queue.load()
    state = "paused" if pause else "released"
    claim = next((claim for claim in snapshot.claims.values() if claim.state == "released"
                  and claim.continues is not None and claim.continues.pr == number), None)
    if claim is not None and pull.state != "merged":
        # The task is free and this work is still to be continued, whoever had it last.
        _close(pulls, pull, _comment(claim, reason, pause), note)
        return retrying(lambda: queue.withdraw_handover(claim.task, claim.attempt, number,
                                                        reason, pause=pause))
    claim = owner(snapshot, pull)
    if claim.state in ("paused", "released"):
        return _settled(claim, pull, state, note)
    if claim.state == "claimed":
        # An expired claim can be retaken once its pull request is closed, but a submitted one not.
        retrying(lambda: queue.submit(claim.task, claim.attempt, number))
        note(f"PR {number} had not been recorded for {claim.task}; it is now")

    _close(pulls, pull, _comment(claim, reason, pause), note)
    return retrying(lambda: queue.reject(claim.task, claim.attempt, number, reason, pause=pause))


def _close(pulls, pull, comment, note):
    """Put `comment` on `pull`, unless it is there, and close it, unless it is closed."""
    if comment not in (text.replace("\r\n", "\n").strip() for text in pull.comments):
        pulls.comment(pull.number, comment)
    if pull.state == "open":
        pulls.close(pull.number)
    else:
        note(f"PR {pull.number} was already closed")


def owner(snapshot, pull, verb="reject"):
    """Return the record of the attempt that `pull` came from, or refuse to `verb` it."""
    number = pull.number
    if pull.state == "merged":
        raise CannotReject(f"PR {number} has been merged into {pull.base}: to undo it, open a pull "
                           "request that reverts it, and add a task if the work is still wanted")
    by_hand = (f"close it with `gh pr close {number}`" if pull.state == "open"
               else "it is already closed, so there is nothing to do")
    branch = _BRANCH.fullmatch(pull.branch)
    if pull.fork or not branch:
        raise CannotReject(f"PR {number} is not from a workq attempt, so no task depends on it: "
                           f"{by_hand}")
    task, attempt = branch.groups()
    claim = snapshot.claims.get(task)
    if claim is None:
        raise CannotReject(f"PR {number} is not from a workq attempt, because {task} has no claim "
                           f"record: {by_hand}")
    if claim.attempt != attempt:
        raise CannotReject(f"PR {number} is from {attempt}, but {task} now belongs to "
                           f"{claim.attempt} ({claim.worker}), which this must not disturb: "
                           f"{by_hand}")
    if claim.state == "submitted" and claim.pr != number:
        raise CannotReject(f"{task} is submitted as PR {claim.pr}, not PR {number}: {by_hand}, "
                           f"or {verb} PR {claim.pr}")
    return claim


def _settled(claim, pull, state, note):
    """Return a record that an earlier run, or a person, already released or paused, or refuse."""
    was = f"{claim.task} is already {claim.state} ({claim.reason or 'no reason given'})"
    if pull.state == "open":
        raise CannotReject(f"{was}, so {claim.attempt} no longer owns it: close PR {pull.number} "
                           f"with `gh pr close {pull.number}`")
    if claim.state != state:
        command = {"paused": "pause", "released": "release"}[state]
        raise CannotReject(f"{was}: to change that, run `workq {command} {claim.task} "
                           "--maintainer --reason WHY`")
    note(f"{was} and PR {pull.number} is closed; nothing was changed")
    return claim


def _comment(claim, reason, pause):
    outcome = ("is paused until the maintainer releases it" if pause
               else "is free for another attempt")
    return f"Rejected: {reason}\n\n{claim.task} {outcome}."
