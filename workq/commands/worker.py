"""`workq worker`: work through the queue with the operator's own agent."""
import argparse
import contextlib
import os
import sys
from datetime import datetime, timedelta, timezone

from workq import (agents, claims, handing_over, limits, looping, presence, settings,
                   standing, starting, versioning, working)
from workq.commands import claim, reporting_errors, text
from workq.github import GitHubError, PullRequests, login
from workq.visibility import say, to_json

OPEN = ("claimed", "submitted", "paused")


def register(subparsers):
    parser = subparsers.add_parser(
        "worker", help="work through the queue with your own agent",
        description="Claim a task, or resume the one the worker ID holds, make its checkout as "
                    "`workq start` does, and run there the command of the [worker] table in your "
                    "own settings file, or the one that [worker.commands] gives the worker ID, "
                    "with a prompt on its standard input. While it runs, the "
                    "work is saved every save_every minutes and the claim renewed; after "
                    "minutes_per_task it is ended. A claim that the agent neither submitted nor "
                    "paused is then paused with the reason. Then it goes on to the next task, and "
                    "while there is none it looks again every look_every minutes (default "
                    f"{settings.WORKER_DEFAULTS['look_every']}). A change request on one "
                    "of its pull requests comes before a new task. Ctrl-C once finishes the task "
                    "at hand and then stops; twice stops the agent too. Three runs in a row "
                    "without a submission stop it. The agent has your rights on this machine: "
                    "nothing isolates it. No more than tasks_per_day runs start on one local day, "
                    "counted for all your workers and repos on this machine, and none outside "
                    "hours: then it says so and waits, or with --once it ends.")
    parser.add_argument("--once", action="store_true",
                        help="do one task, then stop; exit with status "
                             f"{claim.NOTHING_ELIGIBLE} if none can be claimed or a limit is "
                             "reached")
    parser.add_argument("--status", action="store_true",
                        help="show today's runs, the limits, what runs now and which workers are "
                             "up on this machine, and change nothing")
    parser.add_argument("--json", action="store_true",
                        help="with --status, print the same facts as JSON")
    parser.add_argument("--worker", type=text, metavar="ID",
                        help="the worker ID (default: your GitHub login and a random part, kept "
                             "for this clone)")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = ["--status"]
    parser.workq_overview = 3


@reporting_errors
def run(args):
    if args.status:
        return _status(args.json)
    if args.json:
        raise working.CannotWork("--json goes with --status")
    if agents.ATTEMPT in os.environ:
        raise working.CannotWork(f"{agents.ATTEMPT} is set, so this already runs for an agent, "
                                 "and an agent does not start a worker")
    queue = claims.Queue(".")
    queue.check_clone()
    current = settings.build_settings(queue)
    worker = working.settings_of(current)
    root = starting.project_root(".")

    def command_of(name):
        return working.find_program(working.command_of(worker, name))

    # Only the worker ID can change the command. Where it cannot, or is given, a missing program
    # is said before GitHub is asked who you are.
    known = args.worker is not None or not worker.values["commands"]
    command = command_of(args.worker) if known else None

    def used():
        return {record.worker for record in queue.load().claims.values() if record.state in OPEN}

    def runner_for(name):
        return _Runner(root, name, command or command_of(name), worker, looping.Stop(_note),
                       hide=current.chat_secrets)

    if args.once:
        try:
            with limits.reserve(worker.values) as counted:
                with working.worker_id(root, args.worker, login, used) as name, \
                        limits.up(name, str(root)) as up, \
                        presence.of(current, worker.values, name, _note) as there:
                    _note(f"worker {name}")
                    runner = runner_for(name)
                    runner.counted, runner.up, runner.presence = counted, up, there
                    return runner.once()
        except limits.LimitReached as reached:
            _note(str(reached))
            return claim.NOTHING_ELIGIBLE
    with working.worker_id(root, args.worker, login, used) as name, \
            limits.up(name, str(root)) as up, \
            presence.of(current, worker.values, name, _note) as there:
        _note(f"worker {name}")
        runner = runner_for(name)
        runner.up, runner.presence = up, there
        with runner.stop.listening():
            try:
                stopped = looping.keep_going(runner.step, runner.stop, _note,
                                             worker.values["look_every"] * working.MINUTE)
            except KeyboardInterrupt:
                _note("stopped")
                return claim.INTERRUPTED
        return 1 if stopped else 0


def _status(as_json):
    queue = claims.Queue(".")
    queue.check_clone()
    current = settings.build_settings(queue)
    worker = current.worker
    if worker is not None and worker.errors:
        working.settings_of(current)  # it says what is wrong
    values = worker.values if worker else settings.WORKER_DEFAULTS
    if as_json:
        print(to_json(limits.facts(values)))
    else:
        say("\n".join(limits.status(values)))
    return 0


class _Runner:
    """What one worker does, one run at a time."""

    def __init__(self, root, name, command, worker, stop, *, hide=()):
        self.root, self.name, self.command, self.worker = root, name, command, worker
        self.stop = stop
        self.hide = hide  # the variables with chat secrets, which the agent does not get
        self.tried = set()  # change requests that got a run, whether it answered them or not
        self.said = None
        self.done = None  # (delivered, line) of the last run
        self.counted = None  # the limits.Run of the run at hand
        self.up = None  # the limits.Up that tells `--status` what this worker does
        self.presence = None  # the presence.Presence that shows it in the chat
        wanted = argparse.Namespace(
            task=None, worker=name, wait=None, every=None,
            lease=claims.DEFAULT_LEASE.total_seconds() // 60,
            # A task may take longer than the usual deadline.
            deadline=max(claims.DEFAULT_DEADLINE, timedelta(
                minutes=worker.values["minutes_per_task"] + 30)).total_seconds() // 60)
        self.wanted = wanted

    def once(self):
        return claim.take(self.wanted, lambda record: None, self.work)

    def step(self):
        """Do one run, if there is one to do. Return (delivered, line), or None."""
        self.done = None
        try:
            with limits.reserve(self.worker.values) as self.counted:
                self._waits()
                self._look_and_do()
        except limits.LimitReached as reached:
            self.up.waits_for_limit(reached.when)
            self.presence.limited(reached.reason, self.worker.values["hours"])
            raise
        return self.done

    def _look_and_do(self):
        if request := self._change_request():
            self._answer(*request)
        else:
            look = claim.Look(self.wanted, lambda record: None, self.work,
                              versioning.current_version())
            messages = look.take()
            reason = claim.same_reason(messages)
            if look.claim:
                self.said = None
                look.report(messages)
            elif reason != self.said:
                look.report(messages)
                self.said = reason

    def _change_request(self):
        """Return (queue, claim) for an open change request, unless a held task comes first."""
        queue = claims.Queue(".")
        mine = [record for record in queue.load().claims.values() if record.worker == self.name]
        if any(record.state == "claimed" for record in mine):
            return None
        asked = [record for record in mine
                 if record.state == "submitted" and record.revise and not record.revise.answered
                 and record.revise.id not in self.tried]
        if not asked:
            return None
        record = min(asked, key=lambda record: record.revise.requested_at)
        if (record.pr, record.branch) not in PullRequests(".").all_open(record.task):
            self.tried.add(record.revise.id)
            return None
        return queue, record

    def _checkout(self, queue, record):
        try:
            return starting.make_checkout(queue, self.root, record, note=_note)
        except (claims.ClaimsError, OSError):
            _note(f"the claim on {record.task} stays; run the same command again to carry on")
            raise

    def _run(self, folder, record, text):
        """Run the agent and return its Outcome and log."""
        log = working.log_path(record.attempt)
        minutes = self.worker.values["minutes_per_task"]
        _note(f"{record.task}: the agent works in {folder}; its output goes to {log}")
        self.counted.keep(task=record.task, worker=record.worker, repo=str(self.root))
        self.up.runs(record.task)
        self.presence.works(record.task, record.text)
        try:
            return working.run_agent(
                self.command, folder, record, text, log, minutes, self.worker.values["save_every"],
                version=versioning.current_version(), note=_note, hide=self.hide), log
        finally:
            self._waits()

    def _waits(self):
        self.up.waits_for_task()
        self.presence.waits()

    def _reason(self, outcome):
        return {
            "timed-out": f"the agent used up its {self.worker.values['minutes_per_task']} minutes",
            "interrupted": "its operator stopped the worker",
            "exited": f"the agent ended with status {outcome.status} without submitting",
        }[outcome.ended]

    def _finish(self, record, ending, outcome, log, delivered, counted=True):
        seconds = outcome.seconds
        took = f"{seconds / 60:.1f} min" if seconds >= 60 else f"{seconds:.0f} s"
        say(f"{record.task}: {ending}; the agent ran {took}; output: {log}", flush=True)
        if counted:
            self.done = delivered, f"{record.task}: {ending}"
        if outcome.ended == "interrupted":
            self.stop.asked = True
            return claim.INTERRUPTED
        return 0 if delivered else 1

    @contextlib.contextmanager
    def _at_hand(self):
        """While a run is at hand, one Ctrl-C lets it finish."""
        self.stop.busy = True
        try:
            yield
        finally:
            self.stop.busy = False

    def work(self, queue, record):
        with self._at_hand():
            return self._work(queue, record)

    def _work(self, queue, record):
        version = versioning.current_version()
        if record.deadline <= datetime.now(timezone.utc):
            folder = self._checkout(queue, record)
            ending, _ = working.settle(folder, record, "its deadline has passed",
                                       version=version, note=_note)
            _note(f"{record.task}: {ending}")
            self.done = False, f"{record.task}: {ending}"
            return 1
        folder = self._checkout(queue, record)
        text = working.prompt(record, folder, _orders(queue),
                              continued=handing_over.describe(queue, record))
        try:
            outcome, log = self._run(folder, record, text)
        except agents.AgentError as error:
            working.settle(folder, record, f"workq could not run the agent: {error}",
                           version=version, note=_note)
            raise
        ending, looked_after = working.settle(folder, record, self._reason(outcome),
                                              version=version, note=_note)
        return self._finish(record, ending, outcome, log, ending.startswith("submitted"),
                            counted=looked_after)

    def _answer(self, queue, record):
        with self._at_hand():
            self._answer_change(queue, record)

    def _answer_change(self, queue, record):
        folder = self._checkout(queue, record)
        text = working.change_prompt(record, folder, _orders(queue))
        outcome, log = self._run(folder, record, text)
        self.tried.add(record.revise.id)
        try:
            current = claims.Queue(folder).load().claims.get(record.task)
        except (claims.ClaimsError, GitHubError) as error:
            self.tried.discard(record.revise.id)
            self._finish(record, f"cannot see whether {record.revise.id} was answered: {error}",
                         outcome, log, False, counted=False)
            return
        answered = (current is None or current.attempt != record.attempt
                    or current.revise is None or current.revise.id != record.revise.id
                    or current.revise.answered)
        ending = (f"answered {record.revise.id} on PR {record.pr}" if answered else
                  f"{record.revise.id} on PR {record.pr} is not answered, because "
                  f"{self._reason(outcome).removesuffix(' without submitting')}; work that is not "
                  f"pushed stays in {folder}")
        self._finish(record, ending, outcome, log, answered)


def _orders(queue):
    try:
        return standing.load(queue)
    except (claims.ClaimsError, UnicodeDecodeError) as error:
        _note(f"cannot read the standing orders: {error}")
        return None


def _note(message):
    say(f"workq: {message}", file=sys.stderr, flush=True)
