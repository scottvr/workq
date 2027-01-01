"""`workq release`: make a task free for anyone to claim."""
from workq.claims import Queue
from workq.commands import add_stop_arguments, stop


def register(subparsers):
    parser = subparsers.add_parser("release", help="make a task free for anyone to claim")
    add_stop_arguments(parser)
    parser.set_defaults(run=lambda args: stop(args, Queue(".").release))
    parser.workq_mutates = True
    parser.workq_glance = None
