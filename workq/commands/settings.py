"""`workq settings`: show the settings that apply in this repo and where they come from."""
import json
import re
import sys

from workq import settings
from workq.claims import Queue
from workq.commands import reporting_errors
from workq.github import GitHubError, login
from workq.visibility import to_json

_WORKER = settings.WORKER_DEFAULTS


def register(subparsers):
    parser = subparsers.add_parser(
        "settings", help="show the settings that apply in this repo",
        description="Read .workq/settings.toml from the default branch on the remote and the "
                    "operator's workq/settings.toml under $XDG_CONFIG_HOME or ~/.config, and show "
                    "which settings apply and where each comes from. Each chat is a table with a "
                    "name, such as [chat.main], and the two files' tables belong together by that "
                    "name. Each chat needs two yeses: enabled = true in its table in the "
                    "repository file and in the operator file. The operator file can also give "
                    "the server, port and tls when the repo leaves them out, and password_env, "
                    "the name of an environment variable that holds the password. Only `workq "
                    "watch --chat` reads that variable. A chat with protocol = \"discord\" "
                    "instead needs webhook_env in the operator file, the name of a variable that "
                    "holds the webhook's URL; this command says only whether it is set. "
                    "A chat with password_env can be used "
                    "only if the operator file also gives its server, and if the server, port "
                    "and tls that apply are the ones in that file, where a port left out counts "
                    f"as {settings.TLS_PORT} and a tls left out as true. The command says for each chat "
                    "whether an agent started here may use it, or what is missing. For an IRC "
                    "chat that it may use, it also prints the command that starts the client "
                    "irc-stdio, without the password. "
                    "An IRC chat without a channel uses #OWNER_REPO, in lower case, from the "
                    "GitHub repo that this clone pushes to, so the name of a private "
                    "repo then shows on the server. "
                    "Unknown sections and keys are warnings. "
                    "A wrong value, or a key that looks like a password or token, is an error "
                    "that turns off only the chat it is in, while a file that is not valid TOML "
                    "turns off all. The exit status is 1 if there is any error, even if another "
                    "chat is allowed. If the repo's file has a [lead] table, it also shows the leads "
                    "and whether the login of gh may run their commands. "
                    "The operator file may have a table [worker], which says how workq may run an "
                    "agent for its owner: command, a list with the program and its options, which "
                    "has no default; tasks_per_day (default "
                    f"{_WORKER['tasks_per_day']}); minutes_per_task (default "
                    f"{_WORKER['minutes_per_task']}); hours, in local time and also across "
                    "midnight, such as 22:00-07:00 (default "
                    f"{_WORKER['hours']}, the whole day); save_every, in minutes (default "
                    f"{_WORKER['save_every']}); and look_every, how many minutes lie between two "
                    f"looks for work while there is none (default {_WORKER['look_every']}). Its table "
                    "[worker.commands] may give a worker ID a "
                    "command of its own, which that worker runs in place of command. With presence = "
                    "true (default false), workq worker also sits in the IRC channel that both "
                    "files allow, and shows whether it works or waits. With take_over = true (default "
                    "false), a claim that names no task may take over one that is on offer, which "
                    "the repository file allows with takeover_after, in hours, in a table "
                    "[takeover]. An error in it, such as an unknown key, "
                    "turns off only the worker. In the repository file, [worker] is an error and is not used. The command changes nothing "
                    "and sends nothing to chat.")
    parser.add_argument("--json", action="store_true", help="print the same facts as JSON")
    parser.set_defaults(run=run)
    parser.workq_mutates = False
    parser.workq_glance = []


@reporting_errors
def run(args):
    result = settings.build_settings(Queue("."))
    lead = _lead(result.lead)
    if args.json:
        print(to_json({**result.to_data(), "lead": lead}))
    else:
        _render(result)
        _render_worker(result)
        _render_takeover(result)
        if lead is not None:
            _render_lead(lead)
    for warning in result.warnings:
        print(f"workq: warning: {warning}", file=sys.stderr)
    for error in result.errors:
        print(f"workq: error: {error}", file=sys.stderr)
    return 1 if result.errors else 0


def _lead(lead):
    """Return what to show about the leads, or None without a `[lead]` table."""
    if lead is None:
        return None
    data = {"logins": list(lead.logins), "login": None, "you": None, "problem": None}
    if lead.errors:
        data["problem"] = "the list of leads is wrong"
        return data
    try:
        data["login"] = login()
    except GitHubError as error:
        data["problem"] = str(error)
    else:
        data["you"] = lead.includes(data["login"])
    return data


def _render_lead(lead):
    print()
    print(f"leads: {', '.join(lead['logins']) or 'unknown'}")
    if lead["you"] is None:
        print(f"whether your gh login can run lead commands here: unknown ({lead['problem']})")
    else:
        says = ("can run lead commands here" if lead["you"] else
                "is not one of the leads, so workq refuses it lead commands here")
        print(f"the gh login {lead['login']} {says}")
    print("an agent started as a worker is still a worker, whatever its login can run")


def _render(result):
    repo_state = "present" if result.repo_present else "not present"
    op_state = "present" if result.operator_present else "not present"
    print(f"repo settings: {settings.REPO_PATH} on {result.default_branch} ({repo_state})")
    print(f"operator settings: {result.operator_path} ({op_state})")
    files = {"repo": f"{settings.REPO_PATH} on {result.default_branch}",
             "operator": result.operator_path, "default": "default"}
    if not result.chats:
        print("agents started here may use chat: no (no chat is set up)")
    for chat in result.chats:
        print()
        for key, value in chat.values.items():
            print(f"chat.{chat.name}.{key} = {_value(value)}  (from {files[chat.sources[key]]})")
        print(f"agents started here may use chat.{chat.name}: {_answer(chat, files)}")
        if chat.allowed and chat.speaks_irc():
            _render_command(chat)
        if chat.allowed and chat.speaks_discord():
            _render_webhook(chat)


def _render_worker(result):
    print()
    worker = result.worker
    if worker is None:
        print(f"workq may run an agent for you: no (there is no [worker] in {result.operator_path})")
        return
    for key, value in worker.values.items():
        if key == "commands":
            for name, command in value.items():
                print(f"worker.commands.{_key(name)} = {_value(command)}  "
                      f"(from {worker.operator_file})")
            continue
        source = worker.operator_file if worker.sources[key] == "operator" else "default"
        print(f"worker.{key} = {_value(value)}  (from {source})")
    if worker.allowed and worker.values["command"]:
        answer = "yes"
    elif worker.allowed:
        answer = ("only as the worker ID " +
                  " or ".join(_key(name) for name in worker.values["commands"]))
    elif worker.errors:
        answer = f"no (error in {worker.operator_file})"
    else:
        answer = f"no (missing: command (set it in {worker.operator_file}))"
    print(f"workq may run an agent for you: {answer}")


def _render_takeover(result):
    print()
    source = f"{settings.REPO_PATH} on {result.default_branch}"
    if result.takeover_after is None:
        print(f"tasks on offer: none, because {source} sets no takeover_after")
    else:
        print(f"tasks on offer: after {result.takeover_after} hours without an answer to a "
              f"request for changes  (from {source})")


def _render_webhook(chat):
    print(f"  `workq watch --chat {chat.name}` announces there; one for each project is enough")
    variable = chat.values["webhook_env"]
    if chat.webhook_set:
        print(f"  it posts to the webhook whose URL is in the variable {variable}")
    else:
        print(f"  missing: the variable {variable} is not set here, and has to hold the webhook's "
              "URL where you run that")


def _render_command(chat):
    if unprintable := chat.unprintable():
        print(f"  no command to show: {' and '.join(unprintable)} must not hold line breaks or "
              "other characters that cannot be printed")
        return
    print("  to start the client irc-stdio, add --nick and your worker ID to this command, which "
          "is quoted for sh or bash:")
    print(f"  {chat.command()}")
    if variable := chat.values["password_env"]:
        print(f'  the server wants a password, which is in the variable {variable}: also add '
              f'--password="${variable}"')
        print("  while the client runs, other users of this computer might be able to see it")


# Whose each yes is, and who writes it. It names them so that an agent does not give either one itself.
_YES = {"repo": ("project's", "its owner"), "operator": ("operator's", "whoever runs the agent")}


def _answer(chat, files):
    if chat.allowed:
        return "yes"
    reasons = [f"error in {files[side]}" for side in chat.wrong]
    yeses = []
    for side in chat.missing_yes():
        if side not in chat.wrong:
            whose, writer = _YES[side]
            yeses.append(f"\n  the {whose} yes is missing: {writer} puts `enabled = true` under "
                         f"[chat.{chat.name}] in {files[side]}")
    reasons += chat.setting_problems()
    answer = f"no ({'; '.join(reasons)})" if reasons else "no"
    return answer + "".join(yeses)


def _key(name):
    """Return `name` as TOML writes it as a key."""
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name, ensure_ascii=False)


def _value(value):
    if type(value) is bool:
        return "true" if value else "false"
    if isinstance(value, (str, tuple)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)
