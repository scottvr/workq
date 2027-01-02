"""Describe every command and action from the argument parsers the CLI already builds."""
import argparse

from workq import versioning
from workq.claims import ClaimsError

FORMAT = 1


class CatalogError(ClaimsError):
    """A command or action does not say what the catalog has to tell about it."""


def describe(parser=None):
    """Return the command catalog as plain JSON values."""
    if parser is None:
        from workq import cli
        parser = cli.build_parser()
    return {
        "version": versioning.current_version(),
        "format": FORMAT,
        "commands": [{**_node(name, help_text, sub, name), **_look(sub, name)}
                     for name, help_text, sub in _subcommands(parser)],
    }


def _look(parser, name):
    """Return how to take a quick look at a command, and its place in an overview of the queue.

    `glance` prints it for a person and `data` prints the same facts as JSON.

    A command sets `workq_glance` to the arguments for a look that needs nothing else, ends by
    itself and changes nothing, or to None if there is none. One of the few looks that show how the
    queue stands also sets `workq_overview` to its place among them, from 1.
    """
    if not hasattr(parser, "workq_glance"):
        raise CatalogError(f"{name} does not say how to take a look at it")
    glance = parser.workq_glance
    data = None
    if glance is not None and any("--json" in action.option_strings for action in parser._actions):
        data = [argument for argument in glance if argument != "--table"] + ["--json"]
    return {"glance": None if glance is None else list(glance), "data": data,
            "overview": getattr(parser, "workq_overview", None)}


def format_text(data):
    """Return the one-line-per-command text listing of `data`."""
    lines = [f"workq {data['version']} (commands format {data['format']})", ""]
    _lines(data["commands"], lines, 0)
    return "\n".join(lines).rstrip() + "\n"


def _lead_mark(node):
    if node["lead_only"]:
        return "  [for leads]"
    return f"  [for leads: {node['lead_note']}]" if node["lead_note"] else ""


def _lines(nodes, lines, depth):
    for node in nodes:
        lines.append(f"{'  ' * depth}{node['name']}  {node['help'] or ''}".rstrip()
                     + _lead_mark(node))
        _lines(node["actions"], lines, depth + 1)


def _node(name, help_text, parser, path):
    mutates = getattr(parser, "workq_mutates", None)
    if not isinstance(mutates, bool):
        raise CatalogError(f"{path} does not say whether it can change anything")
    arguments, options = [], []
    for action in parser._actions:
        if isinstance(action, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        fields = {
            "name": _name(action),
            "help": _help(parser, action),
            "required": _required(action),
            "takes_value": action.nargs != 0,
            "choices": None if action.choices is None else list(action.choices),
            "default": _default(action.default),
            "lead_only": getattr(action, "workq_lead_only", False),
        }
        (options if action.option_strings else arguments).append(fields)
    return {
        "name": name,
        "help": help_text,
        "mutates": mutates,
        "lead_only": getattr(parser, "workq_lead_only", False),
        "lead_note": getattr(parser, "workq_lead_note", None),
        "actions": [_node(child, child_help, sub, f"{path} {child}")
                    for child, child_help, sub in _subcommands(parser)],
        "arguments": arguments,
        "options": options,
    }


def _subcommands(parser):
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        helps = {choice.dest: choice.help for choice in action._choices_actions}
        for name, sub in action.choices.items():
            yield name, helps.get(name), sub


def _name(action):
    if action.option_strings:
        long = [option for option in action.option_strings if option.startswith("--")]
        return long[0] if long else action.option_strings[0]
    return action.dest


def _help(parser, action):
    text = action.help
    if not isinstance(text, str):
        return None
    params = dict(vars(action))
    params.setdefault("default", action.default)
    params.setdefault("prog", parser.prog)
    try:
        return text % params
    except (KeyError, TypeError, ValueError):
        return text


def _required(action):
    if action.option_strings:
        return bool(action.required)
    return action.nargs not in ("?", "*")


def _default(value):
    if value is argparse.SUPPRESS:
        return None
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
