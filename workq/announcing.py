"""Announce what happens to the queue in an IRC channel, for `workq watch --chat`.

`workq/discord.py` does it for Discord, with the same news at the same pace.

This only speaks. It reads what the server sends to keep the connection, and ignores what people
write: nothing said in the channel changes what it does.
"""
import os
import re
import select
import socket
import ssl
import sys
import time
import unicodedata
from dataclasses import dataclass

from workq.claims import ClaimsError
from workq.status import AVAILABLE
from workq.tasks import shorten

GAP = 2.0  # seconds between two lines to the channel
BACKOFF = (5.0, 300.0)  # the first and the longest wait before connecting again
STABLE = 60.0  # a connection that lasted this long starts the waits from the beginning
TIMEOUT = 60.0  # to connect, sign in and join
QUIET = 180.0  # after this long without a word from the server, ask whether it is there
ANSWER = 60.0  # and this long for any answer
BACKLOG = 10  # the most lines told after a lost connection, before a count
NICKS = 10  # the nick and its variants

_LIMIT = 512  # the bytes of an IRC line, with its CR and LF
_NICK = re.compile(r"[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}-]{0,29}")
_CHANNEL = re.compile(r"[#&+!][^\x00-\x20,:]{1,63}")  # at most 64 characters in all
_TAKEN = {"433", "436", "437"}
_NO_LOGIN = {"432", "464", "465"}
_NO_CHANNEL = {"403", "404", "405", "471", "473", "474", "475", "476", "477", "489"}


class Refused(ClaimsError):
    """The server or the settings say no, so trying again would not help."""


class Lost(Exception):
    """The connection is gone, and it is worth connecting again."""


@dataclass(frozen=True)
class Target:
    server: str
    port: int
    tls: bool
    channel: str
    password: str = ""


def allowed_chat(settings, name):
    """Return the settings of chat `name`, or raise Refused with why it cannot be used."""
    chat = next((chat for chat in settings.chats if chat.name == name), None)
    if chat is None:
        known = ", ".join(chat.name for chat in settings.chats) or "none"
        raise Refused(f"the settings have no [chat.{name}]; the chats they have: {known}")
    why = f"chat {name} cannot be used here; `workq settings` says what is missing"
    if not chat.allowed:
        if ((chat.speaks_discord() or chat.values["password_env"])
                and (problems := chat.setting_problems())):
            why = f"chat {name} cannot be used here: {'; '.join(problems)}"
        raise Refused(why)
    if not chat.speaks_irc() and not chat.speaks_discord():
        raise Refused(f"chat {name} is not an IRC chat or a Discord one, and watch can only "
                      "announce in those")
    return chat


def target(chat, env=os.environ):
    """Return where this allowed IRC chat is, or raise Refused with what is wrong."""
    name = chat.name
    if chat.unprintable() or not _CHANNEL.fullmatch(chat.values["channel"]):
        raise Refused(f"chat {name}: the server or the channel is not a name that IRC allows")
    variable = chat.values["password_env"]
    password = env.get(variable, "") if variable else ""
    if variable and not password:
        raise Refused(f"chat {name} needs a password, and the variable {variable} is not set")
    if any(c in password for c in "\r\n\0"):
        raise Refused(f"the password in {variable} has a line break in it")
    return Target(chat.values["server"], chat.values["port"], chat.values["tls"],
                  chat.values["channel"], password)


def check_nick(nick):
    if not _NICK.fullmatch(nick):
        raise Refused(f"not a nick that IRC allows: {nick!r}")
    return nick


def clean(text):
    """Return text as one line, without control or invisible formatting characters."""
    text = "".join(" " if unicodedata.category(c).startswith("C") else c for c in str(text))
    return " ".join(text.split())


def fit(text, link, channel, nick):
    """Return `text` and `link` as one message short enough to reach the channel whole.

    The server puts `:nick!user@host ` in front of what it passes on, so room is left for a user
    of 20 and a host of 63 characters. The text is cut, never the link.
    """
    prefix = len(f":{nick}!@ ") + 20 + 63
    room = _LIMIT - 2 - prefix - len(f"PRIVMSG {channel} :".encode())
    text, link = clean(text), clean(link)
    tail = f" {link}" if link else ""
    room -= len(tail.encode())
    if len(text.encode()) > room:
        text = text.encode()[:max(room - 3, 0)].decode(errors="ignore") + "..."
    return text + tail


class News:
    """Turn what a Watcher finds into (text, link) pairs."""

    def __init__(self, watcher, web=None):
        self.watcher = watcher
        self.web = web  # the repo's page, or None
        self.available = None  # the tasks that could be claimed, at the last look that could tell

    def look(self, now):
        news = []
        for event in self.watcher.look(now):
            line = self._event(event.kind, event.data)
            if line:
                news.append(line)
            if event.kind == "outage":
                print(f"workq: {clean(event.data['reason'])}", file=sys.stderr, flush=True)
        status = self.watcher.status
        if status is None:
            return news
        now_available = {}
        for entry in sorted(status.tasks, key=lambda entry: entry.task.line):
            if entry.state == AVAILABLE:
                # Not the ID: a task can be given one between two looks.
                key = (tuple(entry.task.heading), entry.task.text)
                now_available[key] = (entry.task.id or (entry.claim.task if entry.claim else None),
                                      entry.task.text)
        if self.available is not None:
            for key, (task_id, text) in now_available.items():
                if key not in self.available:
                    news.append((f"available: {task_id or 'a task'}: {shorten(text, 100)}", ""))
        self.available = set(now_available)
        return news

    def _event(self, kind, data):
        if kind not in ("claimed", "submitted", "paused", "merged"):
            return None
        task = data.get("task")
        claim = self.watcher.last_claims.get(task)
        if kind == "merged":
            if claim is None:  # not the pull request of a task
                return None
            # Somebody else may hold the task by now.
            worker = claim.worker if claim.branch == data["branch"] else None
            text = claim.text
        else:
            worker, text = data["worker"], data["text"]
        line = f"{kind}: {task}" + (f" by {worker}" if worker else "")
        detail = data.get("reason") if kind == "paused" else text
        if detail:
            line += f": {shorten(detail, 100)}"
        pr = data.get("pr")
        return line, f"{self.web}/pull/{pr}" if self.web and pr else ""


class Connection:
    """One connection to the server, from the greeting to the channel."""

    realname = "workq watch"
    farewell = "workq watch ended"

    def __init__(self, target, nick, clock=time.monotonic):
        self.target = target
        self.wanted = self.nick = nick
        self.clock = clock
        self.tries = 1
        self.joined_at = None
        self.nick_said = False
        self.asked_at = None  # when it asked a quiet server whether it is there
        self.buffer = b""
        self.sock = None
        self.opened_at = self.heard_at = 0.0

    def open(self):
        target = self.target
        try:
            sock = socket.create_connection((target.server, target.port), timeout=TIMEOUT)
            if target.tls:
                # The default context checks the certificate and the name. Nothing turns that off.
                context = ssl.create_default_context()
                try:
                    sock = context.wrap_socket(sock, server_hostname=target.server)
                except (OSError, ValueError):
                    sock.close()
                    raise
        except (OSError, ValueError) as error:
            raise Lost(f"cannot connect to {target.server}:{target.port}: {error}") from None
        self.sock = sock
        self.opened_at = self.heard_at = self.clock()
        if target.password:
            self.send(f"PASS :{target.password}")
        self.send(f"NICK {self.nick}")
        self.send(f"USER workq 0 * :{self.realname}")

    def send(self, line):
        try:
            self.sock.sendall(line.encode(errors="replace") + b"\r\n")
        except OSError as error:
            raise Lost(f"the connection broke: {error}") from None

    def say(self, message):
        self.send(f"PRIVMSG {self.target.channel} :{message}")

    def wait(self, seconds):
        """Handle what arrives within `seconds`, returning as soon as something has."""
        pending = getattr(self.sock, "pending", lambda: 0)()
        if pending or select.select([self.sock], [], [], max(seconds, 0))[0]:
            try:
                data = self.sock.recv(4096)
            except OSError as error:
                raise Lost(f"the connection broke: {error}") from None
            if not data:
                raise Lost("the server closed the connection")
            self.heard_at, self.asked_at = self.clock(), None
            *lines, self.buffer = (self.buffer + data).split(b"\n")
            self.buffer = self.buffer[-8 * _LIMIT:]
            for line in lines:
                self._handle(line.rstrip(b"\r").decode(errors="replace"))
        self._check_time()

    def _check_time(self):
        now = self.clock()
        if self.joined_at is None and now - self.opened_at > TIMEOUT:
            raise Lost(f"the server did not let us into {self.target.channel} in time")
        if self.asked_at is not None and now - self.asked_at > ANSWER:
            raise Lost("the server stopped answering")
        if self.asked_at is None and now - self.heard_at > QUIET:
            self.asked_at = now
            self.send("PING :workq")

    def _handle(self, line):
        prefix = ""
        if line.startswith("@"):  # message tags, which we did not ask for
            line = line.partition(" ")[2]
        if line.startswith(":"):
            prefix, _, line = line[1:].partition(" ")
        line, colon, last = line.partition(" :")
        words = line.split() + ([last] if colon else [])
        if not words:
            return
        command, args = words[0].upper(), words[1:]
        channel = self.target.channel.casefold()
        mine = prefix.partition("!")[0].casefold() == self.nick.casefold()
        if command == "PING":
            self.send(f"PONG :{args[-1] if args else ''}")
        elif command == "001" and args:
            self.nick = args[0]
            self.send(f"JOIN {self.target.channel}")
        elif command == "JOIN" and mine and args and args[0].casefold() == channel:
            self.joined_at = self.clock()
        elif command in _TAKEN and self.joined_at is None:
            if self.tries >= NICKS:
                raise Refused(f"the nick {self.wanted} and its variants are all taken")
            self.nick = f"{self.wanted}{self.tries}"
            self.tries += 1
            self.send(f"NICK {self.nick}")
        elif command in _NO_LOGIN:
            raise Refused(f"the server refused the login: {self._reason(args)}")
        elif command in _NO_CHANNEL:
            raise Refused(f"the server refused {self.target.channel}: {self._reason(args)}")
        elif command == "KICK" and len(args) > 1 and args[1].casefold() == self.nick.casefold():
            raise Refused(f"kicked from {self.target.channel}: {self._reason(args[2:])}")
        elif command == "ERROR":
            raise Lost(f"the server closed the connection: {self._reason(args)}")

    def _reason(self, args):
        text = clean(args[-1] if args else "no reason given")
        return text.replace(self.target.password, "***") if self.target.password else text

    def close(self):
        if self.sock is None:
            return
        try:
            self.sock.sendall(f"QUIT :{self.farewell}\r\n".encode())
        except OSError:
            pass
        self.sock.close()
        self.sock = None


def announce(news, target, nick, every, now, clock=time.monotonic):
    """Keep announcing until interrupted. `now` returns the time that events are stamped with.

    Raise Refused if the server says no, or cannot be reached the first time.
    """
    waiting = []  # (text, link) not yet sent
    connection, been_in, backoff = None, False, BACKOFF[0]
    connect_at = look_at = send_at = clock()
    try:
        while True:
            if clock() >= look_at:
                waiting += news.look(now())
                look_at = clock() + every
            try:
                if connection is None and clock() >= connect_at:
                    connection = Connection(target, nick, clock)
                    connection.open()
                if connection is not None and connection.joined_at is not None:
                    if not connection.nick_said:
                        print(f"workq: announcing in {target.channel} as {connection.nick}",
                              file=sys.stderr, flush=True)
                        connection.nick_said = True
                        if been_in and len(waiting) > BACKLOG:
                            more = len(waiting) - BACKLOG
                            waiting[BACKLOG:] = [(f"and {more} more changes", "")]
                        been_in = True
                    if waiting and clock() >= send_at:
                        message = fit(*waiting[0], target.channel, connection.nick)
                        connection.say(message)
                        del waiting[0]
                        send_at = clock() + GAP
                        print(message, flush=True)
                until = look_at
                if connection is None:
                    until = min(until, connect_at)
                    time.sleep(max(until - clock(), 0))
                    continue
                if connection.joined_at is not None and waiting:
                    until = min(until, send_at)
                connection.wait(min(until - clock(), 1.0))
            except Lost as error:
                if not been_in:
                    raise Refused(str(error)) from None
                joined = connection.joined_at
                if joined is not None and clock() - joined >= STABLE:
                    backoff = BACKOFF[0]
                connection.close()
                connection = None
                print(f"workq: {clean(error)}; connecting again in {backoff:g} s",
                      file=sys.stderr, flush=True)
                connect_at = clock() + backoff
                backoff = min(backoff * 2, BACKOFF[1])
    finally:
        if connection is not None:
            connection.close()
