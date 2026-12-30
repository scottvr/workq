"""Command-line entry point.

Subcommands are discovered in `workq.commands`, so adding one never edits this file and two
branches that each add a command do not conflict.
"""
import argparse
import importlib
import pkgutil

from workq import __doc__ as workq_doc
from workq import commands, versioning


class _VersionAction(argparse.Action):
    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        print(f"workq {versioning.current_version()}")
        parser.exit()


def build_parser():
    parser = argparse.ArgumentParser(prog="workq", description=workq_doc)
    parser.add_argument("--version", action=_VersionAction,
                        help="show workq's version and commit")
    subparsers = parser.add_subparsers(title="commands", metavar="COMMAND")
    for module in pkgutil.iter_modules(commands.__path__):
        importlib.import_module(f"{commands.__name__}.{module.name}").register(subparsers)
    return parser


def main(argv=None):
    versioning.clear_cache()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "run"):
        parser.print_help()
        return 2
    return args.run(args)
