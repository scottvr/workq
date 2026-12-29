"""Choose a task and claim it, by the rules under "Choosing a task" in `docs/CLAIMS.md`."""
import secrets
from collections import Counter
from dataclasses import dataclass, field

from workq.claims import (DEFAULT_DEADLINE, DEFAULT_LEASE, TIME_FORMAT, DeadlinePassed, LostRace,
                          NotAvailable, NotOwner, Queue)
from workq.github import GitHubError, PullRequests
from workq.tasks import Task, parse_tasks


@dataclass
class Survey:
    """What one look at the queue and the target branch showed.

    `eligible` lists tasks. `refused` pairs every other unchecked task with the reason, and
    `problems` says what the maintainer needs to settle.
    """

    target: str | None  # None if no work is offered
    base: str | None = None
    eligible: list[Task] = field(default_factory=list)
    refused: list[tuple[Task, str]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def survey(queue, snapshot, pulls, now=None):
    """Sort the unchecked tasks of the target branch into those a worker may claim and the rest."""
    target = queue.target(snapshot)
    if target is None:
        return Survey(None)
    base, source = queue.read_branch(target)
    tasks = parse_tasks(source)
    result = Survey(target, base)
    boxes = Counter(_identity(task) for task in tasks)
    tagged = {task.id for task in tasks if task.id}
    new = []  # untagged tasks without a record

    for task in tasks:
        if task.checked:
            continue
        problem = reason = claim = None
        try:
            claim = snapshot.find(task.heading, task.text, task.id)
        except NotAvailable as error:
            problem = str(error)
        if boxes[_identity(task)] > 1:
            problem = (f"several boxes have the ID {task.id}" if task.id else
                       "several untagged boxes have this heading and text")
        elif claim and not task.id and claim.task in tagged:
            problem = f"its record is {claim.task}, which is the ID of another box"
        if problem:
            reason = problem
            result.problems.append(f"line {task.line}: {problem}")
        elif claim is None:
            if not task.id:
                new.append(task)
        elif claim.state != "released":
            reason = _held(claim, pulls, now)
        if reason:
            result.refused.append((task, reason))
        else:
            result.eligible.append(task)

    if new:
        # Any of these could be the edited text of a task that somebody is working on.
        reason = None
        try:
            lost = _lost(queue, snapshot, target, tasks, pulls)
        except GitHubError as error:
            reason = f"cannot tell whether it is a claimed task that was edited: {error}"
        else:
            if lost:
                reason = ("it may be an edited task, because no box matches the record of "
                          + ", ".join(claim.task for claim in lost))
                result.problems += [f"{claim.task} is {claim.state} by {claim.worker} but no box "
                                    "matches its record" for claim in lost]
        if reason:
            result.eligible = [task for task in result.eligible if task not in new]
            result.refused += [(task, reason) for task in new]
            result.refused.sort(key=lambda refusal: refusal[0].line)
    return result


def claim_task(repo, worker, *, lease=DEFAULT_LEASE, deadline=DEFAULT_DEADLINE, now=None,
               on_lost_race=lambda error: None, on_held=lambda claim, renewed: None):
    """Claim an eligible task at random, from the clone at `repo`, unless `worker` holds one.

    Returns the last survey and the claim, or None for the claim if nothing is eligible. After a
    lost race it looks again, and stays with the same task if that is still free.

    If the worker already holds a task, it gets that claim back, renewed if the claim's deadline
    allows. `on_held` is then called with the claim and whether it was renewed, and the survey is
    None, because neither the target nor GitHub was consulted.
    """
    queue = Queue(repo)
    chosen = None
    while True:
        snapshot = queue.load()
        try:
            held, renewed = _resume(queue, snapshot, worker, lease, now)
        except (LostRace, NotOwner) as error:
            on_lost_race(error)
            continue
        if held:
            on_held(held, renewed)
            return None, held
        found = survey(queue, snapshot, PullRequests(repo), now)
        if not found.eligible:
            return found, None
        same = [task for task in found.eligible if chosen and _identity(task) == _identity(chosen)]
        chosen = same[0] if same else secrets.choice(found.eligible)
        try:
            # The survey found no open pull request for a task whose claim has expired.
            return found, queue.claim(snapshot, chosen.heading, chosen.text, found.base, worker,
                                      task=chosen.id, target=found.target, lease=lease,
                                      deadline=deadline, take_expired=True, now=now)
        except LostRace as error:
            on_lost_race(error)


def _resume(queue, snapshot, worker, lease, now):
    """Return the claim that `worker` holds, or None, and whether it could be renewed.

    There should be at most one. If there are more, one that can be renewed comes first.
    """
    held = [claim for claim in snapshot.claims.values()
            if claim.state == "claimed" and claim.worker == worker]
    for claim in held:
        try:
            return queue.renew(claim.task, claim.attempt, lease=lease, now=now), True
        except DeadlinePassed:
            pass
    return (held[0] if held else None), False


def _identity(task):
    return task.id or (tuple(task.heading), task.text)


def _held(claim, pulls, now):
    """Say why a task whose record is not `released` cannot be taken, or return None."""
    if claim.state == "submitted":
        return f"{claim.task} is submitted as PR {claim.pr}"
    if claim.state == "paused":
        return f"{claim.task} is paused: {claim.reason}"
    if not claim.expired(now):
        return (f"{claim.task} is claimed by {claim.worker} until "
                f"{claim.expires_at.strftime(TIME_FORMAT)}")
    try:
        number = pulls.open_for(claim.task)
    except GitHubError as error:
        return (f"{claim.task} has an expired claim by {claim.worker}, and its pull requests "
                f"cannot be checked: {error}")
    return f"{claim.task} has an expired claim, but PR {number} is open" if number else None


def _lost(queue, snapshot, target, tasks, pulls):
    """Return the unfinished records that no box matches and whose results were not merged."""
    lost = [claim for claim in snapshot.claims.values()
            if claim.state != "released" and not _has_box(claim, tasks)]
    if not lost:
        return []
    # An attempt keeps its target, so its box may be on a branch that no longer takes new work.
    default = queue.default_branch()
    for branch in sorted({claim.target or default for claim in lost} - {target}):
        if queue.has_branch(branch):
            others = parse_tasks(queue.read_branch(branch)[1])
            lost = [claim for claim in lost
                    if (claim.target or default) != branch or not _has_box(claim, others)]
    return [claim for claim in lost if not pulls.merged(claim)]


def _has_box(claim, tasks):
    return any(task.id == claim.task if task.id else
               (tuple(task.heading), task.text) == (claim.heading, claim.text) for task in tasks)
