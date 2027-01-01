"""Watch the queue and report each change as one line, without changing anything."""
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from workq.choosing import survey
from workq.claims import TIME_FORMAT, ClaimsError, Queue
from workq.github import CheckResult, GitHubError, PullRequests
from workq.holds import parse_holds
from workq.status import (AVAILABLE, BLOCKED, CLAIMED, IN_REVIEW, PAUSED, WAITING,
                          read_status)
from workq.tasks import shorten
from workq.visibility import visible

_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
_EVER = datetime(1970, 1, 1, tzinfo=timezone.utc)
_PENDING = {"", "PENDING", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "EXPECTED", "NEW"}


@dataclass(frozen=True)
class Event:
    time: datetime
    kind: str
    data: dict

    def to_data(self):
        return {"time": self.time.strftime(TIME_FORMAT), "event": self.kind, **self.data}

    def line(self):
        body = " ".join(visible(_body(self.kind, self.data)).split())
        return f"{self.time.strftime(TIME_FORMAT)} {body}"


def watch_once(watcher, emit):
    """Look one time and call `emit` with each Event. Return False if something was unreachable."""
    events = watcher.look(_now())
    for event in events:
        emit(event)
    return not watcher.in_outage


def watch_loop(watcher, every, emit):
    """Look now, then every `every` seconds, calling `emit` with each Event."""
    while True:
        for event in watcher.look(_now()):
            emit(event)
        time.sleep(every)


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _fmt(value):
    return value.strftime(TIME_FORMAT)


class Watcher:
    """Compare each successful look with the last one, and report what changed."""

    def __init__(self, repo=".", since=None, worker=None, once=False):
        """With `worker`, report only what concerns the claims of that worker ID. With `once`, the
        one look there will be reports the present state, and all feedback unless `since` is given.
        """
        self.repo = repo
        self.since = since
        self.worker = worker
        self.once = once
        # Feedback written before this is left out. The first look sets it if it is None.
        self.cutoff = _EVER if once and since is None else since
        self.may_write = {}
        self.feedback_seen = set()
        self.revision_seen = set()
        self.offers_seen = set()
        self.queue = Queue(repo)
        self.started = False
        self.status = None  # of the last look, or None if it could not be read
        self.github_ready = False
        self.in_outage = False
        self.last_claims = {}
        self.claim_versions = {}
        self.expired_seen = set()
        self.seen_tasks = set()
        self.config_versions = 0
        self.last_config = None
        self.last_config_holds = set()
        self.pr_states = {}
        self.checks_state = {}
        self.conflicts_seen = set()

    def look(self, now):
        now = now.astimezone(timezone.utc).replace(microsecond=0)
        if self.cutoff is None:
            self.cutoff = now
        try:
            snapshot = self.queue.load()
            config_versions = self.queue.config_history(snapshot)
            current_config = self.queue.config(snapshot)
            if not self.started:
                histories = {task_id: self.queue.history(snapshot, task_id)
                             for task_id in snapshot.claims}
            else:
                histories = {}
                for task_id, claim in snapshot.claims.items():
                    if self.last_claims.get(task_id) != claim:
                        histories[task_id] = self.queue.history(snapshot, task_id)
        except ClaimsError as error:
            return self._failed(now, error)

        pulls = PullRequests(self.repo)
        github_error = None
        results = None
        checks_by_pr = {}
        mergeable_by_pr = {}
        new_feedback = []
        own = None  # the pull requests of the worker's claims, or None for everybody's
        try:
            results = pulls.results()
            open_numbers = [pull.number for pull in results if pull.state == "open"]
            if self.worker is not None:
                own = set(self._owners(snapshot, results))
                open_numbers = [number for number in open_numbers if number in own]
            seen_feedback = {}
            authors = {}
            for number in open_numbers:
                checks_by_pr[number], seen_feedback[number], authors[number], mergeable = (
                    pulls.activity(number))
                mergeable_by_pr[number] = mergeable
            new_feedback = self._new_feedback(
                pulls, self._owners(snapshot, results), open_numbers, seen_feedback, authors)
        except GitHubError as error:
            github_error = error

        try:
            status = (read_status(self.queue, pulls, now, snapshot=snapshot)
                      if self.worker is None else None)  # a worker hears only of its claims
        except GitHubError as error:
            github_error = github_error or error
            status = None
        except ClaimsError as error:
            return self._failed(now, error)
        self.status = status

        if not self.started:
            events = []
            if github_error is None and self.in_outage:
                events.append(Event(now, "recovered", {}))
                self.in_outage = False
            self._baseline(snapshot, status, config_versions, current_config,
                           histories, now)
            if github_error is None and results is not None:
                self._baseline_github(results, checks_by_pr)
            current = []
            if self.worker is not None or self.once:
                current = self._current_events(snapshot, results, checks_by_pr, histories, now)
            if self.worker is None:
                events.append(Event(now, "summary", _summary_data(status, results)))
            else:
                events.append(Event(now, "summary", self._worker_summary(snapshot, results)))
            events += current
            if github_error is None and results is not None:
                events += self._conflict_events(snapshot, results, mergeable_by_pr, now)
            events += self._revise_events(snapshot, results, now)
            if github_error is None:
                events += self._offer_events(snapshot, pulls, now)
                events += self._feedback_events(new_feedback, pulls,
                                                self._owners(snapshot, results), now)
            if github_error is not None and not self.in_outage:
                self.in_outage = True
                events.append(Event(now, "outage", {"reason": _reason(github_error)}))
            return _without_finished_requests(events, results)

        events = []
        if github_error is not None:
            if not self.in_outage:
                self.in_outage = True
                events.append(Event(now, "outage", {"reason": _reason(github_error)}))
        elif self.in_outage:
            events.append(Event(now, "recovered", {}))
            self.in_outage = False

        events += self._queue_events(snapshot, status, config_versions, current_config,
                                     histories, now)
        events += self._revise_events(snapshot, results, now)
        if github_error is None and results is not None:
            if not self.github_ready:
                self._baseline_github(results, checks_by_pr)
                if self.worker is not None:  # GitHub was down at the start: say how checks stand
                    events += self._finished_checks(results, checks_by_pr, snapshot, own, now)
            else:
                events += self._pull_events(results, checks_by_pr, snapshot, own, now)
            events += self._conflict_events(snapshot, results, mergeable_by_pr, now)
            events += self._offer_events(snapshot, pulls, now)
            events += self._feedback_events(new_feedback, pulls,
                                            self._owners(snapshot, results), now)
        return _without_finished_requests(events, results)

    def _concerns(self, *claims):
        """Whether any of these versions of a record is news for whoever is watching."""
        return self.worker is None or any(
            claim is not None and claim.worker == self.worker for claim in claims)

    def _owners(self, snapshot, results):
        """Return {pull request number: (task ID, claim)} for those whose feedback is reported.

        Without a worker, those are the submitted attempts. A worker also hears about a pull request
        that its record does not name yet, or that it has paused.
        """
        if self.worker is None:
            return {claim.pr: (task_id, claim) for task_id, claim in snapshot.claims.items()
                    if claim.state == "submitted"}
        owners = {}
        for task_id, claim in snapshot.claims.items():
            if claim.worker != self.worker or claim.state == "released":
                continue
            if claim.pr is not None:
                owners[claim.pr] = (task_id, claim)
            for pull in results or ():
                if pull.branch == claim.branch:
                    owners[pull.number] = (task_id, claim)
        return owners

    def _worker_summary(self, snapshot, results):
        owned = self._owners(snapshot, results)
        merged = {pull.number for pull in results or () if pull.state == "merged"}
        return {
            "worker": self.worker,
            "claims": sum(1 for claim in snapshot.claims.values() if claim.worker == self.worker
                          and not (claim.state == "submitted" and claim.pr in merged)),
            "open_pull_requests": None if results is None else sum(
                1 for pull in results if pull.state == "open" and pull.number in owned),
        }

    def _current_events(self, snapshot, results, checks_by_pr, histories, now):
        """Report how things stand, for a look that has no earlier one to compare with.

        A claim whose pull request has been merged is finished and left out. With `since`, changes
        written from then on are reported too, even of a claim that somebody else has since taken.
        """
        by_number = {pull.number: pull for pull in results or ()}
        by_branch = {pull.branch: pull for pull in results or ()}
        events = []
        own = set()
        for task_id, claim in sorted(snapshot.claims.items()):
            changed = False
            if self.since is not None:
                previous = None
                for written, version in histories.get(task_id, []):
                    if version is None:
                        continue
                    kind = _claim_change(previous, version)
                    if kind and written >= self.since and self._concerns(previous, version):
                        events.append(Event(now, kind, _claim_data(task_id, version)))
                        changed = True
                    previous = version
            if not self._concerns(claim):
                continue
            pull = by_number.get(claim.pr) or by_branch.get(claim.branch)
            if pull:
                own.add(pull.number)
            merged = pull is not None and pull.state == "merged"
            if merged and self.since is not None and pull.merged_at and (
                    pull.merged_at >= self.since):
                events.append(Event(now, "merged", {
                    "pr": pull.number, "branch": pull.branch, "task": task_id}))
            if not changed and not (merged and claim.state == "submitted"):
                events.append(Event(now, claim.state, _claim_data(task_id, claim)))
            if claim.state == "claimed" and now >= claim.expires_at:
                events.append(Event(now, "expired", _claim_data(task_id, claim)))
        if results is not None:
            events += self._finished_checks(results, checks_by_pr, snapshot,
                                            None if self.worker is None else own, now)
        return events

    def _revise_events(self, snapshot, results, now):
        """Report unanswered change requests, with their whole text, until answered.

        One on a pull request that has been merged or closed is left out. Without `results`, or for a
        pull request that is not among them, nobody can tell, and it is reported.
        """
        finished = _finished(results)
        events = []
        for task_id, claim in sorted(snapshot.claims.items()):
            revision = claim.revise
            if (claim.state != "submitted" or revision is None or revision.answered
                    or claim.pr in finished or not self._concerns(claim)):
                continue
            if not self.once:
                if revision.id in self.revision_seen:
                    continue
                self.revision_seen.add(revision.id)
            events.append(Event(now, "revise", {
                "task": task_id, "attempt": claim.attempt, "worker": claim.worker,
                "pr": claim.pr, "reason": revision.reason, "id": revision.id,
                "requested_at": _fmt(revision.requested_at),
            }))
        return events

    def _offer_events(self, snapshot, pulls, now):
        """Report each task that another worker can now take over."""
        events = []
        if not any(claim.revise is not None and not claim.revise.answered
                   and claim.state == "submitted" and self._concerns(claim)
                   for claim in snapshot.claims.values()):
            return events  # nothing can be on offer, so the target need not be read
        try:
            # The same look as `workq status`, so that only what can be claimed is offered.
            found = survey(self.queue, snapshot, pulls, now).offered.values()
        except (ClaimsError, GitHubError):
            return events  # the next look tries again
        offers = {offer.claim.task: offer for offer in found if self._concerns(offer.claim)}
        for task_id, offer in sorted(offers.items()):
            if not self.once:
                if (task_id, offer.since) in self.offers_seen:
                    continue
                self.offers_seen.add((task_id, offer.since))
            events.append(Event(now, "offered", {
                "task": task_id, "attempt": offer.claim.attempt, "worker": offer.claim.worker,
                "pr": offer.claim.pr, "since": _fmt(offer.since)}))
        return events

    def _finished_checks(self, results, checks_by_pr, snapshot, own, now):
        events = []
        for pull in sorted(results, key=lambda pull: pull.number):
            if pull.state != "open" or (own is not None and pull.number not in own):
                continue
            checks = list(checks_by_pr.get(pull.number, ()))
            if _checks_state(checks)[0]:
                events.append(_checks_event(pull, checks, snapshot, now))
        return events

    def _new_feedback(self, pulls, owners, open_numbers, activity, authors):
        """Return the Feedback to report, on the open pull requests in `owners`.

        A worker is not told what the pull request's own author wrote.
        """
        wanted = {number for number in owners if number in open_numbers}
        if not wanted:
            return []
        found = [item for number in sorted(wanted) for item in activity[number]]
        if self.worker is None:
            found += [item for item in pulls.inline_comments(self.cutoff) if item.pr in wanted]
        else:
            for number in sorted(wanted):
                found += pulls.inline_comments(self.cutoff, number)
            found = [item for item in found
                     if item.author.lower() != authors[item.pr].lower()]
        fresh = [item for item in found
                 if item.time >= self.cutoff and _feedback_key(item) not in self.feedback_seen]
        links = {}
        for number in sorted({item.pr for item in fresh if item.kind == "review"}):
            links[number] = pulls.review_links(number)  # one more call, only for a new review
        resolved = []
        for item in fresh:
            if item.kind == "review":
                known = links[item.pr].get(item.node_id)
                if known is None:
                    if not self.once:
                        continue  # not listed yet: not seen either, so the next look tries again
                    known = None, None  # there is no next look
                item = replace(item, id=known[0], url=known[1])
            resolved.append(item)
        return sorted(resolved, key=lambda item: (item.time, item.kind, item.id or 0))

    def _may_write(self, pulls, user):
        """Return whether `user` may write to the repo, or None if GitHub does not say."""
        if user not in self.may_write:
            try:
                self.may_write[user] = pulls.may_write(user)
            except GitHubError:
                return None  # ask again next time
        return self.may_write[user]

    def _feedback_events(self, feedback, pulls, owners, now):
        events = []
        for item in feedback:
            key = _feedback_key(item)
            if key in self.feedback_seen or item.pr not in owners:
                continue
            self.feedback_seen.add(key)
            task_id, claim = owners[item.pr]
            data = {
                "task": task_id, "attempt": claim.attempt, "worker": claim.worker,
                "pr": item.pr, "author": _plain(item.author),
                "association": _plain(item.association), "type": item.kind,
                "state": _plain(item.state) if item.state else None,
                "written_at": _fmt(item.time.astimezone(timezone.utc)), "id": item.id,
                "url": _plain(item.url) if item.url else None,
                "text": shorten(_plain(item.text), 200),
            }
            if self.worker is not None:
                data["may_write"] = self._may_write(pulls, item.author)
            events.append(Event(now, "feedback", data))
        return events

    def _failed(self, now, error):
        if self.in_outage:
            return []
        self.in_outage = True
        return [Event(now, "outage", {"reason": _reason(error)})]

    def _baseline(self, snapshot, status, config_versions, current_config, histories, now):
        self.started = True
        self.last_claims = dict(snapshot.claims)
        self.claim_versions = {task_id: len(versions) for task_id, versions in histories.items()}
        self.expired_seen = {
            (task_id, claim.attempt, claim.expires_at)
            for task_id, claim in snapshot.claims.items()
            if claim.state == "claimed" and now >= claim.expires_at
        }
        self.seen_tasks = {_task_key(entry) for entry in status.tasks} if status else set()
        self.config_versions = len(config_versions)
        self.last_config = current_config
        self.last_config_holds = {_hold_key(hold) for hold in parse_holds(current_config)}

    def _baseline_github(self, results, checks_by_pr):
        self.pr_states = {pull.number: pull.state for pull in results}
        self.checks_state = {
            number: _checks_state(list(checks))
            for number, checks in checks_by_pr.items()
        }
        self.github_ready = True

    def _queue_events(self, snapshot, status, config_versions, current_config, histories, now):
        events = []

        # Config changes: sprints and holds, in the order the history wrote them.
        previous = self.last_config
        previous_holds = set(self.last_config_holds)
        for _, version in config_versions[self.config_versions:]:
            old_target = previous.get("target") if isinstance(previous, dict) else None
            new_target = version.get("target") if isinstance(version, dict) else None
            if (isinstance(new_target, str) and new_target.startswith("sprint/")
                    and new_target != old_target):
                events.append(Event(now, "sprint-opened", {"sprint": new_target}))
            old_closing = previous.get("closing") if isinstance(previous, dict) else None
            new_closing = version.get("closing") if isinstance(version, dict) else None
            if (isinstance(new_closing, str) and new_closing.startswith("sprint/")
                    and new_closing != old_closing):
                events.append(Event(now, "sprint-closed", {"sprint": new_closing}))
            holds = parse_holds(version)
            keys = {_hold_key(hold) for hold in holds}
            for hold in holds:
                if _hold_key(hold) not in previous_holds:
                    events.append(Event(now, "held", _hold_data(hold)))
            previous = version
            previous_holds = keys
        self.config_versions = len(config_versions)
        self.last_config = current_config
        self.last_config_holds = {_hold_key(hold) for hold in parse_holds(current_config)}

        if self.worker is not None:
            events = []  # sprints and holds are not about a claim

        # Newly published tasks.
        if status is not None:
            for entry in sorted(status.tasks, key=lambda entry: entry.task.line):
                key = _task_key(entry)
                if key not in self.seen_tasks:
                    self.seen_tasks.add(key)
                    events.append(Event(now, "published", {
                        "task": entry.task.id or (entry.claim.task if entry.claim else None),
                        "text": entry.task.text, "heading": list(entry.task.heading),
                        "line": entry.task.line,
                    }))

        # Claim record changes, including several between two looks. Renewals are left out.
        for task_id in sorted(self.last_claims.keys() | snapshot.claims.keys()):
            claim = snapshot.claims.get(task_id)
            if claim is None or self.last_claims.get(task_id) == claim:
                continue
            versions = histories.get(task_id, [])
            start = self.claim_versions.get(task_id, 0)
            previous_claim = self.last_claims.get(task_id)
            for _, version in versions[start:]:
                if version is None:
                    continue
                kind = _claim_change(previous_claim, version)
                if kind and self._concerns(previous_claim, version):
                    events.append(Event(now, kind, _claim_data(task_id, version)))
                previous_claim = version
            self.claim_versions[task_id] = len(versions)
            self.last_claims[task_id] = claim

        # Claims whose lease has run out.
        for task_id, claim in sorted(snapshot.claims.items()):
            if claim.state != "claimed":
                continue
            key = (task_id, claim.attempt, claim.expires_at)
            if (now >= claim.expires_at and key not in self.expired_seen
                    and self._concerns(claim)):
                self.expired_seen.add(key)
                events.append(Event(now, "expired", _claim_data(task_id, claim)))
        return events

    def _conflict_events(self, snapshot, results, mergeable_by_pr, now):
        """Say when a submitted pull request conflicts, so GitHub runs no checks on it."""
        events = []
        owners = self._owners(snapshot, results)
        for pull in sorted(results, key=lambda item: item.number):
            if pull.state != "open" or str(
                    mergeable_by_pr.get(pull.number) or "").upper() != "CONFLICTING":
                continue
            owner = owners.get(pull.number)
            if owner is None or owner[1].state != "submitted":
                continue
            if not self.once and pull.number in self.conflicts_seen:
                continue
            if not self.once:
                self.conflicts_seen.add(pull.number)
            task_id, claim = owner
            events.append(Event(now, "conflict", {
                "pr": pull.number, "task": task_id, "branch": pull.branch,
                "target": claim.target,
            }))
        if not self.once:
            # GitHub says UNKNOWN for a while after each push to the target: that solves nothing.
            still_open = {pull.number for pull in results if pull.state == "open"}
            self.conflicts_seen = {
                number for number in self.conflicts_seen & still_open
                if str(mergeable_by_pr.get(number) or "").upper() != "MERGEABLE"}
        return events

    def _pull_events(self, results, checks_by_pr, snapshot, own, now):
        events = []
        # Newly merged pull requests.
        for pull in sorted(results, key=lambda pull: pull.number):
            previous_state = self.pr_states.get(pull.number)
            if (pull.state == "merged" and previous_state != "merged"
                    and (own is None or pull.number in own)):
                task_id = _task_from_branch(pull.branch, snapshot.claims)
                events.append(Event(now, "merged", {
                    "pr": pull.number, "branch": pull.branch, "task": task_id,
                }))
        self.pr_states = {pull.number: pull.state for pull in results}

        # Pull requests whose checks have all finished.
        open_numbers = {pull.number for pull in results if pull.state == "open"}
        for number in list(self.checks_state):
            if number not in open_numbers:
                del self.checks_state[number]
        for pull in sorted((pull for pull in results if pull.state == "open"),
                           key=lambda pull: pull.number):
            checks = list(checks_by_pr.get(pull.number, ()))
            finished, signature = _checks_state(checks)
            previous = self.checks_state.get(pull.number)
            if finished and (previous is None or not previous[0] or previous[1] != signature):
                if own is None or pull.number in own:
                    events.append(_checks_event(pull, checks, snapshot, now))
            self.checks_state[pull.number] = (finished, signature)
        return events


def _finished(results):
    """Return the numbers of the pull requests known to be merged or closed."""
    return {pull.number for pull in results or () if pull.state != "open"}


def _without_finished_requests(events, results):
    """Take change requests off the records of claims whose pull request is finished."""
    finished = _finished(results)
    for event in events:
        request = event.data.get("revise")
        if request and not request["answered"] and event.data["pr"] in finished:
            event.data["revise"] = None
    return events


def _checks_event(pull, checks, snapshot, now):
    return Event(now, "checks-finished", {
        "pr": pull.number, "branch": pull.branch,
        "task": _task_from_branch(pull.branch, snapshot.claims),
        "checks": [{"name": check.name, "result": check.result, "url": check.url}
                   for check in checks],
    })


def _plain(value):
    """Text from GitHub with every control character replaced, so that it cannot steer a terminal.
    """
    return _UNSAFE.sub(" ", str(value))


def _feedback_key(item):
    return item.kind, item.node_id or item.id


def _reason(error):
    return " ".join(str(error).split()) or "cannot reach the queue or GitHub"

def _summary_data(status, results):
    counts = {state: 0 for state in (AVAILABLE, CLAIMED, IN_REVIEW, PAUSED, WAITING, BLOCKED)}
    if status is not None:
        for entry in status.tasks:
            counts[entry.state] = counts.get(entry.state, 0) + 1
    return {
        "target": status.target if status else None,
        "base": status.base if status else None,
        "total": len(status.tasks) if status else 0,
        "tasks": counts,
        "other_targets": len(status.elsewhere) if status else 0,
        "holds": len(status.holds) if status else 0,
        "open_pull_requests": None if results is None else sum(
            1 for pull in results if pull.state == "open"),
    }


def _task_key(entry):
    if entry.task.id:
        return ("id", entry.task.id)
    return ("box", tuple(entry.task.heading), entry.task.text)


def _hold_key(hold):
    return (hold.task, tuple(hold.heading), hold.text, hold.worker, hold.expires_at)


def _hold_data(hold):
    return {"task": hold.task, "text": hold.text, "heading": list(hold.heading),
            "worker": hold.worker, "expires_at": _fmt(hold.expires_at)}


def _task_from_branch(branch, claims):
    parts = branch.split("/")
    if len(parts) >= 2 and parts[0] == "workq":
        return parts[1]
    for task_id, claim in claims.items():
        if claim.branch == branch:
            return task_id
    return None


def _claim_data(task_id, claim):
    return {
        "task": task_id, "text": claim.text, "worker": claim.worker,
        "attempt": claim.attempt, "state": claim.state, "branch": claim.branch,
        "target": claim.target, "pr": claim.pr, "reason": claim.reason,
        "expires_at": _fmt(claim.expires_at),
        "revise": claim.revise.to_data() if claim.revise is not None else None,
    }


def _claim_change(previous, current):
    """Return the event kind for a claim record transition, or None for a renewal."""
    if previous is None:
        return current.state if current.state in ("claimed", "submitted", "paused", "released") \
            else None
    same_claim = (previous.state == current.state and previous.attempt == current.attempt
                  and previous.worker == current.worker and previous.pr == current.pr)
    if same_claim:
        return None
    if current.state in ("claimed", "submitted", "paused", "released"):
        return current.state
    return None


def _checks_state(checks):
    signature = tuple((check.name, check.result) for check in checks)
    finished = bool(checks) and all(check.result.upper() not in _PENDING for check in checks)
    return finished, signature


def _body(kind, data):
    if kind == "summary" and "worker" in data:
        pulls = data["open_pull_requests"]
        pulls = "open pull requests unknown" if pulls is None else f"{pulls} open pull requests"
        return f"watching worker {data['worker']}; {data['claims']} claims; {pulls}"
    if kind == "summary":
        target = data["target"] or "none"
        parts = [f"watching target {target}"]
        if data["base"]:
            parts.append(f"at {data['base'][:12]}")
        counts = ", ".join(f"{count} {state}"
                           for state, count in data["tasks"].items() if count)
        parts.append(f"{data['total']} tasks" + (f" ({counts})" if counts else ""))
        if data["other_targets"]:
            parts.append(f"{data['other_targets']} on other targets")
        parts.append(f"{data['holds']} holds")
        if data["open_pull_requests"] is None:
            parts.append("open pull requests unknown")
        else:
            parts.append(f"{data['open_pull_requests']} open pull requests")
        return "; ".join(parts)
    if kind == "published":
        return f"published: {_label(data)} — {shorten(data['text'], 100)}"
    if kind == "claimed":
        return f"claimed: {_label(data)} by {data['worker']} ({data['attempt']})"
    if kind == "submitted":
        return (f"submitted: {_label(data)} as PR {data['pr']} by {data['worker']} "
                f"({data['attempt']})")
    if kind == "merged":
        task = f" for {data['task']}" if data.get("task") else ""
        return f"merged: PR {data['pr']}{task} ({data['branch']})"
    if kind == "paused":
        reason = f": {data['reason']}" if data.get("reason") else ""
        return f"paused: {_label(data)} by {data['worker']}{reason}"
    if kind == "released":
        reason = f": {data['reason']}" if data.get("reason") else ""
        return f"released: {_label(data)}{reason}"
    if kind == "held":
        return (f"held: {_label(data)} for {data['worker']} until {data['expires_at']} "
                f"({shorten(data['text'], 80)})")
    if kind == "expired":
        return f"expired: claim on {_label(data)} by {data['worker']} ({data['attempt']})"
    if kind == "conflict":
        target = f" {data['target']}" if data.get("target") else ""
        return (f"conflict: PR {data['pr']} for {_label(data)} conflicts with its target{target}; "
                "GitHub does not run checks on it until the conflict is solved")
    if kind == "revise":
        return (f"changes requested: {_label(data)} ({data['attempt']}, {data['worker']}, "
                f"PR {data['pr']}, request {data['id']}): {data['reason']}")
    if kind == "checks-finished":
        checks = ", ".join(f"{check['name']} {check['result']}" for check in data["checks"])
        task = f" for {data['task']}" if data.get("task") else ""
        return f"checks finished: PR {data['pr']}{task}: {checks}"
    if kind == "offered":
        return (f"on offer: {_label(data)} (PR {data['pr']}, {data['worker']}) since "
                f"{data['since']}, because a request for changes is not answered")
    if kind == "sprint-opened":
        return f"sprint opened: {data['sprint']}"
    if kind == "sprint-closed":
        return f"sprint closed: {data['sprint']}"
    if kind == "feedback":
        what = {"comment": "commented", "review-comment": "commented inline",
                "review": f"reviewed ({data['state']})"}.get(data["type"], data["type"])
        text = f": {data['text']}" if data["text"] else ""
        access = ""
        if "may_write" in data:
            access = {True: ", has write access", False: ", no write access",
                      None: ", write access unknown"}[data["may_write"]]
        return (f"feedback: PR {data['pr']} for {data['task']} ({data['attempt']}, "
                f"{data['worker']}): {data['author']} ({data['association']}{access}) {what}{text} "
                f"{data['url'] or ''}")
    if kind == "outage":
        return f"outage: {data['reason']}"
    if kind == "recovered":
        return "recovered: the queue and GitHub are reachable again"
    return kind


def _label(data):
    if data.get("task"):
        return data["task"]
    text = data.get("text", "")
    return repr(shorten(text, 60))
