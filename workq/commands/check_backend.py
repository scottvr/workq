"""Make one small paid call, to compare what workq records with what the provider charges."""
import os
import secrets
import sys

from workq import prices
from workq.anthropic import AnthropicAdapter
from workq.backend import Backend, BoundExceeded, CallFailed, CannotBound, Unsettled
from workq.commands.prices import show_changes
from workq.ledger import Ledger, LedgerError

REQUEST = {"max_tokens": 100, "messages": [{"role": "user", "content": "Reply with the word ok."}]}
KEY = "ANTHROPIC_API_KEY"


def register(subparsers):
    parser = subparsers.add_parser(
        "check-backend", help="make one small paid call and show what it cost",
        description="Make one small paid call to an Anthropic model through the ledger, then print "
                    f"its bound, usage and cost. The API key is read from {KEY}.")
    parser.add_argument("--model", required=True, help="a model ID, such as claude-haiku-4-5")
    parser.add_argument("--daily-usd", required=True, metavar="USD",
                        help="the most to spend in a day, counting everything in the ledger")
    parser.add_argument("--per-task-usd", required=True, metavar="USD",
                        help="the most to spend on these checks, counting all earlier ones")
    parser.set_defaults(run=run)


def run(args):
    key = os.environ.get(KEY)
    if not key:
        return _fail(f"set {KEY} to an Anthropic API key")
    ledger = Ledger()
    # Not work on any repo, so it gets names that no repo, task or commit can have.
    context = {"repo": "(none)", "task": "(check-backend)", "base": "(none)",
               "attempt": f"check-{secrets.token_hex(4)}"}
    try:
        ready = prices.ready(AnthropicAdapter.provider, args.model)
        if ready.refresh is not None:
            show_changes(ready.refresh)
        adapter = AnthropicAdapter(args.model, key, ready.prices)
        bound = adapter.bound(REQUEST)
        backend = Backend(adapter, ledger, **context, daily_cap=args.daily_usd,
                          task_cap=args.per_task_usd)
        print(f"model:  {args.model}\nledger: {ledger.path}\nbound:  ${bound:f}", flush=True)
        reply = backend.call(REQUEST)
    except (CannotBound, LedgerError, prices.PriceError, ValueError) as error:
        return _fail(f"nothing was sent: {error}")
    except CallFailed as error:
        return _fail(f"the call failed and cost ${error.cost}: {error}")
    except Unsettled as error:
        return _fail(f"the call may have been billed: {error}")
    except BoundExceeded as error:
        _show(error.usage, error.cost)
        return _fail(str(error))
    _show(reply.usage, reply.cost)
    return 0


def _show(usage, cost):
    print(f"usage:  {usage}\ncost:   ${cost:f}")


def _fail(message):
    print(f"workq check-backend: {message}", file=sys.stderr)
    return 1
