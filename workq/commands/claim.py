"""`workq claim`: take an eligible task at random, or find the one already held."""
import sys
from datetime import timedelta

from workq import claims, choosing
from workq.commands import add_minutes, reporting_errors, text
from workq.tasks import shorten

NOTHING_ELIGIBLE = 3


def register(subparsers):
    parser = subparsers.add_parser(
        "claim", help="take an eligible task, at random or by name",
        description="Claim an eligible task and print its record as JSON. Run it in a clone of "
                    "the repo. Without TASK, choose at random. With TASK, claim the one unchecked "
                    "task whose ID, name in parentheses, or the start of its text matches it, as "
                    "long as only one does. If you already hold a task, renew that claim if its "
                    "deadline allows and print it, instead of taking another; a named claim for a "
                    "different task is refused without changing anything. If the task cannot be "
                    f"claimed or nothing is eligible, say why and exit with status "
                    f"{NOTHING_ELIGIBLE}.")
    parser.add_argument("task", nargs="?", type=text, metavar="TASK",
                        help="the task ID, its name in parentheses, or the start of its text")
    parser.add_argument("--worker", required=True, type=text, metavar="ID",
                        help="your worker ID, unique among all workers")
    add_minutes(parser, "--lease", claims.DEFAULT_LEASE, "how long the claim lasts unless renewed")
    add_minutes(parser, "--deadline", claims.DEFAULT_DEADLINE,
                "how long a new claim can be kept by renewing")
    parser.set_defaults(run=run)


@reporting_errors
def run(args):
    refused = False

    def note_refused(message):
        nonlocal refused
        refused = True
        _note(message)

    found, claim = choosing.claim_task(
        ".", args.worker, task=args.task, lease=timedelta(minutes=args.lease),
        deadline=timedelta(minutes=args.deadline),
        on_lost_race=_note_lost_race,
        on_held=_note_held,
        on_refused=note_refused)
    for problem in found.problems if found else ():
        _note(f"for the maintainer: {problem}")
    if claim:
        print(claim.to_json(), end="")
        return 0
    if refused:
        return NOTHING_ELIGIBLE
    if found.target is None:
        _note(f"nothing to claim: the target in {claims.CONFIG} is null, so no work is offered")
    elif not found.refused:
        _note(f"nothing to claim: TASKS.md on {found.target} has no unchecked boxes")
    else:
        _note(f"nothing to claim on {found.target}")
        for task, reason in found.refused:
            _note(f"line {task.line}, {_short(task.text)}: {reason}")
    return NOTHING_ELIGIBLE


def _note_lost_race(error):
    if error.task is None:
        _note(f"lost a race, trying again: {error}")
        return
    lost = _short(error.task)
    if error.task_id:
        lost = f"{error.task_id} {lost}"
    if error.same_task:
        action = "trying again with the same task"
    elif error.choose_another:
        action = "choosing another task"
    else:
        action = "not trying again"
    _note(f"lost a race for {lost}; {action}")


def _note_held(claim, renewed):
    if renewed:
        _note(f"you already hold {claim.task}, so its claim was renewed and no other task taken")
    else:
        _note(f"you already hold {claim.task}, so no other task was taken. Its deadline has passed "
              "and it cannot be renewed: submit, pause or release it")


def _note(message):
    print(message, file=sys.stderr)


def _short(text):
    return repr(shorten(text))
