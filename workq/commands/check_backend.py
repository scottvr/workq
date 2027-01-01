"""Make one small paid call, to compare what workq records with what the provider charges."""
import os
import secrets
import sys

from workq import prices
from workq.anthropic import AnthropicAdapter
from workq.backend import Backend, BoundExceeded, CallFailed, CannotBound, Unsettled
from workq.commands.prices import show_changes
from workq.ledger import Ledger, LedgerError
from workq.openai import OpenAIAdapter

MESSAGES = [{"role": "user", "content": "Reply with the word ok."}]
ANTHROPIC, OPENAI = AnthropicAdapter.provider, "openai"
KEYS = {ANTHROPIC: "ANTHROPIC_API_KEY", OPENAI: "OPENAI_API_KEY"}


def register(subparsers):
    parser = subparsers.add_parser(
        "check-backend", help="make one small paid call and show what it cost",
        description="Make one small paid call to a model through the ledger, then print its bound, "
                    "usage and cost. The API key is read from an environment variable: "
                    f"{KEYS[ANTHROPIC]} for Anthropic, {KEYS[OPENAI]} for OpenAI, and the one that "
                    "--key-env names for any other endpoint.")
    parser.add_argument("--model", required=True,
                        help="a model ID, such as claude-haiku-4-5, or openai/gpt-6-luna for a "
                             "gateway")
    parser.add_argument("--provider", default=ANTHROPIC, metavar="NAME",
                        help="whose prices apply: anthropic, openai, bifrost, or a name that you "
                             "gave to `workq prices set`. All but anthropic use OpenAI's Chat "
                             "Completions API (default %(default)s)")
    parser.add_argument("--base-url", metavar="URL",
                        help="where the endpoint is, up to and including /v1, such as "
                             "http://localhost:8080/v1. Only openai has a default")
    parser.add_argument("--key-env", metavar="NAME",
                        help="the environment variable that holds the API key. Without it, an "
                             "endpoint other than Anthropic's and OpenAI's is sent no key")
    parser.add_argument("--daily-usd", required=True, metavar="USD",
                        help="the most to spend in a day, counting everything in the ledger")
    parser.add_argument("--per-task-usd", required=True, metavar="USD",
                        help="the most to spend on these checks, counting all earlier ones")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None


def run(args):
    if args.provider == ANTHROPIC and args.base_url is not None:
        return _fail("--base-url needs a --provider other than anthropic")
    if args.provider not in KEYS and args.base_url is None:
        return _fail(f"--provider {args.provider} needs a --base-url")
    variable = args.key_env or KEYS.get(args.provider)
    key = None if variable is None else os.environ.get(variable)
    if variable is not None and not key:
        return _fail(f"set {variable} to an API key for {args.provider}")
    ledger = Ledger()
    # Not work on any repo, so it gets names that no repo, task or commit can have.
    context = {"repo": "(none)", "task": "(check-backend)", "base": "(none)",
               "attempt": f"check-{secrets.token_hex(4)}"}
    try:
        ready = prices.ready(args.provider, args.model)
        if ready.refresh is not None:
            show_changes(ready.refresh)
        if args.provider == ANTHROPIC:
            adapter = AnthropicAdapter(args.model, key, ready.prices)
            request = {"messages": MESSAGES, "max_tokens": 100}
        else:
            adapter = OpenAIAdapter(args.model, key, ready.prices, provider=args.provider,
                                    base_url=args.base_url)
            request = {"messages": MESSAGES, "max_completion_tokens": 100}
        bound = adapter.bound(request)
        backend = Backend(adapter, ledger, **context, daily_cap=args.daily_usd,
                          task_cap=args.per_task_usd)
        print(f"model:  {args.model}\nledger: {ledger.path}\nbound:  ${bound:f}", flush=True)
        reply = backend.call(request)
    except (CannotBound, LedgerError, prices.PriceError, ValueError) as error:
        return _fail(f"nothing was sent: {error}")
    except CallFailed as error:
        return _fail(f"the call failed and cost ${error.cost}: {error}")
    except Unsettled as error:
        return _fail(f"the call might have been billed: {error}")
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
