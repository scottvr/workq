"""`workq worker`: do one task with the operator's own agent."""
import argparse
import os
import sys
from datetime import datetime, timedelta, timezone

from workq import agents, claims, limits, settings, standing, starting, versioning, working
from workq.commands import claim, reporting_errors, text
from workq.github import login

OPEN = ("claimed", "submitted", "paused")


def register(subparsers):
    parser = subparsers.add_parser(
        "worker", help="do one task with your own agent",
        description="Claim a task, or resume the one the worker ID holds, make its checkout as "
                    "`workq start` does, and run there the command of the [worker] table in your "
                    "own settings file, with a prompt on its standard input. While it runs, the "
                    "work is saved every save_every minutes and the claim renewed; after "
                    "minutes_per_task it is ended. A claim that the agent neither submitted nor "
                    "paused is then paused with the reason. Nothing is started if nothing can be "
                    f"claimed, and it exits with status {claim.NOTHING_ELIGIBLE}. It exits with 0 "
                    "if the task was submitted. The agent has your rights on this machine: "
                    "nothing isolates it. No more than tasks_per_day runs start on one local day, "
                    "counted for all your workers and repos on this machine, and none outside "
                    f"hours: then it says so and exits with status {claim.NOTHING_ELIGIBLE}. Of "
                    "--once and --status, give one; nothing else is built yet.")
    parser.add_argument("--once", action="store_true", help="do one task, then stop")
    parser.add_argument("--status", action="store_true",
                        help="show today's runs, the limits and what runs now, and change nothing")
    parser.add_argument("--worker", type=text, metavar="ID",
                        help="the worker ID (default: your GitHub login and a random part, kept "
                             "for this clone)")
    parser.set_defaults(run=run)
    parser.workq_mutates = True


@reporting_errors
def run(args):
    if args.once == args.status:
        print("workq: give --once or --status; no other way to run a worker is built yet",
              file=sys.stderr)
        return 2
    if args.status:
        return _status()
    if agents.ATTEMPT in os.environ:
        raise working.CannotWork(f"{agents.ATTEMPT} is set, so this already runs for an agent, "
                                 "and an agent does not start a worker")
    queue = claims.Queue(".")
    queue.check_clone()
    worker = working.settings_of(settings.build_settings(queue))
    command = working.find_program(list(worker.values["command"]))
    root = starting.project_root(".")

    def used():
        return {record.worker for record in queue.load().claims.values() if record.state in OPEN}

    try:
        with limits.reserve(worker.values) as counted:
            return _once(args, root, command, worker, used, counted)
    except limits.LimitReached as reached:
        _note(str(reached))
        return claim.NOTHING_ELIGIBLE


def _status():
    queue = claims.Queue(".")
    queue.check_clone()
    current = settings.build_settings(queue)
    worker = current.worker
    if worker is not None and worker.errors:
        working.settings_of(current)  # it says what is wrong
    values = worker.values if worker else settings.WORKER_DEFAULTS
    print("\n".join(limits.status(values)))
    return 0


def _once(args, root, command, worker, used, counted):
    with working.worker_id(root, args.worker, login, used) as name:
        print(f"workq: worker {name}", file=sys.stderr, flush=True)
        wanted = argparse.Namespace(
            task=None, worker=name, wait=None, every=None,
            lease=claims.DEFAULT_LEASE.total_seconds() // 60,
            # A task may take longer than the usual deadline.
            deadline=max(claims.DEFAULT_DEADLINE, timedelta(
                minutes=worker.values["minutes_per_task"] + 30)).total_seconds() // 60)

        def work(queue, record):
            return _work(queue, root, record, command, worker, counted)

        return claim.take(wanted, lambda record: None, work)


def _work(queue, root, record, command, worker, counted):
    if record.deadline <= datetime.now(timezone.utc):
        raise working.CannotWork(f"the deadline of {record.task} has passed: submit, pause or "
                                 "release it before this worker takes more work")
    try:
        folder = starting.make_checkout(queue, root, record, note=_note)
    except (claims.ClaimsError, OSError):
        _note(f"the claim on {record.task} stays; run the same command again to carry on")
        raise
    version = versioning.current_version()
    try:
        orders = standing.load(queue)
    except (claims.ClaimsError, UnicodeDecodeError) as error:
        _note(f"cannot read the standing orders: {error}")
        orders = None
    log = working.log_path(record.attempt)
    minutes = worker.values["minutes_per_task"]
    _note(f"{record.task}: the agent works in {folder}; its output goes to {log}")
    counted.keep(task=record.task, worker=record.worker, repo=str(root))
    try:
        outcome = working.run_agent(
            command, folder, record, working.prompt(record, folder, orders), log, minutes,
            worker.values["save_every"], version=version, note=_note)
    except agents.AgentError as error:
        working.settle(folder, record, f"workq could not run the agent: {error}",
                       version=version, note=_note)
        raise
    reason = {
        "timed-out": f"the agent used up its {minutes} minutes",
        "interrupted": "its operator stopped the worker",
        "exited": f"the agent ended with status {outcome.status} without submitting",
    }[outcome.ended]
    ending = working.settle(folder, record, reason, version=version, note=_note)
    took = f"{outcome.seconds / 60:.1f} min" if outcome.seconds >= 60 else f"{outcome.seconds:.0f} s"
    print(f"{record.task}: {ending}; the agent ran {took}; output: {log}", flush=True)
    if outcome.ended == "interrupted":
        return claim.INTERRUPTED
    return 0 if ending.startswith("submitted") else 1


def _note(message):
    print(f"workq: {message}", file=sys.stderr, flush=True)
