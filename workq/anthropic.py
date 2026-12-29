"""Call Claude models through Anthropic's Messages API, within a bound on cost.

A request is a dict with the fields of the Messages API's JSON body, and a reply's output is the
message the API returns. `model` is the adapter's, so a request may leave it out.

Prices, limits and billing rules come from these pages, all read on 2026-12-29:

- Prices: https://platform.claude.com/docs/en/about-claude/pricing
- Model IDs, context windows and output limits:
  https://platform.claude.com/docs/en/models/overview
- Request fields and `usage`: https://platform.claude.com/docs/en/api/messages/create
- Headers: https://platform.claude.com/docs/en/api/overview
- API version: https://platform.claude.com/docs/en/api/versioning
- Errors and size limits: https://platform.claude.com/docs/en/api/errors
- What happens when input exceeds the context window:
  https://platform.claude.com/docs/en/build-with-claude/context-windows
- Thinking: https://platform.claude.com/docs/en/build-with-claude/thinking/pricing
- Thinking sent back:
  https://platform.claude.com/docs/en/build-with-claude/thinking/reference/blocks and
  https://platform.claude.com/docs/en/build-with-claude/thinking/reference/context-and-caching
- Prompt caching: https://platform.claude.com/docs/en/build-with-claude/prompt-caching and
  https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-use-with-prompt-caching
- Refusals:
  https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback/pricing
- US-only inference: https://platform.claude.com/docs/en/manage-claude/data-residency
- Tokens: https://platform.claude.com/docs/en/about-claude/glossary
- Token counting: https://platform.claude.com/docs/en/build-with-claude/token-counting

**Why the bound is a bound.** Output, thinking included, cannot pass `max_tokens` unless a request
uses server tools, and those are declined. Input is harder. The token counting endpoint calls its
own answer an estimate, so it is not used. There are two limits, and the lower one applies:

1. The model's context window. The API rejects longer input. This is documented and certain, but
   it is a lot of money for a short prompt.
2. One token for each byte of the JSON body, plus `ADDED_TOKENS`. The glossary's smallest token is
   a byte, so text cannot be more tokens than it has bytes. The body is counted as sent, with other
   alphabets escaped to six bytes or more a character and every message's JSON punctuation
   included, which leaves room for the markers put around each message. The API also adds system
   prompts of its own for tools and for thinking. The largest listed for tools is 804 tokens. The
   one for thinking has no published size, so `ADDED_TOKENS` is a wide margin and not a documented
   limit. If it is ever too small, `Backend` raises BoundExceeded.

**Thinking sent back.** Bytes say nothing about a thinking block from an earlier reply. It is billed
as input at the length of the full thinking, which the block holds encrypted in its signature, and
not at the length of the summary it shows. But that thinking was billed once before, as part of the
`output_tokens` of the reply it came from. So the adapter remembers the blocks of every reply it
returns, and counts the reply's `output_tokens` in place of their text and signatures:

- `output_tokens` includes the full thinking and is the number that is billed. `thinking_tokens` is
  not used, because it leaves out progress updates, which also come in thinking blocks, and is
  documented as slightly inexact.
- All the blocks of one reply together were part of one `output_tokens`, so it counts once, or as
  often as the request repeats a block.
- Blocks that the API strips or drops are not billed, which only makes the cost lower.
- The rest of the reply is counted by its bytes as well, since it is ordinary input.

A block is traced only if it is exactly as this adapter returned it. Any other, such as one from
before a restart, could stand for any amount of thinking, so the context window bounds the request.

**Prompt caching.** Each input token is billed once: as plain input, as a cache write, or as a cache
read. All three count towards the context window and the length of a prompt, so caching changes the
price of the input and not the limit on its tokens. Whether a prefix is still cached cannot be known
before sending, so a bound never counts on a read. It prices all the input as written, the dearest
of the three: 1.25 times the input price, or 2 times if any marker asks for an hour. The saving
shows when the call is settled at what the API reports, and that makes room under the caps.

Caching has to be asked for, but the caching page also says that thinking blocks sent back are
cached "even without explicit `cache_control` markers". It does not say whether that is billed, so
a request that sends thinking back is always bounded at the price of a cache write or more.

Anything else that is billed by something other than its bytes, or at another rate, is declined:
images, documents, server tools, fast mode. So is every field not known here, because its cost is
not known either.
"""
import http.client
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import urlsplit

from workq.backend import Adapter, CallFailed, CannotBound, Reply

BASE_URL = "https://api.anthropic.com"
API_VERSION = "2026-10-21"
TIMEOUT = 600  # seconds without any data; Anthropic advises streaming for anything longer
ADDED_TOKENS = 5_000
US_ONLY = Decimal("1.1")  # multiplies every token price when inference is kept in the US
CACHE_WRITE = {"5m": Decimal("1.25"), "1h": Decimal(2)}  # multiply the input price, by lifetime

_MTOK = 10**6
_LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")


@dataclass(frozen=True)
class Model:
    """Prices in USD per million tokens, and limits in tokens."""

    input: Decimal
    output: Decimal
    window: int = 1_000_000
    max_output: int = 128_000
    us_only: bool = True  # whether it has US-only inference, at a higher price
    long_prompt: int | None = None  # prompts longer than this pay the two prices below
    long_input: Decimal | None = None
    long_output: Decimal | None = None
    cache_read: Decimal = Decimal("0.1")  # multiplies the input price

    def cost(self, inputs, output_tokens, multiplier):
        """Price a call. `inputs` lists (tokens, what multiplies the input price for them)."""
        prompt = sum(tokens for tokens, _ in inputs)
        long = self.long_prompt is not None and prompt > self.long_prompt
        input_price = self.long_input if long else self.input
        output_price = self.long_output if long else self.output
        input_cost = sum(tokens * rate for tokens, rate in inputs) * input_price
        return (input_cost + output_tokens * output_price) * multiplier / _MTOK


def _model(input_price, output_price, **limits):
    return Model(Decimal(input_price), Decimal(output_price), **limits)


_FORTIETH, _TWENTIETH = Decimal("0.025"), Decimal("0.05")  # the lower prices for cache reads
_FABLE_5 = _model(10, 50)
_FABLE_5_1 = _model(10, 50, cache_read=_FORTIETH)
_FABLE_5_2 = _model(8, 40, cache_read=_FORTIETH)
_OPUS_5 = _model(5, 25)
_OPUS_4_5 = _model(5, 25, window=200_000, max_output=64_000, us_only=False)
_HAIKU_4_5 = _model(1, 5, window=200_000, max_output=64_000, us_only=False)

# Models that Anthropic still serves itself. One that is missing here is declined.
MODELS = {
    "claude-fable-5-2": _FABLE_5_2,
    "claude-mythos-5-2": _FABLE_5_2,
    "claude-fable-5-1": _FABLE_5_1,
    "claude-mythos-5-1": _FABLE_5_1,
    "claude-fable-5": _FABLE_5,
    "claude-mythos-5": _FABLE_5,
    "claude-opus-5-6": _model(4, 20, cache_read=_TWENTIETH),
    "claude-opus-5-5": _model(4, 20, cache_read=_TWENTIETH),
    "claude-opus-5": _OPUS_5,
    "claude-opus-4-8": _OPUS_5,
    "claude-opus-4-7": _OPUS_5,
    "claude-opus-4-6": _OPUS_5,
    "claude-opus-4-5": _OPUS_4_5,
    "claude-opus-4-5-20251101": _OPUS_4_5,
    "claude-sonnet-5-6": _model(2, 10, cache_read=_TWENTIETH),
    "claude-sonnet-5-5": _model(2, 10, cache_read=_TWENTIETH),
    "claude-sonnet-5": _model(2, 10),
    "claude-sonnet-4-6": _model(3, 15),
    "claude-haiku-5-5": _model("0.10", "0.50", long_prompt=100_000, long_input=Decimal("0.50"),
                               long_output=Decimal("2.50")),
    "claude-haiku-4-5": _HAIKU_4_5,
    "claude-haiku-4-5-20251001": _HAIKU_4_5,
}

# Every field that may be sent. Each is billed as tokens by its bytes, or not at all.
_REQUEST_FIELDS = {"model", "max_tokens", "messages", "system", "stop_sequences", "thinking",
                   "tools", "tool_choice", "output_config", "inference_geo", "metadata",
                   "cache_control"}
_OPTION_FIELDS = {
    "thinking": {"type", "budget_tokens", "display"},
    "tool_choice": {"type", "name", "disable_parallel_tool_use"},
    "output_config": {"effort"},
    "cache_control": {"type", "ttl"},
}
_TOOL_FIELDS = {"type", "name", "description", "input_schema", "cache_control"}
_BLOCK_FIELDS = {
    "text": {"type", "text", "citations", "cache_control"},
    "tool_use": {"type", "id", "name", "input", "caller", "cache_control"},
    "tool_result": {"type", "tool_use_id", "content", "is_error", "cache_control"},
    "thinking": {"type", "thinking", "signature"},
    "redacted_thinking": {"type", "data"},
}
# The blocks that hold thinking, and the field that has all of it, encrypted.
_THINKING = {"thinking": "signature", "redacted_thinking": "data"}


class ApiError(Exception):
    """The API answered with an error, or with something that cannot be priced."""


@dataclass
class _Found:
    """What a request contains that its bytes do not price."""

    thinking: list = field(default_factory=list)  # thinking blocks sent back
    lifetimes: set = field(default_factory=set)  # of the cache entries it asks for


class AnthropicAdapter(Adapter):
    """One Claude model, called with an API key. `timeout` is in seconds.

    Use one adapter for a whole conversation: it remembers the thinking in the replies it returned,
    and without that a request that sends thinking back is bounded by the context window.
    """

    provider = "anthropic"

    def __init__(self, model, api_key, *, base_url=None, timeout=TIMEOUT):
        # http.client puts a header it rejects into its exception, so reject a bad key first.
        if not isinstance(api_key, str) or not re.fullmatch(r"[!-~]+", api_key):
            raise ValueError("the API key is empty or has characters that no key has")
        url = urlsplit(BASE_URL if base_url is None else base_url)
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in _LOCAL_HOSTS):
            raise ValueError("the API key may only be sent over HTTPS")
        self.model = model
        self._key = api_key
        self._url = url
        self._timeout = timeout
        self._billed = []  # the output tokens of each reply that had thinking
        self._source = {}  # the index in _billed for each thinking block, by _identity

    def bound(self, request):
        """Return the most `request` could cost. The module's docstring explains why it is that."""
        model = self._priced()
        found = _check(request, self.model, model)
        input_tokens = model.window
        thinking_tokens = self._thinking_tokens(found.thinking)
        if thinking_tokens is not None:
            text = _most_text_tokens(self._body(_without_thinking(request)))
            input_tokens = min(input_tokens, text + thinking_tokens + ADDED_TOKENS)
        lifetimes = found.lifetimes | ({"5m"} if found.thinking else set())
        rate = max((CACHE_WRITE[lifetime] for lifetime in lifetimes), default=1)
        # Without `inference_geo` the workspace's default applies, and that can be US-only.
        multiplier = US_ONLY if model.us_only else 1
        return model.cost([(input_tokens, rate)], request["max_tokens"], multiplier)

    def send(self, request):
        """Send `request` once and return the message with its cost.

        Only two failures are known to be free. If there is no connection, nothing was sent. And a
        413 is documented as coming from a proxy before the request reaches the API. Anthropic's
        pages do not say whether other errors are billed, not even 401 or 429, so they leave the
        reservation open.
        """
        body = self._body(request).encode()
        address = (self._url.hostname, self._url.port)
        if self._url.scheme == "https":
            connection = http.client.HTTPSConnection(*address, timeout=self._timeout)
        else:
            connection = http.client.HTTPConnection(*address, timeout=self._timeout)
        try:
            try:
                connection.connect()
            except OSError as error:
                raise CallFailed(f"cannot connect to {self._url.hostname}: {error}") from error
            # http.client neither retries nor follows redirects.
            connection.request("POST", "/v1/messages", body, {
                "Authorization": f"Bearer {self._key}",
                "anthropic-version": API_VERSION,
                "content-type": "application/json",
            })
            response = connection.getresponse()
            answer = response.read()
        finally:
            connection.close()
        if response.status != 200:
            message = f"HTTP {response.status}: {self._describe(answer)}"
            raise CallFailed(message) if response.status == 413 else ApiError(message)
        message = json.loads(answer)
        reply = Reply(message, message["usage"], self._cost(message))
        self._remember(message)
        return reply

    def _remember(self, message):
        """Note how many output tokens cover each thinking block of a reply."""
        blocks = [block for block in message.get("content") or [] if _identity(block)]
        if not blocks:
            return
        self._billed.append(message["usage"]["output_tokens"])
        for key in map(_identity, blocks):
            known = self._source.get(key)
            if known is None or self._billed[known] < self._billed[-1]:
                self._source[key] = len(self._billed) - 1

    def _thinking_tokens(self, blocks):
        """The most tokens these thinking blocks can be, or None if one cannot be traced."""
        copies = {}  # for each reply, how often the request repeats a block of it
        for key, count in Counter(map(_identity, blocks)).items():
            if key not in self._source:
                return None
            source = self._source[key]
            copies[source] = max(count, copies.get(source, 0))
        return sum(self._billed[source] * count for source, count in copies.items())

    def _priced(self):
        if self.model not in MODELS:
            raise CannotBound(f"no known price for the model {self.model!r}")
        return MODELS[self.model]

    def _body(self, request):
        return json.dumps({**request, "model": self.model})

    def _describe(self, answer):
        """What an error response says, without the key should it be quoted there."""
        try:
            data = json.loads(answer)
            text = f"{data['error']['type']}: {data['error']['message']}"
            if data.get("request_id"):
                text += f" ({data['request_id']})"
        except (ValueError, LookupError, TypeError):
            text = answer[:200].decode(errors="replace")
        return text.replace(self._key, "[API key]")

    def _cost(self, message):
        """Price what the API reports, or raise ApiError if any of it has no price here.

        A refusal is priced like any other reply. Some are free, but which ones can change.
        """
        model, usage = self._priced(), message["usage"]
        unpriced = []
        if any((usage.get("server_tool_use") or {}).values()):
            unpriced.append("server_tool_use")
        unpriced += [f"{name} {usage[name]!r}" for name in ("service_tier", "speed")
                     if usage.get(name) not in (None, "standard")]
        if MODELS.get(message["model"]) != model:
            unpriced.append(f"model {message['model']!r}")
        if unpriced:
            raise ApiError(f"message {message.get('id')} was billed for something that was not "
                           f"asked for: {', '.join(unpriced)}")
        written = usage.get("cache_creation") or {}
        inputs = [(usage["input_tokens"], 1),
                  (usage.get("cache_read_input_tokens") or 0, model.cache_read),
                  *((written.get(f"ephemeral_{lifetime}_input_tokens") or 0, rate)
                    for lifetime, rate in CACHE_WRITE.items())]
        counts = [usage["output_tokens"], *(tokens for tokens, _ in inputs)]
        if not all(type(count) is int and count >= 0 for count in counts):
            raise ApiError(f"message {message.get('id')} has no usable token counts")
        # The two lifetimes have different prices, so the total alone is not enough.
        if sum(tokens for tokens, _ in inputs[2:]) != (
                usage.get("cache_creation_input_tokens") or 0):
            raise ApiError(f"message {message.get('id')} does not say how long its cache writes "
                           "last, so they have no price")
        standard = not model.us_only or usage.get("inference_geo") == "global"
        return model.cost(inputs, usage["output_tokens"], 1 if standard else US_ONLY)


def _check(request, model_id, model):
    """Raise CannotBound for anything in `request` whose cost is unknown, or return a _Found."""
    if not isinstance(request, dict):
        raise CannotBound("a request must be a dict")
    _only(request, _REQUEST_FIELDS, "the request")
    if request.get("model", model_id) != model_id:
        raise CannotBound(f"the request is for {request['model']!r}, not {model_id!r}")
    most = request.get("max_tokens")
    if type(most) is not int or not 1 <= most <= model.max_output:
        raise CannotBound(f"max_tokens must be from 1 to {model.max_output}, not {most!r}")
    for name, allowed in _OPTION_FIELDS.items():
        _only(request.get(name) or {}, allowed, name)
    if request.get("inference_geo") not in (None, "global", "us"):
        raise CannotBound(f"no known price for inference_geo {request['inference_geo']!r}")
    found = _Found()
    _check_marker(request, found)
    for tool in _list(request.get("tools") or [], "tools"):
        _only(tool, _TOOL_FIELDS, "a tool")
        if tool.get("type") not in (None, "custom"):
            raise CannotBound(f"no known cost for the tool type {tool['type']!r}")
        _check_marker(tool, found)
    _check_content(request.get("system") or [], {"text"}, found)
    for message in _list(request.get("messages"), "messages"):
        _only(message, {"role", "content"}, "a message")
        _check_content(message.get("content"), _BLOCK_FIELDS, found)
    return found


def _check_content(content, kinds, found):
    """Check text or a list of blocks, and add what needs pricing to `found`."""
    if isinstance(content, str):
        return
    for block in _list(content, "content"):
        kind = block.get("type") if isinstance(block, dict) else None
        if not isinstance(kind, str) or kind not in kinds:
            raise CannotBound(f"no known cost for a content block of type {kind!r}")
        _only(block, _BLOCK_FIELDS[kind], f"a {kind} block")
        # Replies carry these two, and are sent back as they are. Other values involve features
        # that are declined.
        if block.get("citations") or block.get("caller") not in (None, {"type": "direct"}):
            raise CannotBound(f"no known cost for the citations or caller of a {kind} block")
        _check_marker(block, found)
        if kind == "tool_result":
            _check_content(block.get("content") or [], {"text"}, found)
        if kind in _THINKING:
            found.thinking.append(block)


def _check_marker(holder, found):
    """Add the lifetime that `holder` asks the cache for, if it does."""
    marker = holder.get("cache_control")
    if marker is None:
        return
    _only(marker, _OPTION_FIELDS["cache_control"], "cache_control")
    lifetime = "5m" if marker.get("ttl") is None else marker["ttl"]
    # A list, because a value that cannot be hashed cannot be looked up in a dict.
    if marker.get("type") != "ephemeral" or lifetime not in list(CACHE_WRITE):
        raise CannotBound(f"no known price for cache_control {marker!r}")
    found.lifetimes.add(lifetime)


def _identity(block):
    """A key for a thinking block that holds its full thinking, or None for any other value."""
    kind = block.get("type") if isinstance(block, dict) else None
    if kind not in list(_THINKING) or not block.get(_THINKING[kind]):
        return None
    return json.dumps(block, sort_keys=True)


def _without_thinking(request):
    """`request` with each thinking block reduced to its type."""
    def reduced(content):
        if isinstance(content, str):
            return content
        return [{"type": block["type"]} if block["type"] in _THINKING else block
                for block in content]
    return {**request, "messages": [{**message, "content": reduced(message["content"])}
                                    for message in request["messages"]]}


def _only(value, allowed, where):
    if not isinstance(value, dict):
        raise CannotBound(f"{where} must be a dict")
    unknown = [str(name) for name in value if name not in allowed]
    if unknown:
        raise CannotBound(f"no known cost for {', '.join(unknown)} in {where}")


def _list(value, where):
    if not isinstance(value, list):
        raise CannotBound(f"{where} must be a list")
    return value


def _most_text_tokens(body):
    """The bytes of a JSON body, or of its text in compatibility form if that is longer.

    Some tokenizers normalize text first, and a few characters then become many.
    """
    text = unicodedata.normalize("NFKC", json.dumps(json.loads(body), ensure_ascii=False))
    return max(len(body), len(text.encode(errors="surrogatepass")))
