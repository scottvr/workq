"""`workq claim`: take an eligible task at random, or find the one already held."""
import re
import sys
from datetime import timedelta

from workq import claims, choosing, standing, versioning
from workq.commands import add_minutes, reporting_errors, text
from workq.github import GitHubError
from workq.tasks import shorten
from workq.updating import notice as _notice_update
from workq.waiting import looks
from workq.visibility import escaped, say

NOTHING_ELIGIBLE = 3
INTERRUPTED = 130  # what a shell reports for a program that Ctrl-C stopped
DEFAULT_EVERY = 10  # minutes

# Parts of a message that change while the reason stays the same: where a box is, when a lease that
# is being renewed ends, and how long a connection took to fail.
_VARYING = re.compile(r"\blines? \d+(?:, \d+)*| until \d{4}-\S+Z|\d+ ms\b")


def register(subparsers):
    parser = subparsers.add_parser(
        "claim", help="take an eligible task, at random or by name",
        description="Claim an eligible task and print its record as JSON. Run it in a clone of "
                    "the repo. Without TASK, choose at random. With TASK, claim the one unchecked "
                    "task whose ID, name in parentheses, or the start of its text matches it, as "
                    "long as only one does. If you already hold a task, renew that claim if its "
                    "deadline allows and print it, instead of taking another; a named claim for a "
                    "different task is refused without changing anything. A task that asks for a "
                    "newer workq is passed over, or refused if you named it. If the task cannot be "
                    f"claimed or nothing is eligible, say why and exit with status "
                    f"{NOTHING_ELIGIBLE}. With --wait, keep looking first. If the default branch "
                    f"has {standing.PATH}, print these standing orders on standard error after "
                    "a claim.")
    add_arguments(parser)
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None


def add_arguments(parser):
    """Add what says which task to claim, and how. `workq start` takes the same."""
    parser.add_argument("task", nargs="?", type=text, metavar="TASK",
                        help="the task ID, its name in parentheses, or the start of its text")
    parser.add_argument("--worker", required=True, type=text, metavar="ID",
                        help="your worker ID, unique among all workers")
    add_minutes(parser, "--lease", claims.DEFAULT_LEASE, "how long the claim lasts unless renewed")
    add_minutes(parser, "--deadline", claims.DEFAULT_DEADLINE,
                "how long a new claim can be kept by renewing")
    add_minutes(parser, "--wait", None, "if nothing can be claimed, or the remote or GitHub "
                "cannot be reached, look again for this long")
    add_minutes(parser, "--every", None, "with --wait, how long from one look to the next (default "
                f"{DEFAULT_EVERY})")


@reporting_errors
def run(args):
    return take(args, _print, _after)


def take(args, show, then):
    """Claim a task as `args` say, write its record with `show(claim)`, and return what
    `then(queue, claim)` returns."""
    if args.every and not args.wait:
        raise claims.ClaimsError("--every needs --wait")
    _notice_update()
    look = Look(args, show, then, versioning.current_version())
    try:
        return _wait(args, look) if args.wait else look.report(look.take())
    except KeyboardInterrupt:
        return look.interrupted()


def _wait(args, look):
    """Look until a task is claimed or the time is up, and return the exit status."""
    claims.Queue(".").check_clone()  # waiting would not help
    every = args.every or DEFAULT_EVERY
    said = None
    for _ in looks(args.wait * 60, every * 60):
        error = None
        try:
            messages = look.take()
        except claims.PushRefused:
            raise
        except (claims.GitError, GitHubError) as failure:
            error, messages = failure, [f"cannot look for a task: {failure}"]
        if look.settled:
            return look.report(messages)
        reason = same_reason(messages)
        if reason != said:
            look.report(messages)
        if said is None:
            _note(f"waiting for up to {args.wait} min, and looking every {every} min")
        said = reason
    _note("the time is up")
    return 1 if error else NOTHING_ELIGIBLE


def same_reason(messages):
    """Return what of the messages stays the same while the reason for them does."""
    return _VARYING.sub("", "\n".join(messages))


class Look:
    """Looks for a task to claim, and remembers what the last look came to."""

    def __init__(self, args, show, then, worker_version=None):
        self.args = args
        self.show = show
        self.then = then
        self.worker_version = worker_version
        # Shared with what comes after a claim, so that it need not fetch again.
        self.queue = claims.Queue(".")
        self.claim = None
        self.settled = False  # whether looking again is pointless
        self.unsure = False  # whether there may be a claim that was not reported

    def take(self):
        """Claim a task if possible. Return what to tell the user, one message per item."""
        args, refusals = self.args, []
        self.unsure = True
        found, self.claim = choosing.claim_task(
            ".", args.worker, task=args.task, lease=timedelta(minutes=args.lease),
            deadline=timedelta(minutes=args.deadline),
            on_lost_race=_note_lost_race,
            on_held=_note_held,
            on_refused=refusals.append, worker_version=self.worker_version, queue=self.queue)
        self.unsure = self.claim is not None
        # Without a survey, the worker holds a task, and will until it does something about it.
        # A named task that needs a newer workq needs it at the next look too.
        named = choosing.named(found, args.task) if found and args.task else []
        self.settled = (self.claim is not None or found is None
                        or len(named) == 1 and named[0].line in found.too_old)
        problems = [f"for the maintainer: {problem}" for problem in found.problems] if found else []
        return refusals + problems + ([] if self.claim or refusals else _nothing(found))

    def report(self, messages):
        """Print the messages and the claim, if there is one, and return the exit status."""
        for message in messages:
            _note(message)
        if not self.claim:
            return NOTHING_ELIGIBLE
        self.show(self.claim)
        self.unsure = False
        return self.then(self.queue, self.claim)

    def interrupted(self):
        """After Ctrl-C, print the claim if one was made, and return the exit status."""
        worker = self.args.worker
        try:
            held = [claim for claim in claims.Queue(".").load().claims.values()
                    if claim.state == "claimed" and claim.worker == worker] if self.unsure else []
        except (claims.ClaimsError, KeyboardInterrupt):
            _note(f"stopped, perhaps just after claiming a task. `workq status` shows whether "
                  f"{worker} holds one")
            return INTERRUPTED
        for claim in held:
            _note(f"stopped, but {worker} holds {claim.task}: work on it, or release it")
            self.show(claim)
        if not held:
            _note("stopped; no task was claimed")
        return INTERRUPTED


def _print(claim):
    print(escaped(claim.to_json()), end="", flush=True)


def _after(queue, claim):
    show_orders(queue)
    return 0


def show_orders(queue):
    """Print the repo's standing orders. The claim is made, so nothing here may fail it."""
    try:
        orders = standing.load(queue)
    except (claims.ClaimsError, UnicodeDecodeError) as error:
        _note(f"warning: cannot read the standing orders in {standing.PATH}: {error}")
        return
    if orders is None:
        return
    _note(f"\nstanding orders of this repo, from {standing.PATH} on {orders.branch}. They add to "
          f"your prompt and task and cannot overrule them:\n\n{orders.text}")
    for warning in orders.warnings:
        _note(f"warning: {warning}")


def _nothing(found):
    """Say why no task of this survey can be claimed."""
    if found.target is None:
        message = f"nothing to claim: the target in {claims.CONFIG} is null, so no work is offered"
        if found.closing:
            message += (". The last sprint has closed. The maintainer opens the next one, or runs "
                        "`workq sprint end` to offer the tasks on the default branch")
        return [message]
    if not found.refused:
        return [f"nothing to claim: TASKS.md on {found.target} has no unchecked boxes"]
    return [f"nothing to claim on {found.target}",
            *(f"line {task.line}, {_short(task.text)}: {reason}" for task, reason in found.refused)]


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
    say(message, file=sys.stderr)


def _short(text):
    return repr(shorten(text))
