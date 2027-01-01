"""`workq dashboard`: keep the dashboard for Claude Code installed, and say how it stands."""
from workq import claude_code
from workq.commands import reporting_errors
from workq.visibility import say, to_json

_INSTALL = "`workq dashboard install`"
_MISSING = "Claude Code is not installed here: there is no program `claude` on the path"


def register(subparsers):
    parser = subparsers.add_parser(
        "dashboard", help="show, install or remove the dashboard for Claude Code",
        description="Show whether the dashboard that comes with workq is installed in Claude Code, "
                    "and whether it is the version that came with this workq. The dashboard shows "
                    "beside a conversation how the project stands. Without an action this "
                    "changes nothing.")
    parser.add_argument("--json", action="store_true", help="print the same facts as JSON")
    parser.set_defaults(run=run_show)
    parser.workq_mutates = False
    parser.workq_glance = []
    actions = parser.add_subparsers(title="actions", metavar="ACTION")
    install = actions.add_parser(
        "install", help="install the dashboard, or bring it up to date",
        description="Install the dashboard of this workq in Claude Code for all your projects, or "
                    "bring it up to date. It shows the `claude` commands that are needed and then "
                    "runs them. Claude Code then reads the dashboard from the folder of this "
                    "workq, and the dashboard runs this workq. A `workq-pane@workq-contrib` from "
                    "an earlier version is removed. After a failure, run it again.")
    install.set_defaults(run=run_install)
    install.workq_mutates = True
    remove = actions.add_parser(
        "remove", help="take the dashboard out of Claude Code",
        description="Uninstall the dashboard from Claude Code, with its saved choices. It shows "
                    "the `claude` commands that are needed and then runs them. After a failure, "
                    "run it again.")
    remove.set_defaults(run=run_remove)
    remove.workq_mutates = True


@reporting_errors
def run_show(args):
    state = claude_code.find()
    if args.json:
        print(to_json(state.to_data()))
        return 0
    if state.claude is None:
        say(f"{_MISSING}.")
        return 0
    now = state.installed
    if now is None:
        say("The dashboard is not installed in Claude Code.")
    else:
        say("The dashboard is installed in Claude Code"
            + ("." if now.enabled else ", but turned off."))
        say("It is the version that came with this workq." if now.current else
            "It is not the version that came with this workq.")
        say(f"  in Claude Code: version {now.version or 'unknown'}, "
            f"from {now.folder or 'a folder that cannot be read'}")
    say(f"  in this workq:  version {claude_code.version(claude_code.FOLDER)}, "
        f"from {claude_code.FOLDER}")
    if now is not None and now.runs != claude_code.own_command():
        say(f"It does not run this workq, but: {now.runs}")
    if state.has_old:
        say(f"The earlier {claude_code.OLD_PLUGIN} is still there.")
    if state.to_install():
        aim = ("install it" if now is None else "turn it on" if not now.enabled
               else "bring it up to date")
        say(f"To {aim}, run {_INSTALL}.")
    else:
        say("To open it, type /workq in Claude Code.")
    return 0


@reporting_errors
def run_install(args):
    state = _run_all(claude_code.State.to_install)
    if state is None:
        say("The dashboard is installed and up to date. To open it, type /workq in Claude Code.")
        return 0
    say("The dashboard is installed. Start Claude Code again, and type /workq to open it.")
    return 0


@reporting_errors
def run_remove(args):
    if _run_all(claude_code.State.to_remove) is None:
        say("The dashboard is not installed in Claude Code.")
    else:
        say("The dashboard is gone. A Claude Code that is running has it until it is started "
            "again.")
    return 0


def _run_all(steps_of):
    """Show and run the steps that `steps_of` finds. Return the state after, or None without any."""
    state = claude_code.find()
    if state.claude is None:
        raise claude_code.DashboardError(_MISSING)
    steps = steps_of(state)
    if not steps:
        return None
    say("This runs:")
    for step in steps:
        say(f"  {step.line()}", flush=True)
    for step in steps:
        claude_code.run(state.claude, step)
    after = claude_code.find()
    left = steps_of(after)
    if left:
        raise claude_code.DashboardError(
            "Claude Code reported no error, but this is still to do: "
            + "; ".join(step.line() for step in left)
            + ". The settings of this folder or of your organization might prevent it")
    return after
