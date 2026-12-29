"""Make model calls without passing the owner's caps.

`Backend.call` is the only way a worker calls a model. It reserves the most the request could cost,
sends it, and settles the reservation at what it did cost. An `Adapter` knows one provider: how to
bound a request, how to send it, and what the answer cost. Requests, outputs and usage are the
adapter's own shapes, and nothing here looks inside them.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Any


class CannotBound(Exception):
    """There is no telling what the request could cost at most, so it was not sent."""


class CallFailed(Exception):
    """The call produced no reply, but its cost is known: 0 if the provider charges nothing."""

    def __init__(self, message, *, cost=0, usage=None):
        super().__init__(message)
        self.cost = cost
        self.usage = usage


class Unsettled(Exception):
    """The request may have been billed, but its cost could not be determined or recorded.

    `reservation` stays open and keeps counting in full until someone settles it in the ledger.
    `reply` is what came back, or None.
    """

    def __init__(self, message, reservation, reply=None):
        super().__init__(message)
        self.reservation = reservation
        self.reply = reply


@dataclass(frozen=True)
class Reply:
    """What came back. `usage` is what the provider reported, as a JSON-serializable value."""

    output: Any
    usage: Any
    cost: Decimal | int | str  # USD


class Adapter(ABC):
    """One model from one provider. Set `provider` and `model`, the names to record, on each."""

    provider: str
    model: str

    @abstractmethod
    def bound(self, request):
        """Return the most `send(request)` could cost in USD, as a Decimal, int or str.

        Include everything billable: input, the most output allowed, and any other feature the
        request turns on. A free model returns 0. Raise CannotBound if there is no such limit.
        This must not cost anything itself.
        """

    @abstractmethod
    def send(self, request):
        """Send the request that was bounded, and return a Reply.

        Send it once. A retry can be billed again, so it has to be a new call with a reservation of
        its own; turn off automatic retries in any client this uses. Raise CallFailed only when the
        cost is certain. After any other exception, a timeout for example, the call is assumed to
        have been billed.
        """


class Backend:
    """Calls to one adapter on behalf of one attempt, under the owner's caps.

    `base` is the commit the attempt started from.
    """

    def __init__(self, adapter, ledger, *, repo, task, attempt, base, daily_cap, task_cap):
        self.adapter = adapter
        self.ledger = ledger
        self._context = {"repo": repo, "task": task, "attempt": attempt, "base": base,
                         "provider": adapter.provider, "model": adapter.model,
                         "daily_cap": daily_cap, "task_cap": task_cap}

    def call(self, request):
        """Send `request` and return the Reply.

        CannotBound and OverCap mean that the request was declined. CallFailed means that it
        failed at a known cost, now settled. Unsettled means that it may have been billed. Any other
        Exception, such as a LedgerError, was raised before anything was sent.
        """
        reservation = self.ledger.reserve(usd=self.adapter.bound(request), **self._context)
        # From here on, only a cost the adapter vouches for may close the reservation.
        reply = None
        try:
            try:
                reply = self.adapter.send(request)
            except CallFailed as failure:
                self.ledger.settle(reservation.id, failure.cost, usage=failure.usage)
                raise
            self.ledger.settle(reservation.id, reply.cost, usage=reply.usage)
        except CallFailed:
            raise
        except Exception as error:
            raise Unsettled(f"reservation {reservation.id} of ${reservation.bound} stays open: "
                            f"{error!r}", reservation, reply) from error
        return reply


class FakeAdapter(Adapter):
    """An adapter for tests, which contacts nothing. `sent` lists the requests it was sent.

    `bound` and `outcome` are what `bound` and `send` return. An exception is raised instead, and a
    function is called with the request.
    """

    def __init__(self, bound="0.01", outcome=Reply("ok", {"calls": 1}, "0.01"), *,
                 provider="fake", model="fake-1"):
        self.provider = provider
        self.model = model
        self.sent = []
        self._bound = bound
        self._outcome = outcome

    def bound(self, request):
        return _act(self._bound, request)

    def send(self, request):
        self.sent.append(request)
        return _act(self._outcome, request)


def _act(script, request):
    if callable(script):
        script = script(request)
    if isinstance(script, BaseException):
        raise script
    return script
