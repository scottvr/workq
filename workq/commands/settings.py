"""`workq settings`: show the settings that apply in this repo and where they come from."""
import json
import sys

from workq import settings
from workq.claims import Queue
from workq.commands import reporting_errors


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
                    "the name of an environment variable that holds the password. workq never "
                    "reads that variable. The command says for each chat whether an agent started "
                    "here may use it, or what is missing. Unknown sections and keys are warnings. "
                    "A wrong value, or a key that looks like a password or token, is an error "
                    "that turns off only the chat it is in, while a file that is not valid TOML "
                    "turns off all. The exit status is 1 if there is any error, even if another "
                    "chat is allowed. It changes nothing and sends nothing to chat.")
    parser.add_argument("--json", action="store_true", help="print the same facts as JSON")
    parser.set_defaults(run=run)
    parser.workq_mutates = False


@reporting_errors
def run(args):
    result = settings.build_settings(Queue("."))
    if args.json:
        print(json.dumps(result.to_data(), indent=2, ensure_ascii=False))
    else:
        _render(result)
    for warning in result.warnings:
        print(f"workq: warning: {warning}", file=sys.stderr)
    for error in result.errors:
        print(f"workq: error: {error}", file=sys.stderr)
    return 1 if result.errors else 0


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


def _answer(chat, files):
    if chat.allowed:
        return "yes"
    reasons = [f"error in {files[side]}" for side in chat.wrong]
    missing = [f"{side} yes" for side in chat.missing_yes() if side not in chat.wrong]
    for item in chat.missing_settings():
        missing.append(f"{item['setting']} (set it in {' or '.join(item['files'])})")
    if missing:
        reasons.append(f"missing: {', '.join(missing)}")
    return f"no ({'; '.join(reasons)})"


def _value(value):
    if type(value) is bool:
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return str(value)
