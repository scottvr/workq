"""`workq pause`: stop a task until the maintainer releases it."""
from workq.claims import Queue
from workq.commands import add_stop_arguments, stop


def register(subparsers):
    parser = subparsers.add_parser("pause", help="stop a task until the maintainer releases it")
    add_stop_arguments(parser)
    parser.set_defaults(run=lambda args: stop(args, Queue(".").pause))
    parser.workq_mutates = True
    parser.workq_glance = None
