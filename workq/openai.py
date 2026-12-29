"""Call models through OpenAI's Chat Completions API, or any endpoint that speaks it.

A request is a dict with the fields of the API's JSON body, and a reply's output is the completion
the API returns. `model` is the adapter's, so a request may leave it out. The base URL can be
OpenAI's, a gateway's such as Bifrost, or a server's on this machine. `provider` names the list in
`workq.prices` that says what the endpoint charges. Prices, billing rules and fields come from
these pages, all read on 2026-12-29:

- Request fields and `usage`:
  https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create
- Prices, long prompts, regional processing: https://developers.openai.com/api/docs/pricing
- Prompt caching: https://developers.openai.com/api/docs/guides/prompt-caching
- What the output limit covers: https://developers.openai.com/api/docs/guides/token-counting
- Regional hosts: https://developers.openai.com/api/docs/guides/data-residency
- Snapshots, for example: https://developers.openai.com/api/docs/models/gpt-5.4
- Bifrost's request, `usage` and routing fields:
  https://docs.getbifrost.ai/api-reference/chat-completions/create-a-chat-completion
- Bifrost's headers: https://docs.getbifrost.ai/providers/request-options,
  https://docs.getbifrost.ai/providers/response-headers and
  https://docs.getbifrost.ai/mcp/filtering
- Bifrost's retries: https://docs.getbifrost.ai/features/retries-and-fallbacks
- Reasoning through Bifrost: https://docs.getbifrost.ai/providers/reasoning
- Bifrost with OpenAI: https://docs.getbifrost.ai/providers/supported-providers/openai

**Why the bound is a bound.** Such an endpoint may have no way to count tokens, and a context
window is no limit either, because a gateway can use a model with a larger one. So input is bounded
by one token for each byte of the JSON body, plus `ADDED_TOKENS`. Every token of text stands for at
least one byte, so text cannot be more tokens than it has bytes. The body is counted as sent, with
other alphabets escaped to six bytes or more a character and all its JSON punctuation, which leaves
room for the markers put around each message and tool. Providers also add instructions of their own,
of no published size. `ADDED_TOKENS` is a wide margin for those and not a documented limit. If it is
ever too small, `Backend` raises BoundExceeded.

- **Output.** `max_completion_tokens` is required. It covers reasoning as well as the visible reply.
  Bifrost raises a value below 16 to 16, so that is the least allowed here. Bifrost fits the
  reasoning of Claude and Gemini models inside the same limit. Nothing says so for every provider,
  and one that ignored it would raise BoundExceeded.
- **Caching.** Each input token is billed once: as plain input, as a cache read, or as a cache
  write. From GPT-5.6 on, prompts are written to the cache without being asked, at more than the
  price of input. So all input is bounded at the highest of the three rates. Writes that last 12
  hours cost more again and are declined.
- **Long prompts.** Some models cost more above a prompt length. The bound uses the rates for the
  longest the prompt could be, and those are never lower.
- **Service tier.** Without `service_tier`, a setting of the OpenAI project applies, and that can be
  a tier at twice the price. So "default" is always sent, and a reply from another tier has no
  price.
- **Regional processing.** It costs more, and a reply does not show it. OpenAI's own address without
  a region in it does not do it. For any other address, every price includes the surcharge.

Anything billed by something other than its bytes is declined: images, audio, files, web search,
predicted output, more than one choice. So are reasoning blocks that a gateway returned, which can
stand for more tokens than they have bytes: leave them out of the message before sending it back.
So is every field not known here, because its cost is not known either.

**What the reply says.** The cost is worked out from `usage`. Where a count is missing, the dearest
reading applies: input that is not reported as cached costs what a cache write does if the model has
a price for those, and tokens that are only in the total count as output. If the reply also reports
a cost, the call is settled at the higher of the two. Every model that the reply or its headers name
needs a price in the table, and the dearest applies. A dated snapshot of the model that was asked
for has that model's price unless it has its own.

**What cannot be detected.** A gateway is trusted to report honestly. If it does not say so, workq
cannot know that it:

- sent the request to another model or provider than the reply names
- charges more than its catalog, or than the price set by hand, without reporting a cost
- tried several times and was billed for the attempts that failed, or ran out of time
- made other paid calls for the request, such as embeddings for a cache, or guardrails
- reports 0 cache writes because the provider did not say. Bifrost does not tell those apart
- added text or tools of its own. More than fits the bound raises BoundExceeded.

Set limits at the gateway and at the provider as well.
"""
import json
import re
from decimal import Decimal, InvalidOperation

from workq.backend import Adapter, CannotBound, Reply
from workq.calling import (MTOK, ApiError, check_key, check_url, listed, most_text_tokens, only,
                           post)

BASE_URL = "https://api.openai.com/v1"
BIFROST = "bifrost"  # the provider whose prices are Bifrost's catalog
TIMEOUT = 600  # seconds without any data
ADDED_TOKENS = 5_000
LEAST_OUTPUT = 16
REGIONAL = "regional"  # the multiplier for every rate when a region processes the request

# Input and output always have a price. A model may have none for cached input, which then costs the
# same as other input, or for cache writes, which then cannot be settled.
RATES = {"input", "output"}
OPTIONAL_RATES = {"cached_input", "cache_write"}

_GLOBAL_HOST = "api.openai.com"
_TIER = "default"
# No gateway tool may be added to a request: tools add input, and Bifrost can run some by itself and
# call the model again. The pages say that an empty value leaves none, but an empty header is easily
# lost on the way. Bifrost reads an empty value as a name that nothing has, so this does the same:
# https://github.com/maximhq/bifrost/blob/main/transports/bifrost-http/lib/ctx.go
_BIFROST_HEADERS = {"x-bf-mcp-include-clients": "workq-none",
                    "x-bf-mcp-include-tools": "workq-none",
                    "x-bf-prompt-cache-auto-inject": "false"}

# Every field that may be sent. Each is billed as tokens by its bytes, or not at all.
_REQUEST_FIELDS = {"model", "messages", "max_completion_tokens", "tools", "tool_choice",
                   "parallel_tool_calls", "response_format", "reasoning_effort", "verbosity",
                   "temperature", "top_p", "frequency_penalty", "presence_penalty", "seed", "stop",
                   "logit_bias", "logprobs", "top_logprobs", "metadata", "store", "user",
                   "safety_identifier", "service_tier", "prompt_cache_key", "prompt_cache_options"}
_MESSAGE_FIELDS = {"role", "content", "name", "tool_calls", "tool_call_id", "refusal"}
# Replies can carry these with nothing in them, and are sent back as they are.
_EMPTY_FIELDS = {"annotations", "audio", "function_call", "reasoning", "reasoning_content",
                 "reasoning_details"}
_PART_FIELDS = {"text": {"type", "text", "prompt_cache_breakpoint"},
                "refusal": {"type", "refusal"}}
_DATE = re.compile(r"-(?:\d{4}-\d{2}-\d{2}|\d{8})")

# The counts in `usage` that have a price. Any other that is not 0 has none.
_CACHED = ("cached_tokens", "cached_read_tokens")  # OpenAI's name and Bifrost's
_WRITTEN = ("cache_write_tokens", "cached_write_tokens")
# Writes by lifetime, and the lifetimes that the price of a write is for. Bifrost's names are in
# https://github.com/maximhq/bifrost/blob/main/core/schemas/chatcompletions.go
_LIFETIMES = {"cache_write_tokens_details": {"ttl_30m_tokens"},
              "cached_write_token_details": {"cached_write_tokens_5m", "cached_write_tokens_30m"}}
_PROMPT_COUNTS = {"text_tokens", *_LIFETIMES, *_CACHED, *_WRITTEN}
_OUTPUT_COUNTS = {"text_tokens", "reasoning_tokens", "accepted_prediction_tokens",
                  "rejected_prediction_tokens"}


class OpenAIAdapter(Adapter):
    """One model at one endpoint. `timeout` is in seconds.

    `prices` is a dict of Price by model, from `workq.prices.ready(provider, model)`. `api_key` is
    None for an endpoint that needs none. `base_url` is what comes before `/chat/completions`.
    """

    def __init__(self, model, api_key, prices, *, provider="openai", base_url=None,
                 timeout=TIMEOUT):
        if api_key is not None:
            check_key(api_key)
        self._url = check_url(BASE_URL if base_url is None else base_url)
        self.provider = provider
        self.model = model
        self._key = api_key
        self._prices = prices
        self._timeout = timeout

    def bound(self, request):
        """Return the most `request` could cost. The module's docstring explains why it is that."""
        price = self._price(self.model)
        if price is None:
            raise CannotBound(f"no known price for {self.model!r} from {self.provider}. "
                              "`workq prices --help` says how to add one")
        if not RATES <= price.rates(0).keys() <= RATES | OPTIONAL_RATES \
                or not price.multipliers.keys() <= {REGIONAL}:
            raise CannotBound(f"the price of {self.model!r} is not in the form this adapter knows")
        _check(request, self.model)
        tokens = most_text_tokens(self._body(request)) + ADDED_TOKENS
        rates = price.rates(tokens)
        dearest = max(rate for name, rate in rates.items() if name != "output")
        cost = tokens * dearest + request["max_completion_tokens"] * rates["output"]
        return cost * self._multiplier(price) / MTOK

    def send(self, request):
        """Send `request` once and return the completion with its cost.

        Only a failure to connect is known to be free. OpenAI's pages do not say whether errors are
        billed, and a gateway may have made several paid attempts before it reports one, so any
        other failure leaves the reservation open.
        """
        headers = {"content-type": "application/json"}
        if self._key is not None:
            headers["Authorization"] = f"Bearer {self._key}"
        if self.provider == BIFROST:
            headers.update(_BIFROST_HEADERS)
        status, received, answer = post(
            self._url, self._url.path.rstrip("/") + "/chat/completions",
            self._body(request).encode(), headers, self._timeout)
        if status != 200:
            raise ApiError(f"HTTP {status}: {self._describe(answer)}")
        try:
            message = json.loads(answer)
            cost = self._cost(message, received)
        except (ValueError, LookupError, TypeError, AttributeError) as error:
            raise ApiError("the reply is not a completion that can be priced: "
                           + self._scrub(repr(error))) from None
        except ApiError as error:
            raise ApiError(self._scrub(str(error))) from None
        return Reply(message, message["usage"], cost)

    def _body(self, request):
        return json.dumps({**request, "model": self.model, "service_tier": _TIER})

    def _multiplier(self, price):
        return 1 if self._url.hostname == _GLOBAL_HOST else price.multipliers.get(REGIONAL, 1)

    def _scrub(self, text):
        return text if self._key is None else text.replace(self._key, "[API key]")

    def _describe(self, answer):
        """What an error response says, without the key should it be quoted there."""
        try:
            error = json.loads(answer)["error"]
            text = ": ".join(str(error[name]) for name in ("type", "code", "message")
                             if error.get(name))
        except (ValueError, LookupError, TypeError, AttributeError):
            text = ""
        return self._scrub(text or answer.decode(errors="replace"))[:500]

    def _price(self, name):
        """The price of a model, or of the model asked for if `name` is a dated snapshot of it."""
        price = self._prices.get(name)
        if price is None and name.startswith(self.model) \
                and _DATE.fullmatch(name[len(self.model):]):
            price = self._prices.get(self.model)
        return price

    def _billed(self, message, headers):
        """The prices of every model that a reply names, or raise ApiError if one has none."""
        extra = message.get("extra_fields") or {}
        routing = extra.get("routing_info") or {}
        alias = routing.get("resolved_key_alias") or {}
        header = {name: headers.get(f"x-bifrost-routing-info-{name}")
                  for name in ("provider", "model", "alias-model-id", "server-side-fallback-model")}
        providers = {routing.get("provider"), extra.get("provider"),
                     header["provider"]} - {None, ""}
        models = {message["model"], routing.get("model"), alias.get("model_id"),
                  routing.get("server_side_fallback_model"), extra.get("resolved_model_used"),
                  header["model"], header["alias-model-id"],
                  header["server-side-fallback-model"]} - {None, ""}
        if not message["model"]:
            raise ApiError("the reply does not name its model, so it has no price")
        found = []
        for provider in providers or {None}:
            for model in models:
                price = next(filter(None, map(self._price, self._names(provider, model))), None)
                if price is None:
                    name = model if provider is None else f"{model} from {provider}"
                    raise ApiError(f"the reply names the model {name}, which has no known price "
                                   f"for {self.provider}. {self.model} was asked for")
                found.append(price)
        return found

    def _names(self, provider, model):
        """What the price table may call a model that a reply names, with the provider it names."""
        prefix, slash, _ = self.model.partition("/")
        if provider is None:
            return [model, f"{prefix}/{model}"] if slash else [model]
        if model.startswith(f"{provider}/") or not slash and model == self.model:
            return [model, f"{provider}/{model}"]
        return [f"{provider}/{model}"]

    def _cost(self, message, headers):
        usage = message["usage"]
        if message.get("service_tier") not in (None, _TIER, "standard"):
            raise ApiError(f"the reply came from the service tier {message['service_tier']!r}, "
                           "which has no known price")
        internal = (message.get("extra_fields") or {}).get("routing_metadata") or {}
        if internal.get("calls") or _any_count(usage.get("tool_usage")):
            raise ApiError("the reply reports other paid calls, which have no known price")
        costs = [_tokens_cost(price, usage) * self._multiplier(price)
                 for price in self._billed(message, headers)]
        return max(*costs, _reported_cost(usage))


def _tokens_cost(price, usage):
    """Price the tokens that `usage` counts, reading anything it leaves out as the dearest."""
    details = usage.get("prompt_tokens_details") or {}
    output_details = usage.get("completion_tokens_details") or {}
    unpriced = [name for given, known in ((details, _PROMPT_COUNTS),
                                          (output_details, _OUTPUT_COUNTS))
                for name, count in given.items() if name not in known and _any_count(count)]
    unpriced += [name for holder, known in _LIFETIMES.items()
                 for name, count in (details.get(holder) or {}).items()
                 if name not in known and _any_count(count)]
    if unpriced:
        raise ApiError(f"the reply counts tokens that have no known price: {', '.join(unpriced)}")
    prompt, output = _count(usage["prompt_tokens"]), _count(usage["completion_tokens"])
    if usage.get("total_tokens") is not None:
        # Some providers count reasoning only in the total.
        output = max(output, _count(usage["total_tokens"]) - prompt)
    if _count(output_details.get("reasoning_tokens") or 0) > output:
        raise ApiError("the reply counts more reasoning than output")
    rates = price.rates(prompt)
    cached = min(_counts(details, _CACHED), default=0)
    written = _counts(details, _WRITTEN)
    if written:
        written = max(written)
    else:
        # It does not say, and a write is the dearer reading.
        written = max(prompt - cached, 0) if "cache_write" in rates else 0
    if written and "cache_write" not in rates:
        raise ApiError("the reply counts cache writes, which have no known price for this model")
    if cached + written > prompt:
        raise ApiError("the reply counts more cached tokens than input")
    # Where a write costs less than plain input, an unreported one must not lower the cost.
    write_rate = rates.get("cache_write", 0)
    if not _counts(details, _WRITTEN):
        write_rate = max(write_rate, rates["input"])
    return ((prompt - cached - written) * rates["input"] + written * write_rate
            + cached * rates.get("cached_input", rates["input"])
            + output * rates["output"]) / MTOK


def _reported_cost(usage):
    """The cost in USD that `usage` reports, as an object from Bifrost or as a number, or 0."""
    cost = usage.get("cost")
    if isinstance(cost, dict):
        cost = cost.get("total_cost")
    if cost is None:
        return Decimal(0)
    try:
        # str gives back the shortest number that reads the same, which is what was sent.
        cost = Decimal(str(cost))
    except InvalidOperation:
        cost = Decimal("NaN")
    if not cost.is_finite() or cost < 0:
        raise ApiError("the reply reports a cost that is not an amount")
    return cost


def _count(value):
    if type(value) is not int or value < 0:
        raise ApiError(f"the reply has a token count that is not one: {value!r}")
    return value


def _counts(details, names):
    return [_count(details[name]) for name in names if details.get(name) is not None]


def _any_count(value):
    """Whether there is anything but zeros and empty values in `value`."""
    if isinstance(value, dict):
        return any(map(_any_count, value.values()))
    return bool(value)


def _check(request, model):
    """Raise CannotBound for anything in `request` whose cost is unknown."""
    only(request, _REQUEST_FIELDS, "the request")
    if request.get("model", model) != model:
        raise CannotBound(f"the request is for {request['model']!r}, not {model!r}")
    most = request.get("max_completion_tokens")
    if type(most) is not int or most < LEAST_OUTPUT:
        raise CannotBound(f"max_completion_tokens must be {LEAST_OUTPUT} or more, not {most!r}")
    if request.get("service_tier") not in (None, _TIER):
        raise CannotBound(f"no known price for service_tier {request['service_tier']!r}")
    _check_caching(request.get("prompt_cache_options"), "prompt_cache_options")
    form = request.get("response_format") or {}
    only(form, {"type", "json_schema"}, "response_format")
    for tool in listed(request.get("tools") or [], "tools"):
        only(tool, {"type", "function"}, "a tool")
        if tool.get("type") != "function":
            raise CannotBound(f"no known cost for the tool type {tool.get('type')!r}")
        only(tool.get("function"), {"name", "description", "parameters", "strict"}, "a function")
    for message in listed(request.get("messages"), "messages"):
        only(message, _MESSAGE_FIELDS | _EMPTY_FIELDS, "a message")
        filled = [name for name in _EMPTY_FIELDS if message.get(name)]
        if filled:
            raise CannotBound(f"no known cost for {', '.join(sorted(filled))} in a message. "
                              "Leave it out before sending a reply back")
        _check_content(message.get("content"))
        for call in listed(message.get("tool_calls") or [], "tool_calls"):
            only(call, {"id", "type", "function", "index"}, "a tool call")
            if call.get("type") not in (None, "function"):
                raise CannotBound(f"no known cost for a tool call of type {call['type']!r}")
            only(call.get("function"), {"name", "arguments"}, "the function of a tool call")


def _check_content(content):
    if content is None or isinstance(content, str):
        return
    for part in listed(content, "content"):
        kind = part.get("type") if isinstance(part, dict) else None
        if not isinstance(kind, str) or kind not in _PART_FIELDS:
            raise CannotBound(f"no known cost for a content part of type {kind!r}")
        only(part, _PART_FIELDS[kind], f"a {kind} part")
        _check_caching(part.get("prompt_cache_breakpoint"), "prompt_cache_breakpoint")


def _check_caching(options, where):
    if options is None:
        return
    only(options, {"mode", "ttl"}, where)
    if options.get("ttl") not in (None, "30m"):
        raise CannotBound(f"no known price for the cache lifetime {options['ttl']!r}")
