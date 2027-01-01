"""Choose a task and claim it, by the rules under "Choosing a task" in `docs/CLAIMS.md`."""
import secrets
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from workq.claims import (DEFAULT_DEADLINE, DEFAULT_LEASE, TIME_FORMAT, ClaimsError,
                          DeadlinePassed, LostRace, NotAvailable, NotOwner, Queue)
from workq import floors, handing_over, holds, pins, settings
from workq.completed import COMPLETED
from workq.github import GitHubError, PullRequests
from workq.needs import check_needs
from workq.tasks import Task, matching, parse_tasks, shorten, task_name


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
    tasks: list[Task] = field(default_factory=list)  # every box, checked or not
    records: dict = field(default_factory=dict)  # by the line of its box, each record in use
    unclear: set[int] = field(default_factory=set)  # lines of the boxes among the problems
    waiting: set[int] = field(default_factory=set)  # lines of the boxes that wait for others
    closing: str | None = None  # the closed sprint, when target is null because of one
    holds: dict = field(default_factory=dict)  # by line of the box, the hold that covers it
    active_holds: list = field(default_factory=list)  # every hold that has not expired
    too_old: set[int] = field(default_factory=set)  # lines of the boxes that need a newer workq
    offered: dict = field(default_factory=dict)  # by line of the box, the Offer to take it over


def survey(queue, snapshot, pulls, now=None):
    """Sort the unchecked tasks of the target branch into those a worker may claim and the rest."""
    config = queue.config(snapshot)
    target = queue.default_branch() if config is None else config["target"]
    active = holds.active_holds(config, now)
    if target is None:
        return Survey(None, closing=(config or {}).get("closing"), active_holds=active)
    base, source = queue.read_branch(target)
    tasks = parse_tasks(source)
    result = Survey(target, base, tasks=tasks, active_holds=active)
    boxes = Counter(_identity(task) for task in tasks)
    boxes.update(step.id for task in tasks for step in task.steps if step.id)
    tagged = {task.id for task in tasks if task.id}
    new = []  # untagged tasks without a record
    waiting, unmet = check_needs(
        tasks, snapshot, lambda: parse_tasks(queue.read_file(base, COMPLETED) or ""))
    owned = _step_records(queue, snapshot, target, tasks)

    for task in tasks:
        if task.checked:
            if task.unchecked():
                result.problems.append(f"line {task.line}: {task.problems()[0]}")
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
        problem = "; ".join(filter(None, [problem, *task.problems(), *owned.get(task.line, ())]))
        if claim and (task.id or claim.task not in tagged):
            result.records[task.line] = claim
        if not problem and claim and claim.state != "released":
            reason = _held(claim, pulls, now)
        if not reason:  # what a task needs does not matter while somebody has it
            unread = [f"line {line}: {message}" for line, message in floors.unreadable(task)]
            problem = problem or "; ".join(filter(None, [unmet.get(task.line), *unread]))
        if problem:
            reason = problem
            result.unclear.add(task.line)
            result.problems.append(f"line {task.line}: {problem}")
        elif not reason and task.line in waiting:
            reason = waiting[task.line]
            result.waiting.add(task.line)
        elif claim is None and not task.id:
            new.append(task)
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
                reason = ("it might be an edited task, because no box matches the record of "
                          + ", ".join(claim.task for claim in lost))
                result.problems += [describe_lost(claim) for claim in lost]
        if reason:
            result.eligible = [task for task in result.eligible if task not in new]
            result.refused += [(task, reason) for task in new]
            result.refused.sort(key=lambda refusal: refusal[0].line)
    _find_offers(result, queue, pulls, now)
    for task in tasks:
        if task.checked:
            continue
        claim = result.records.get(task.line)
        hold = next((item for item in active if item.matches(task, claim)), None)
        if hold is not None:
            result.holds[task.line] = hold
    return result


def _find_offers(found, queue, pulls, now):
    """Note which refused tasks another worker may take over, and say so in their reasons."""
    claims = {line: claim for line, claim in found.records.items()
              if line not in found.unclear and claim.target in (None, found.target)}
    pinned = {}
    for task in found.tasks:
        has_pin, start = pins.not_before(task)
        if has_pin and task.line in claims:
            pinned[claims[task.line].task] = start
    try:
        offers = handing_over.offers(queue, claims.values(), pulls,
                                     now or datetime.now(timezone.utc), pinned)
    except GitHubError:
        return  # nobody can tell that the pull request is still open
    found.offered = {line: offers[claim.task] for line, claim in claims.items()
                     if claim.task in offers}
    found.refused = [(task, f"{reason}; {found.offered[task.line].note()}"
                      if task.line in found.offered else reason)
                     for task, reason in found.refused]


def _apply_offers(found, worker):
    """Move the tasks on offer to `found.eligible`, except those of `worker` itself."""
    offered = [task for task, _ in found.refused
               if (offer := found.offered.get(task.line)) and offer.claim.worker != worker]
    found.eligible = sorted(found.eligible + offered, key=lambda task: task.line)
    found.refused = [(task, reason) for task, reason in found.refused if task not in offered]


def claim_task(repo, worker, *, task=None, lease=DEFAULT_LEASE, deadline=DEFAULT_DEADLINE,
               now=None, worker_version=None, on_lost_race=lambda error: None,
               on_held=lambda claim, renewed: None, on_refused=lambda message: None, queue=None):
    """Claim an eligible task from the clone at `repo`, unless `worker` holds one.

    Without `task`, pick at random. With `task`, claim the one unchecked task named by its ID, its
    name in parentheses, or the start of its text, provided exactly one matches. A task that
    cannot be claimed is reported through `on_refused`, and nothing else is claimed.

    Returns the last survey and the claim, or None for the claim if nothing is eligible. After a
    lost race it looks again, and stays with the same task if that is still free.

    A task that asks for a later version than `worker_version`, by default this copy's, is not
    eligible. The survey's `too_old` has its line.

    If the worker already holds a task, it gets that claim back, renewed if the claim's deadline
    allows. `on_held` is then called with the claim and whether it was renewed, and the survey is
    None, because neither the target nor GitHub was consulted. A named claim by a worker that
    holds a different task is refused through `on_refused` and changes nothing.
    """
    queue = queue or Queue(repo)
    chosen = None
    lost = None
    while True:
        snapshot = queue.load()
        held = [claim for claim in snapshot.claims.values()
                if claim.state == "claimed" and claim.worker == worker]
        if held:
            if task is not None:
                matching_held = _matching_held(queue, snapshot, held, task)
                if not matching_held:
                    on_refused(f"you already hold {held[0].task}, not {task!r}; nothing was "
                               "changed")
                    return None, None
                held = matching_held
            try:
                resumed, renewed = _resume(queue, held, lease, now, worker_version)
            except (LostRace, NotOwner) as error:
                on_lost_race(error)
                continue
            on_held(resumed, renewed)
            return None, resumed
        found = survey(queue, snapshot, PullRequests(repo), now)
        if found.offered and (task is not None or settings.read_take_over()):
            _apply_offers(found, worker)
        _apply_floors(found, worker_version)
        _apply_holds(found, worker)
        if task is None:
            _skip_failed(found, queue, snapshot, worker)
        if lost is not None:
            same = [item for item in found.eligible
                    if chosen and _identity(item) == _identity(chosen)]
            lost.same_task = bool(same)
            lost.choose_another = task is None
            on_lost_race(lost)
            lost = None
            if same:
                chosen = same[0]
            elif task is not None:
                on_refused(_refusal(found, chosen, task))
                return found, None
            else:
                chosen = None
        if found.target is None:
            return found, None
        if chosen is None:
            if task is not None:
                matches = named(found, task)
                if not matches:
                    on_refused(f"no unchecked task matches {task!r}")
                    return found, None
                if len(matches) > 1:
                    places = ", ".join(str(item.line) for item in matches)
                    on_refused(f"several unchecked tasks match {task!r}: lines {places}")
                    return found, None
                chosen = matches[0]
                if chosen not in found.eligible:
                    on_refused(_refusal(found, chosen, task))
                    return found, None
            else:
                if not found.eligible:
                    return found, None
                reserved = [item for item in found.eligible
                            if (hold := found.holds.get(item.line)) is not None
                            and hold.allows(worker)]
                chosen = secrets.choice(reserved or found.eligible)
        chosen_id = chosen.id
        if chosen_id is None:
            record = found.records.get(chosen.line)
            chosen_id = record.task if record else None
        hold = found.holds.get(chosen.line)
        change = (lambda configuration: holds.remove_hold(configuration, hold)) if hold else None
        offer = found.offered.get(chosen.line)
        try:
            # The survey found no open pull request for a task whose claim has expired.
            return found, queue.claim(snapshot, chosen.heading, chosen.text, found.base, worker,
                                      task=chosen.id, target=found.target, lease=lease,
                                      deadline=deadline, take_expired=True, now=now,
                                      change_config=change, worker_version=worker_version,
                                      takeover=offer.handover(worker) if offer else None)
        except LostRace as error:
            error.task = chosen.text
            error.task_id = chosen_id
            lost = error


def _apply_floors(found, worker_version):
    """Remove tasks that ask for a later workq from `found.eligible`, and say how to update."""
    eligible = []
    for task in found.eligible:
        reason = floors.refusal(floors.minimum(task), worker_version)
        if reason is None:
            eligible.append(task)
        else:
            found.refused.append((task, reason))
            found.too_old.add(task.line)
    if found.too_old:
        found.eligible = eligible
        found.refused.sort(key=lambda refusal: refusal[0].line)


def _apply_holds(found, worker):
    """Remove tasks held for someone else from `found.eligible`, with the hold as the reason."""
    eligible = []
    for task in found.eligible:
        hold = found.holds.get(task.line)
        if hold is None or hold.allows(worker):
            eligible.append(task)
        else:
            found.refused.append((task, hold.reason()))
    if len(eligible) != len(found.eligible):
        found.eligible = eligible
        found.refused.sort(key=lambda refusal: refusal[0].line)


def _skip_failed(found, queue, snapshot, worker):
    """Move tasks that `worker` already failed before out of `found.eligible` into `found.refused`."""
    record_ids = set()
    for task in found.eligible:
        record = found.records.get(task.line)
        record_id = task.id or (record.task if record else None)
        if record_id is not None and record_id in snapshot.claims:
            record_ids.add(record_id)
    histories = queue.histories(snapshot, sorted(record_ids)) if record_ids else {}
    eligible, skipped = [], []
    for task in found.eligible:
        reason = _failed_before(snapshot, found, task, worker, histories)
        if reason:
            skipped.append((task, reason))
        else:
            eligible.append(task)
    if skipped:
        found.eligible = eligible
        found.refused += skipped
        found.refused.sort(key=lambda refusal: refusal[0].line)


def _failed_before(snapshot, found, task, worker, histories):
    """Say why `worker` should not randomly retake `task`, from its record's history, or None.

    A paused attempt and a rejected submitted attempt count. An attempt that only expired does
    not, and another worker's failures do not.
    """
    record = found.records.get(task.line)
    record_id = task.id or (record.task if record else None)
    if record_id is None or record_id not in snapshot.claims:
        return None
    submitted, paused, rejected = set(), False, False
    for _, claim in histories.get(record_id, ()):
        if claim is None or claim.worker != worker:
            continue
        if claim.state == "submitted":
            submitted.add(claim.attempt)
        elif claim.state == "released" and claim.attempt in submitted and not claim.handed_over:
            rejected = True
        elif claim.state == "paused":
            if claim.attempt in submitted:
                rejected = True
            else:
                paused = True
    if rejected and paused:
        return f"{worker} paused or was rejected on an earlier attempt at this task"
    if rejected:
        return f"{worker} was rejected on an earlier attempt at this task"
    if paused:
        return f"{worker} paused this task on an earlier attempt"
    return None


def _resume(queue, held, lease, now, worker_version=None):
    """Renew the claim that a worker holds, if its deadline allows.

    `held` are the worker's claimed records. There should be at most one. If there are more, one
    that can be renewed comes first.
    """
    for claim in held:
        try:
            return queue.renew(claim.task, claim.attempt, lease=lease, now=now,
                               worker_version=worker_version), True
        except DeadlinePassed:
            pass
    return held[0], False


def _names_claim(claim, query):
    """Whether `query`, as a task name or text, names the task of `claim`."""
    name = task_name(claim.text)
    return (query == claim.task
            or (name is not None and query in (name, f"({name})"))
            or claim.text.startswith(query))


def _matching_held(queue, snapshot, held, query):
    """Return the claims among `held` that `query` names.

    If `query` exactly names one unchecked box on the target branch, only a claim for that box
    answers it; a claim whose text merely starts with `query` is a different task. Otherwise the
    old rule applies: an ID, name or start of the claim's text names it.
    """
    exact = _exact_on_target(queue, snapshot, query)
    if exact is not None:
        if len(exact) == 1:
            return [claim for claim in held if _claim_is_for(claim, exact[0])]
        if len(exact) > 1:
            return []
    return [claim for claim in held if _names_claim(claim, query)]


def _claim_is_for(claim, item):
    """Whether `claim` is the record of the unchecked task `item`."""
    if item.id is not None:
        return claim.task == item.id
    return list(claim.heading) == item.heading and claim.text == item.text


def _exact_on_target(queue, snapshot, query):
    """Return the boxes on the target branch that `query` names exactly, or None if unreadable."""
    try:
        target = queue.target(snapshot)
        if target is None:
            return None
        _, source = queue.read_branch(target)
    except ClaimsError:
        return None
    tasks = parse_tasks(source)
    records = {}
    for item in tasks:
        try:
            claim = snapshot.find(item.heading, item.text, item.id)
        except NotAvailable:
            continue
        if claim is not None:
            records[item.line] = claim
    exact, _ = _matches_over(tasks, records, query)
    return exact


def named(found, query):
    """Return every unchecked task in `found` that `query` can name."""
    return _named_over(found.tasks, found.records, query)


def _named_over(tasks, records, query):
    """Return the unchecked tasks that `query` names, preferring an exact match if unique.

    An ID, a task name, or the whole text can name a task exactly. If exactly one unchecked box
    matches exactly, it wins over any other box whose text starts with `query`. Otherwise the old
    rules apply, and more than one match is still refused by the caller.
    """
    exact, prefixed = _matches_over(tasks, records, query)
    if len(exact) == 1:
        return exact
    return exact + prefixed


def _matches_over(tasks, records, query):
    """Split the unchecked boxes that `query` names into exact matches and text prefixes."""
    exact, prefixed = [], []
    for item in tasks:
        if item.checked:
            continue
        record = records.get(item.line)
        ids = {item.id} if item.id else set()
        if record is not None:
            ids.add(record.task)
        name = item.name
        if (query in ids
                or (name is not None and query in (name, f"({name})"))
                or item.text == query):
            exact.append(item)
        elif item.text.startswith(query):
            prefixed.append(item)
    return exact, prefixed


def _refusal(found, chosen, query):
    """Say why the task that `query` named cannot be claimed after a race was lost or refused."""
    for item, reason in found.refused:
        if chosen is not None and _identity(item) == _identity(chosen):
            return f"line {item.line}, {shorten(item.text)!r}: {reason}"
    matches = named(found, query)
    if len(matches) == 1:
        item = matches[0]
        for refused, reason in found.refused:
            if refused.line == item.line:
                return f"line {item.line}, {shorten(item.text)!r}: {reason}"
        return f"line {item.line}, {shorten(item.text)!r}: it cannot be claimed"
    if len(matches) > 1:
        places = ", ".join(str(item.line) for item in matches)
        return f"several unchecked tasks match {query!r}: lines {places}"
    return f"no unchecked task matches {query!r}"


def _step_records(queue, snapshot, target, tasks):
    """Return what to report of steps that have a claim record, by the line of their task.

    Somebody claimed such a step as a task, perhaps before it was nested. A step may also read the
    same as an earlier task, whose ID is on another box or in COMPLETED.md.
    """
    found = [(task, step, claim) for task in tasks if not task.checked for step in task.steps
             for claim in snapshot.claims.values()
             if not step.id and (list(claim.heading), claim.text) == (task.heading, step.text)]
    if not found:
        return {}
    others = {task.id for task in tasks} | _moved(queue, target)
    reports = {}
    for task, step, claim in found:
        if claim.task not in others:
            reports.setdefault(task.line, []).append(
                f"its step on line {step.line} has a claim record of its own, {claim.task}")
    return reports


def _moved(queue, branch):
    """Return the IDs of the tasks in COMPLETED.md on `branch`."""
    completed = queue.read_file(queue.fetch_branch(branch), COMPLETED)
    return {task.id for task in parse_tasks(completed or "")}


def _identity(task):
    return task.id or (tuple(task.heading), task.text)


def _held(claim, pulls, now):
    """Say why a task whose record is not `released` cannot be taken, or return None."""
    if claim.state == "submitted":
        reason = f"{claim.task} is submitted as PR {claim.pr}"
        if claim.revise is not None and not claim.revise.answered:
            reason += f"; changes requested: {claim.revise.reason}"
        return reason
    if claim.state == "paused":
        return f"{claim.task} is paused: {claim.reason}"
    if not claim.expired(now):
        return (f"{claim.task} is claimed by {claim.worker} until "
                f"{claim.expires_at.strftime(TIME_FORMAT)}")
    try:
        # A pull request that the task continues was left open for the next attempt to close.
        continued = claim.continues.pr if claim.continues is not None else None
        number = pulls.open_for(claim.task, skip=continued)
    except GitHubError as error:
        return (f"{claim.task} has an expired claim by {claim.worker}, and its pull requests "
                f"cannot be checked: {error}")
    return f"{claim.task} has an expired claim, but PR {number} is open" if number else None


def _lost(queue, snapshot, target, tasks, pulls):
    """Return the unfinished records that no box matches and whose results were not merged."""
    _, lost = without_box(queue, snapshot, target, tasks)
    return [claim for claim in lost if not pulls.merged(claim)]


def describe_lost(claim):
    return f"{claim.task} is {claim.state} by {claim.worker} but no box matches its record"


def without_box(queue, snapshot, target, tasks):
    """Sort the unreleased records that match none of `tasks`, the boxes of `target`.

    Returns those with a box on their own target, each as a pair with that box, and then those
    without one. A record of a step is in neither, because `survey` reports it. Tasks that were
    moved to COMPLETED.md are left out, but not every merged result.
    """
    lost = [claim for claim in snapshot.claims.values()
            if claim.state != "released" and not _box(claim, tasks)
            and not any(_is_for_step(claim, task) for task in tasks if not task.checked)]
    elsewhere = []
    if not lost:
        return elsewhere, lost
    # An attempt keeps its target, so its box may be on a branch that no longer takes new work.
    default = queue.default_branch()
    moved = _moved(queue, target or default)
    lost = [claim for claim in lost if claim.task not in moved]
    for branch in sorted({claim.target or default for claim in lost} - {target}):
        if queue.has_branch(branch):
            others = parse_tasks(queue.read_branch(branch)[1])
            found = [(claim, _box(claim, others)) for claim in lost
                     if (claim.target or default) == branch]
            elsewhere += [(claim, box) for claim, box in found if box]
            lost = [claim for claim in lost if (claim, None) in found
                    or (claim.target or default) != branch]
    return elsewhere, lost


def _box(claim, tasks):
    """Return the first box that `claim` is the record of, or None."""
    return next(iter(matching(tasks, claim.task, claim.heading, claim.text)), None)


def _is_for_step(claim, task):
    return any(step.id == claim.task if step.id else
               (task.heading, step.text) == (list(claim.heading), claim.text)
               for step in task.steps)
