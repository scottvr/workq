"""`workq watch`: print one line with the time whenever the queue changes."""
import argparse
import sys
from datetime import datetime, timezone

from workq import announcing, discord, settings, watching
from workq.claims import Queue
from workq.commands import reporting_errors
from workq.github import PullRequests
from workq.visibility import to_json


def register(subparsers):
    parser = subparsers.add_parser(
        "watch", help="print one line whenever the queue changes",
        description="Keep running and print one line, with the time, whenever something changes: "
                    "a task published, claimed, submitted, merged, paused, released or held, a "
                    "claim that expired, a pull request whose checks finished, with their result, "
                    "a conversation comment, an inline review comment or a formal review on "
                    "the open pull request of a submitted attempt, with its author and the "
                    "author's association with the repo as GitHub gives it, or a sprint opened "
                    "or closed. Only a formal review has a state, such as CHANGES_REQUESTED; a "
                    "comment never does, whatever it says. With --json, a feedback event has "
                    "task, attempt, worker, pr, author, association, type (comment, "
                    "review-comment or review), state, written_at, id, url and text, and its "
                    "time is when watch saw it. Feedback written before watch started is left "
                    "out, unless --since TIME asks for it. It starts with one line that sums up "
                    "the current state, and leaves out renewals. It looks every 60 seconds, or as "
                    "often as --every SECONDS says, but not more often than every 15. --json "
                    "prints one object per line instead. If the remote or GitHub cannot be "
                    "reached, it says so once, keeps trying, and says when it is back; it misses "
                    "no change of the queue that happened meanwhile. While only GitHub is down, "
                    "queue changes are still reported and pull request news waits until it "
                    "returns. Ctrl-C ends it. It never changes anything. --worker ID reports only "
                    "what concerns the claims of that worker ID: their changes and expiry, the "
                    "checks and merges of their pull requests, and feedback on those that is not "
                    "from the pull request's own author, saying whether whoever wrote it may write "
                    "to the repo (may_write in --json). That leaves out a maintainer who shares "
                    "the worker's GitHub login. It starts with the present state of those claims. "
                    "--once looks one time, prints how things stand and exits, with 1 if the "
                    "remote or GitHub could not be reached. It prints all feedback on the open "
                    "pull requests, or with --since only what was written from then on, and then "
                    "also the changes of claims from then on. A claim whose pull request has been "
                    "merged is left out. --chat NAME announces each claim, submission, pause, merge "
                    "and newly available task in the IRC or Discord channel of [chat.NAME], one "
                    "line each "
                    "and not more than one in two seconds, if both the repo's and your settings "
                    "file say enabled = true. For Discord it posts to the webhook whose URL is in "
                    "the variable that webhook_env names, and stops if Discord refuses that. For "
                    "IRC, with tls = true it checks the server's certificate, and "
                    "a password comes from the variable that password_env names. It ignores what "
                    "people write there. After a lost connection it connects again and tells "
                    f"what happened meanwhile, at most {announcing.BACKLOG} lines and then a "
                    "count. One such watch for each project is enough.")
    parser.add_argument("--every", type=_seconds, default=60, metavar="SECONDS",
                        help="how often to look, in seconds (default 60, minimum 15)")
    parser.add_argument("--since", type=_moment, metavar="TIME",
                        help="also report feedback written since TIME, such as "
                             "2026-01-05T12:00:00Z; a time without a zone is read as UTC "
                             "(default: when watch starts, or with --once, any time)")
    parser.add_argument("--worker", metavar="ID",
                        help="report only what concerns the claims of this worker ID")
    parser.add_argument("--once", action="store_true",
                        help="look one time, print how things stand and exit")
    parser.add_argument("--json", action="store_true", help="print one JSON object per line")
    parser.add_argument("--chat", metavar="NAME",
                        help="announce the queue in the chat [chat.NAME] of the settings, which is "
                             "IRC or Discord; not "
                             "with --once, --since, --worker or --json")
    parser.add_argument("--nick", metavar="NICK", help="the nick to use with --chat "
                                                       "on IRC (default workq)")
    parser.set_defaults(run=run)
    parser.workq_mutates = False
    parser.workq_glance = None


def _seconds(value):
    try:
        seconds = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number of seconds") from None
    if seconds < 15:
        raise argparse.ArgumentTypeError("must be at least 15 seconds")
    return seconds


def _moment(value):
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).replace(microsecond=0)
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError("must be a time such as 2026-01-05T12:00:00Z") from None


@reporting_errors
def run(args):
    Queue(".").check_clone()
    if args.chat is not None:
        return _announce(args)
    if args.nick is not None:
        print("workq: --nick is only for --chat", file=sys.stderr)
        return 1
    watcher = watching.Watcher(".", since=args.since, worker=args.worker, once=args.once)

    def emit(event):
        if args.json:
            print(to_json(event.to_data(), indent=None), flush=True)
        else:
            print(event.line(), flush=True)

    try:
        if args.once:
            return 0 if watching.watch_once(watcher, emit) else 1
        watching.watch_loop(watcher, args.every, emit)
    except KeyboardInterrupt:
        return 130
    return 0


def _announce(args):
    other = [option for option, given in (("--once", args.once), ("--since", args.since),
                                          ("--worker", args.worker), ("--json", args.json))
             if given]
    if other:
        print(f"workq: --chat cannot be used with {', '.join(other)}", file=sys.stderr)
        return 1
    result = settings.build_settings(Queue("."))
    for error in result.errors:
        print(f"workq: error: {error}", file=sys.stderr)
    chat = announcing.allowed_chat(result, args.chat)
    if chat.speaks_discord():
        return _announce_in_discord(args, chat)
    target = announcing.target(chat)
    nick = announcing.check_nick(args.nick if args.nick is not None else "workq")
    if target.password and not target.tls:
        print(f"workq: warning: sending the password to {target.server} without TLS",
              file=sys.stderr)
    news = announcing.News(watching.Watcher("."), PullRequests(".").web())
    try:
        announcing.announce(news, target, nick, args.every, watching._now)
    except KeyboardInterrupt:
        return 130
    return 0


def _announce_in_discord(args, chat):
    if args.nick is not None:
        print("workq: --nick is only for IRC; Discord shows the name that the webhook has there",
              file=sys.stderr)
        return 1
    hook = discord.webhook(chat)
    news = announcing.News(watching.Watcher("."), PullRequests(".").web())
    try:
        discord.announce(news, hook, chat.name, args.every, watching._now)
    except KeyboardInterrupt:
        return 130
    return 0
