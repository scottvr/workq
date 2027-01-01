"""Let `workq worker` sit in the project's IRC channel, and show whether it works or waits.

It is there under the worker ID, set to away while it has no work, and says in the channel which
task it takes. It reads what the server sends to keep the connection, and ignores what people
write: nothing said there reaches the agent, and no model is involved. The connection has a thread
of its own, so that work never waits for chat.
"""
import re
import threading
import time

from workq import announcing
from workq.tasks import shorten

WAITING = "waiting for a task"
_LOOK = 0.2  # seconds between two looks at what the worker does now
_NICK_FIRST = r"A-Za-z\[\]\\`_^{|}"
_NICK_LENGTH = 28  # two less than `announcing` allows, for the number of a variant


def nick_for(worker):
    """Return the worker ID as a nick that IRC allows."""
    nick = re.sub(rf"[^{_NICK_FIRST}0-9-]", "-", worker)
    if not re.match(rf"[{_NICK_FIRST}]", nick):
        nick = f"w{nick}"
    return nick[:_NICK_LENGTH]


class _Connection(announcing.Connection):
    realname = "workq worker"
    farewell = "workq worker ended"


class Presence:
    """What the channel sees of one worker. Without a target it is nowhere, and does nothing."""

    def __init__(self, target, worker, note):
        self.target, self.note = target, note
        self.nick = nick_for(worker)
        self.state = (WAITING, None)  # (why it is away, or None; what it says in the channel)
        self.stop = threading.Event()
        self.thread = None

    def waits(self):
        self.state = (WAITING, None)

    def limited(self, reason, hours):
        """`reason` is that of the LimitReached, and `hours` those of the settings."""
        why = (f"outside its hours ({hours})" if reason.startswith("hours:")
               else "no more tasks today, because tasks_per_day is reached")
        self.state = (why, None)

    def works(self, task, text):
        self.state = (None, f"working on {task}: {shorten(text, 100)}")

    def __enter__(self):
        if self.target:
            self.thread = threading.Thread(target=self._stay, daemon=True)
            self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        if self.thread:
            self.thread.join(5.0)  # one that still tries to connect ends with the program

    def _stay(self):
        """Be in the channel until the worker ends, connecting again whenever that is needed."""
        connection, told, backoff = None, False, announcing.BACKOFF[0]
        connect_at, shown = 0.0, None
        try:
            while not self.stop.is_set():
                try:
                    if connection is None:
                        if time.monotonic() < connect_at:
                            self.stop.wait(min(connect_at - time.monotonic(), _LOOK))
                            continue
                        connection, shown = _Connection(self.target, self.nick), None
                        connection.open()
                    if connection.joined_at is not None:
                        if not connection.nick_said:
                            self.note(f"in {self.target.channel} as {connection.nick}")
                            connection.nick_said, told = True, False
                        state = self.state
                        if state != shown:
                            self._show(connection, *state)
                            shown = state
                    connection.wait(_LOOK)
                except announcing.Lost as error:
                    joined = connection.joined_at
                    if joined is not None and time.monotonic() - joined >= announcing.STABLE:
                        backoff = announcing.BACKOFF[0]
                    connection.close()
                    connection = None
                    if not told:
                        self.note(f"chat: {announcing.clean(error)}; the work goes on, and it "
                                  "tries again later")
                        told = True
                    connect_at = time.monotonic() + backoff
                    backoff = min(backoff * 2, announcing.BACKOFF[1])
        except announcing.Refused as error:
            self.note(f"chat: {announcing.clean(error)}; the work goes on without it")
        finally:
            if connection is not None:
                connection.close()

    def _show(self, connection, away, line):
        if away:
            connection.send(f"AWAY :{announcing.clean(away)}")
            return
        connection.send("AWAY")
        # A notice, which by the custom of IRC nobody's program answers.
        message = announcing.fit(line, "", self.target.channel, connection.nick)
        connection.send(f"NOTICE {self.target.channel} :{message}")


def of(settings, values, worker, note):
    """Return the Presence that the settings allow the worker, which may be nowhere.

    `values` are those of `[worker]`. It needs `presence = true` there, and an IRC chat that both
    the repo's and the operator's file allow. The first such chat is taken.
    """
    target = None
    if values["presence"]:
        chat = next((chat for chat in settings.chats if chat.allowed and chat.speaks_irc()), None)
        if chat is None:
            note("presence is on, but no IRC chat can be used; `workq settings` says what is "
                 "missing")
        else:
            try:
                target = announcing.target(chat)
            except announcing.Refused as error:
                note(f"chat: {error}; the work goes on without it")
            if target and target.password and not target.tls:
                note(f"warning: sending the password to {target.server} without TLS")
    return Presence(target, worker, note)
