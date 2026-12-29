"""Command-line entry point.

Subcommands are discovered in `workq.commands`, so adding one never edits this file and two
branches that each add a command do not conflict.
"""
import argparse
import importlib
import pkgutil

from workq import __doc__ as workq_doc
from workq import __version__, commands


def build_parser():
    parser = argparse.ArgumentParser(prog="workq", description=workq_doc)
    parser.add_argument("--version", action="version", version=f"workq {__version__}")
    subparsers = parser.add_subparsers(title="commands", metavar="COMMAND")
    for module in pkgutil.iter_modules(commands.__path__):
        importlib.import_module(f"{commands.__name__}.{module.name}").register(subparsers)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "run"):
        parser.print_help()
        return 2
    return args.run(args)
