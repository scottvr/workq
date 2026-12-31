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
                    "which settings apply and where each comes from. Chat needs two yeses: "
                    "enabled = true in the repository file and in the operator file; the operator "
                    "file can also give the server and port when the repo leaves them out. The "
                    "command says whether an agent started here may use chat and whose yes is "
                    "missing. Unknown sections and keys are warnings. Invalid TOML, a value of "
                    "the wrong type, or a key that looks like a password or token is an error and "
                    "chat counts as off. It changes nothing and sends nothing to chat.")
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
    for key, value in result.chat.items():
        source = result.sources[key]
        if source == "repo":
            where = f"{settings.REPO_PATH} on {result.default_branch}"
        elif source == "operator":
            where = result.operator_path
        else:
            where = "default"
        print(f"chat.{key} = {_value(value)}  (from {where})")
    if result.allowed:
        print("agents started here may use chat: yes")
    else:
        parts = [f"{source} yes" for source in result.missing_yes()]
        for item in result.missing_settings():
            files = " or ".join(item["files"])
            parts.append(f"{item['setting']} (set it in {files})")
        missing = ", ".join(parts) or "configuration error"
        print(f"agents started here may use chat: no (missing: {missing})")


def _value(value):
    if type(value) is bool:
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return str(value)
