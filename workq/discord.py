"""Announce what happens to the queue in a Discord channel, for `workq watch --chat`.

A webhook takes one HTTPS request for each message. It only speaks: nothing is read from Discord
but the answer to each request. Whoever has the webhook's URL can post, so the URL is a secret, and
nothing here puts it in a message.
"""
import http.client
import json
import math
import os
import re
import ssl
import sys
import time
from dataclasses import dataclass, field

from workq import __version__, announcing
from workq.announcing import Lost, Refused, clean

HOST = "discord.com"
COPIED = "/api/webhooks/"  # the path in the URL that people copy from Discord, without a version
# Keep the version. Without one, Discord uses version 6 of its API, which gives Retry-After in
# milliseconds, and the announcer would wait a thousand times too long. From version 8 on, it is in
# seconds.
PATH = "/api/v10/webhooks/"
LIMIT = 2000  # the most characters Discord accepts in one message

_URL = re.compile(rf"https://{re.escape(HOST + COPIED)}([0-9]+)/([A-Za-z0-9_-]+)/?")
# What formats text, makes a link or names somebody. A colon counts only in front of something, as
# in a URL or an emoji.
_SPECIAL = re.compile(r"[\\`*_~|<>\[\]()#@]|:(?=\S)")
_SUPPRESS_EMBEDS = 1 << 2  # no preview under a message with a link
_ANSWER = 65536  # the most bytes read of an answer


class SlowDown(Exception):
    """Discord asks to wait this many seconds before the next message."""

    def __init__(self, seconds):
        super().__init__(seconds)
        self.seconds = seconds


@dataclass(frozen=True)
class Webhook:
    id: str = field(repr=False)
    token: str = field(repr=False)

    def post(self, content):
        """Post one message, or raise SlowDown, Refused, or Lost if another try may help."""
        body = json.dumps({"content": content, "allowed_mentions": {"parse": []},
                           "flags": _SUPPRESS_EMBEDS}).encode()
        headers = {"Content-Type": "application/json",
                   "User-Agent": f"DiscordBot (https://github.com/scottvr/workq, {__version__})"}
        # The default context checks the certificate and the name. Nothing turns that off.
        connection = http.client.HTTPSConnection(HOST, timeout=announcing.TIMEOUT,
                                                 context=ssl.create_default_context())
        try:
            # With `wait`, Discord answers after it has saved the message, and says if it did not.
            # http.client follows no redirect.
            connection.request("POST", f"{PATH}{self.id}/{self.token}?wait=true", body, headers)
            response = connection.getresponse()
            status = response.status
            if 200 <= status < 300:
                return
            answer = response.read(_ANSWER)
        except (OSError, http.client.HTTPException) as error:
            raise Lost(self._hide(f"cannot post to {HOST}: {str(error) or type(error).__name__}")
                       ) from None
        finally:
            connection.close()
        try:
            data = json.loads(answer)
        except (ValueError, RecursionError):
            data = None
        data = data if isinstance(data, dict) else {}
        if status == 429 and (seconds := _wait(response.headers, data)) is not None:
            raise SlowDown(seconds)
        if 300 <= status < 400:  # not where to, which may repeat the URL
            raise Lost(f"{HOST} answered with a redirect ({status}), which workq does not follow")
        reason = self._hide(f"{status} {data.get('message') or response.reason}")
        if 400 <= status < 500 and status not in (408, 429):
            raise Refused(f"{HOST} refused the webhook or the message: {reason}")
        raise Lost(f"{HOST} did not take the message: {reason}")

    def _hide(self, text):
        return clean(text).replace(self.token, "***").replace(self.id, "***")


def _wait(headers, data):
    """Return how many seconds Discord says to wait, the longest if it says several, or None."""
    told = []
    for value in (data.get("retry_after"), headers.get("Retry-After"),
                  headers.get("X-RateLimit-Reset-After")):
        try:
            seconds = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(seconds) and seconds >= 0:
            told.append(seconds)
    return max(told, default=None)


def webhook(chat, env=os.environ):
    """Return the Webhook of this allowed chat, or raise Refused without repeating the URL."""
    variable = chat.values["webhook_env"]
    url = env.get(variable, "")
    if not url:
        raise Refused(f"chat {chat.name} needs its webhook's URL, and the variable {variable} is "
                      "not set")
    match = _URL.fullmatch(url)
    if not match:
        raise Refused(f"what is in the variable {variable} is not a webhook URL of the form "
                      f"https://{HOST}{COPIED}ID/TOKEN. It is not shown here in case it is a "
                      "secret")
    return Webhook(match[1], match[2])


def _length(text):
    """Return the length in UTF-16 units, which is never less than in characters."""
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def compose(text, link):
    """Return `text` and `link` as one message that Discord accepts.

    The text is cut, never the link. It shows as it is: whatever could format it, or make a link or a mention, is escaped.
    """
    link = clean(link)
    tail = f" {link}" if link else ""
    escaped = _SPECIAL.sub(r"\\\g<0>", clean(text))
    room = LIMIT - _length(tail)
    if _length(escaped) <= room:
        return escaped + tail
    kept, used = [], 3
    for part in re.findall(r"\\.|.", escaped):  # an escape stays with what it escapes
        used += _length(part)
        if used > room:
            break
        kept.append(part)
    return "".join(kept) + "..." + tail


def announce(news, hook, name, every, now, clock=time.monotonic, sleep=time.sleep):
    """Keep announcing until interrupted. `now` returns the time that events are stamped with.

    Raise Refused if Discord says no.
    """
    waiting = []  # (text, link) not yet sent
    away, backoff = False, announcing.BACKOFF[0]
    look_at = send_at = clock()
    print(f"workq: announcing in chat {name}; the webhook is first used when there is news",
          file=sys.stderr, flush=True)
    while True:
        if clock() >= look_at:
            waiting += news.look(now())
            look_at = clock() + every
        if waiting and clock() >= send_at:
            message = compose(*waiting[0])
            try:
                hook.post(message)
            except SlowDown as slow:
                seconds = max(slow.seconds, announcing.GAP)
                send_at = clock() + seconds
                print(f"workq: {HOST} asks to slow down; waiting {seconds:g} s",
                      file=sys.stderr, flush=True)
            except Lost as error:
                away = True
                send_at = clock() + backoff
                print(f"workq: {error}; trying again in {backoff:g} s",
                      file=sys.stderr, flush=True)
                backoff = min(backoff * 2, announcing.BACKOFF[1])
            else:
                if away and len(waiting) > announcing.BACKLOG:
                    more = len(waiting) - announcing.BACKLOG
                    waiting[announcing.BACKLOG:] = [(f"and {more} more changes", "")]
                del waiting[0]
                away, backoff = False, announcing.BACKOFF[0]
                send_at = clock() + announcing.GAP
                print(message, flush=True)
        sleep(max((min(look_at, send_at) if waiting else look_at) - clock(), 0))
