"""Hand a submitted task to another worker, who continues the work, as a lead does.

The rules are under "Handing a task over" in `docs/CLAIMS.md`. The pull request stays open until the
next attempt has opened its own, which `workq submit` then closes. The record is changed last, in
one commit with the hold, so after a failure the whole thing can be run again.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from workq import holds, settings
from workq.claims import TIME_FORMAT, Claim, ClaimsError, Handover, LostRace
from workq.rejecting import owner


class CannotHandOver(ClaimsError):
    """The pull request cannot be handed over as things stand. Nothing was changed."""


def hand_over(queue, pulls, number, reason, *, by, worker=None, note=lambda message: None):
    """Release the task of open pull request `number` for another attempt to continue.

    `worker` is who the task is held for, if anyone. Return the claim record.
    """
    pull = pulls.get(number)
    snapshot = queue.load()
    done = next((claim for claim in snapshot.claims.values()
                 if claim.continues is not None and claim.continues.pr == number), None)
    if done is not None and done.continues.taken_over:
        raise CannotHandOver(f"{done.continues.by} took over PR {number}, so there is nothing to "
                             f"hand over; {done.task} is {done.state}. Nothing was changed")
    if done is not None:
        note(f"PR {number} was already handed over, by {done.continues.by}; nothing was changed")
        return done
    claim = owner(snapshot, pull, verb="hand over")
    if claim.state not in ("claimed", "submitted"):
        raise CannotHandOver(f"{claim.task} is {claim.state}, so there is no submitted attempt "
                             "to hand over")
    if pull.state != "open":
        raise CannotHandOver(f"PR {number} is closed, and only an open one can be continued: "
                             f"`workq reject {number} --reason WHY` frees the task")
    config = queue.config(snapshot)
    target = queue.default_branch() if config is None else config["target"]
    if claim.target not in (None, target):
        raise CannotHandOver(f"{claim.task} was claimed from {claim.target}, and work is now "
                             f"offered from {target or 'nowhere'}, so nobody could claim it")
    if claim.state == "claimed":
        # The pull request was opened and never recorded. Record it, as `workq reject` does.
        _retry(lambda: queue.submit(claim.task, claim.attempt, number))
        note(f"PR {number} had not been recorded for {claim.task}; it is now")

    comment = _comment(claim.task, reason, worker)
    if comment not in (text.replace("\r\n", "\n").strip() for text in pull.comments):
        pulls.comment(number, comment)
    return _retry(lambda: _release(queue, claim, number, reason, by, worker))


def _release(queue, claim, number, reason, by, worker):
    snapshot = queue.load()
    current = snapshot.claims.get(claim.task)
    if current is None or (current.attempt, current.state, current.pr) != (
            claim.attempt, "submitted", number):
        raise CannotHandOver(f"{claim.task} is no longer submitted as PR {number} by "
                             f"{claim.attempt}; its record was not changed")
    asked = current.revise
    changes = asked.reason if asked is not None and not asked.answered else None
    handover = Handover(current.attempt, current.worker, number, reason, by, changes)
    released = replace(current, state="released", reason=f"handed over by {by}: {reason}",
                       continues=handover, revise=None)
    config = None
    if worker is not None:
        config = holds.with_hold(queue.config(snapshot), queue.default_branch(), released, worker)
    return queue.hand_over(snapshot, released, config)


def _retry(change):
    while True:
        try:
            return change()
        except LostRace:
            continue


def _comment(task, reason, worker):
    held = f", and is held for {worker}" if worker else ""
    return (f"Handed over: {reason}\n\n{task} is free for another attempt, which continues from "
            f"this pull request{held}. It stays open until the next one is open.")


def offers(queue, claims, pulls, now, pinned=None):
    """Return the Offers among `claims`, by task ID.

    A task is on offer when a request for changes to its open pull request has not been answered for
    the hours in the repo's settings, counted from the request or from the latest commit on the
    branch, whichever is later. `pinned` maps the ID of a task with a "Takeover:" line to the time
    before which it is not offered, or to None if it is not offered at all.
    """
    pinned = pinned or {}
    asked = [claim for claim in claims if claim.state == "submitted"
             and claim.revise is not None and not claim.revise.answered]
    hours = settings.read_takeover(queue) if asked else None
    if hours is None:
        return {}
    tips = queue.results(asked)
    times = queue.commit_times(list(tips.values()))
    found = {}
    for claim in asked:
        pushed = times.get(tips.get(claim.attempt))
        start = max(filter(None, [claim.revise.requested_at, pushed]))
        since = start + timedelta(hours=hours)
        if claim.task in pinned:
            if pinned[claim.task] is None:
                continue
            since = max(since, pinned[claim.task])
        if since <= now and any(number == claim.pr for number, _ in pulls.all_open(claim.task)):
            found[claim.task] = Offer(claim, since, hours)
    return found


@dataclass(frozen=True)
class Offer:
    """A submitted task that another worker may take over."""

    claim: Claim
    since: datetime
    hours: int

    def note(self):
        return (f"on offer since {self.since.strftime(TIME_FORMAT)}: `workq claim "
                f"{self.claim.task}` takes it over")

    def handover(self, worker):
        """Return what the record of the attempt by `worker` continues."""
        reason = f"the request for changes was not answered for {self.hours} hours"
        return Handover(self.claim.attempt, self.claim.worker, self.claim.pr, reason, worker,
                        self.claim.revise.reason, taken_over=True)


def describe(queue, claim):
    """Say what an attempt that continues another one has to know, or return None."""
    handover = claim.continues
    if handover is None:
        return None
    if queue.earlier_ref(claim) is None:
        work = ("Its work can no longer be fetched, so your branch does not have it. Start from "
                "the task.")
    else:
        work = ("`workq start` merges its work into yours. Steps that are already checked were "
                "checked by somebody else: check each before you rely on it.")
    text = (f"This task continues PR #{handover.pr}, by {handover.worker} ({handover.attempt}), "
            f"which {handover.by} {'took over' if handover.taken_over else 'handed over'}: "
            f"{handover.reason}\n{work}")
    if handover.changes:
        text += f"\nThe request for changes that is still open:\n\n{handover.changes}"
    return text
