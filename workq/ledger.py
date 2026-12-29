"""Keep this contributor's spending under their caps.

Before a billable call, reserve the most it could cost. Afterwards, settle the reservation with
what it did cost. If the outcome is unknown, leave it alone: an unsettled reservation keeps
counting in full, across restarts, until someone settles it.

- The daily cap covers everything in the ledger, whatever the repo. Days are UTC. A reservation
  counts today however old it is, and once settled its cost counts on the day it was settled.
- The per-task cap covers every attempt on one task of one repo, on any day.

It also records why each attempt ended.

The ledger is an SQLite file, shared by every worker on this machine that shares the budget. Any
failure to read or write it raises, and then the call must not be made.
"""
import json
import math
import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

SCHEMA_VERSION = 2
LOCK_TIMEOUT = 30  # seconds to wait for other workers' transactions

_MICROS = 10**6
_MOST_USD = 10**9  # keeps sums far inside SQLite's 64-bit integers
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_SCHEMA = ("""
CREATE TABLE reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo TEXT NOT NULL,
    task TEXT NOT NULL,
    attempt TEXT NOT NULL,
    base TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    reserved_at TEXT NOT NULL,
    bound_micros INTEGER NOT NULL,
    settled_at TEXT,
    cost_micros INTEGER,
    usage TEXT
)
""", """
CREATE TABLE ended_attempts (
    repo TEXT NOT NULL,
    task TEXT NOT NULL,
    attempt TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (repo, task, attempt)
)
""")


class LedgerError(Exception):
    """The ledger could not be read or changed. Do not spend."""


class OverCap(LedgerError):
    """The reservation would pass a cap. `cap` is "task" or "daily"."""

    def __init__(self, cap, message):
        super().__init__(message)
        self.cap = cap


@dataclass(frozen=True)
class Reservation:
    """Money set aside for one call. `bound` is in USD, `base` the commit being worked from."""

    id: int
    repo: str
    task: str
    attempt: str
    base: str
    provider: str
    model: str
    reserved_at: datetime
    bound: Decimal


def default_path():
    """Where the ledger lives unless the owner says otherwise: outside any repo."""
    state = os.environ.get("XDG_STATE_HOME", "")
    # The XDG specification says to ignore a relative path, which here could land inside a repo.
    root = Path(state) if os.path.isabs(state) else Path.home() / ".local" / "state"
    return root / "workq" / "ledger.sqlite3"


class Ledger:
    """The ledger at `path`, created when first used. One object may be shared between threads."""

    def __init__(self, path=None):
        self.path = default_path() if path is None else Path(path)
        if not self.path.is_absolute():
            # Workers started in different directories would each get a budget of their own.
            raise ValueError(f"the ledger needs an absolute path, not {str(self.path)!r}")

    def reserve(self, repo, task, attempt, usd, *, base, provider, model, daily_cap, task_cap,
                now=None):
        """Set aside `usd`, an upper bound on one call's cost, or raise OverCap.

        Amounts are Decimal, int or str. Reaching a cap exactly is allowed. Make the call only
        after this returns.
        """
        _require_text(repo=repo, task=task, attempt=attempt, base=base, provider=provider,
                      model=model)
        repo = repo.casefold()  # GitHub ignores case, so another spelling is not another budget
        bound = _micros(usd, math.ceil)
        daily_cap, task_cap = _micros(daily_cap, math.floor), _micros(task_cap, math.floor)
        now = _utc(now)
        # An open reservation counts at its bound and a settled one at its cost.
        total = "SELECT COALESCE(SUM(COALESCE(cost_micros, bound_micros)), 0) FROM reservations "
        with self._transaction() as db:
            on_task = db.execute(total + "WHERE repo = ? AND task = ?", (repo, task)).fetchone()[0]
            # Later days are included in case the clock has been set back.
            today = db.execute(total + "WHERE settled_at IS NULL OR settled_at >= ?",
                               (now.strftime("%Y-%m-%dT00:00:00Z"),)).fetchone()[0]
            for cap, limit, used in (("task", task_cap, on_task), ("daily", daily_cap, today)):
                if used + bound > limit:
                    raise OverCap(cap, f"reserving ${_usd(bound)} would pass the {cap} cap of "
                                       f"${_usd(limit)}: ${_usd(used)} is spent or reserved")
            cursor = db.execute(
                "INSERT INTO reservations (repo, task, attempt, base, provider, model, "
                "reserved_at, bound_micros) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (repo, task, attempt, base, provider, model, now.strftime(_TIME_FORMAT), bound))
            reservation = Reservation(cursor.lastrowid, repo, task, attempt, base, provider, model,
                                      now, _usd(bound))
        return reservation

    def settle(self, reservation_id, usd, *, usage=None, now=None):
        """Replace a reservation with what the call cost, 0 if it was never sent.

        `usage` is whatever the provider reported, as a JSON-serializable value. A cost above the
        bound is recorded as it is, and counts. Settling again with the same cost changes nothing,
        so it is safe to repeat after a failure. Settling again with another cost is refused.
        """
        cost = _micros(usd, math.ceil)
        usage = None if usage is None else json.dumps(usage)
        now = _utc(now)
        with self._transaction() as db:
            row = db.execute("SELECT settled_at, cost_micros FROM reservations WHERE id = ?",
                             (reservation_id,)).fetchone()
            if row is None:
                raise LedgerError(f"there is no reservation {reservation_id}")
            settled_at, recorded = row
            if settled_at is None:
                db.execute("UPDATE reservations SET settled_at = ?, cost_micros = ?, usage = ? "
                           "WHERE id = ?",
                           (now.strftime(_TIME_FORMAT), cost, usage, reservation_id))
            elif recorded != cost:
                raise LedgerError(f"reservation {reservation_id} was already settled at "
                                  f"${_usd(recorded)}, not ${_usd(cost)}")

    def end_attempt(self, repo, task, attempt, reason, *, now=None):
        """Record why an attempt ended, whether or not it made any calls.

        Its open reservations stay open. Repeating the same reason changes nothing. Another reason
        is refused.
        """
        _require_text(repo=repo, task=task, attempt=attempt, reason=reason)
        key = (repo.casefold(), task, attempt)
        now = _utc(now)
        with self._transaction() as db:
            row = db.execute("SELECT reason FROM ended_attempts "
                             "WHERE repo = ? AND task = ? AND attempt = ?", key).fetchone()
            if row is None:
                db.execute("INSERT INTO ended_attempts (repo, task, attempt, ended_at, reason) "
                           "VALUES (?, ?, ?, ?, ?)", (*key, now.strftime(_TIME_FORMAT), reason))
            elif row[0] != reason:
                raise LedgerError(f"attempt {attempt} already ended: {row[0]}")

    def unsettled(self):
        """Return the open reservations, oldest first, for reconciling after a crash."""
        with self._transaction() as db:
            rows = db.execute("SELECT id, repo, task, attempt, base, provider, model, "
                              "reserved_at, bound_micros FROM reservations "
                              "WHERE settled_at IS NULL ORDER BY id").fetchall()
        return [Reservation(*row[:7], _parse_time(row[7]), _usd(row[8])) for row in rows]

    @contextmanager
    def _transaction(self):
        """One transaction that holds the write lock from its first read to its commit."""
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=LOCK_TIMEOUT,
                                         isolation_level=None)) as db:
                # Survive losing power too. macOS needs fullfsync for that.
                db.execute("PRAGMA synchronous = EXTRA")
                db.execute("PRAGMA fullfsync = ON")
                db.execute("BEGIN IMMEDIATE")
                try:
                    self._prepare(db)
                    yield db
                    db.execute("COMMIT")
                except BaseException:
                    if db.in_transaction:
                        db.execute("ROLLBACK")
                    raise
        except (sqlite3.Error, OSError) as error:
            raise LedgerError(f"cannot use the ledger {self.path}: {error}") from error

    def _prepare(self, db):
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            for statement in _SCHEMA:
                db.execute(statement)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            raise LedgerError(f"the ledger {self.path} has format {version}, "
                              f"but this workq reads format {SCHEMA_VERSION}")


def _require_text(**values):
    for name, value in values.items():
        if not isinstance(value, str) or not value:
            raise ValueError(f"{name} must be a non-empty string")


def _micros(usd, rounding):
    """USD as whole millionths, rounded by `rounding`, which should err towards spending less."""
    if not isinstance(usd, (Decimal, int, str)):
        raise TypeError(f"an amount must be a Decimal, int or str, not {type(usd).__name__}")
    try:
        amount = Decimal(usd)
    except InvalidOperation:
        raise ValueError(f"not an amount in USD: {usd!r}") from None
    if not amount.is_finite() or not 0 <= amount <= _MOST_USD:
        raise ValueError(f"an amount must be from 0 to {_MOST_USD} USD, not {usd}")
    return rounding(Fraction(amount) * _MICROS)  # Fraction, because Decimal products can round


def _usd(micros):
    return Decimal(micros).scaleb(-6)


def _parse_time(text):
    return datetime.strptime(text, _TIME_FORMAT).replace(tzinfo=timezone.utc)


def _utc(now):
    now = datetime.now(timezone.utc) if now is None else now
    if now.tzinfo is None:
        raise ValueError("a time needs a timezone")
    return now.astimezone(timezone.utc).replace(microsecond=0)
