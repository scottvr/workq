"""Keep `workq worker` within `tasks_per_day` and `hours` of its operator's [worker] table.

Runs are counted in one file for this user, whatever the worker and the repo. A day and the hours
are those of the local clock. `zone` is for tests; without it, the system's time zone applies.
"""
import contextlib
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from datetime import time as clock
from pathlib import Path

from workq.claims import ClaimsError
from workq.settings import parse_hours, within_hours

_KEPT = timedelta(days=3)  # older entries say nothing about any local day that is still to come


class CannotCount(ClaimsError):
    """The count of runs cannot be read or written, so no run is started."""


class LimitReached(ClaimsError):
    """No run may start now. `when` is the local time from which one may, or None if that is
    further off than is looked for."""

    def __init__(self, reason, when, note=""):
        starts = f"; the next run may start at {when:%Y-%m-%d %H:%M}" if when else ""
        super().__init__(f"{reason}{starts}{note}")
        self.reason, self.when = reason, when


def state_dir(env=os.environ):
    """Return workq's folder in the operator's own part of the machine. It may not be there."""
    name, fallback = (("LOCALAPPDATA", Path("AppData", "Local")) if os.name == "nt"
                      else ("XDG_STATE_HOME", Path(".local", "state")))
    base = env.get(name, "")
    return (Path(base) if os.path.isabs(base) else Path.home() / fallback) / "workq"


@contextlib.contextmanager
def locked(path, *, wait=False):
    """Yield whether this process holds the lock on `path`. The system frees it at the end."""
    handle = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        while not (held := _try_lock(handle)) and wait:
            time.sleep(0.05)
        yield held
    finally:
        os.close(handle)


def _try_lock(handle):
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _local(moment, zone):
    return moment.astimezone(zone)


def _aware(day, minutes, zone):
    """Return the moment at which the local clock shows `minutes` after midnight on `day`. A time
    that the clock skips gives the one as long after the skip."""
    naive = datetime.combine(day, clock(minutes // 60, minutes % 60))
    if zone is None:
        return naive.astimezone().astimezone(timezone.utc).astimezone()
    return naive.replace(tzinfo=zone).astimezone(timezone.utc).astimezone(zone)


def _today(entries, day, zone):
    # Later days are included in case the clock has been set back.
    return [entry for entry in entries if _local(entry["started"], zone).date() >= day]


def blocked(entries, limits, now, zone=None, folder=None):
    """Return None if a run may start now, or else the LimitReached that says why not."""
    here = _local(now, zone)
    most, hours = limits["tasks_per_day"], limits["hours"]
    count = len(_today(entries, here.date(), zone))
    if count >= most:
        reason = f"tasks_per_day: {count} runs were started today, and the limit is {most}"
    elif not within_hours(hours, here.time()):
        reason = f"hours: it is outside {hours}"
    else:
        return None
    note = ""
    if any(_local(entry["started"], zone).date() > here.date() for entry in entries):
        path = (folder or state_dir()) / "runs.json"
        note = ("; a run is dated after today, as after a clock that was set ahead: correct or "
                f"move {path}")
    return LimitReached(reason, _next_start(entries, limits, now, zone), note)


def _next_start(entries, limits, now, zone):
    start, _ = parse_hours(limits["hours"])
    day = _local(now, zone).date()
    for _ in range(9):
        for moment in sorted(_aware(day, minutes, zone) for minutes in {0, start}):
            here = _local(moment, zone)
            if (moment > now and within_hours(limits["hours"], here.time())
                    and len(_today(entries, here.date(), zone)) < limits["tasks_per_day"]):
                return here
        day += timedelta(days=1)
    return None  # only with runs dated far ahead


def read(folder):
    """Return the counted runs. Nothing is written."""
    path = folder / "runs.json"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as error:
        raise CannotCount(f"cannot read {path}: {error}") from None
    try:
        entries = json.loads(text)
        for entry in entries:
            entry["started"] = datetime.fromisoformat(entry["started"])
            if entry["started"].tzinfo is None or not isinstance(entry["id"], str):
                raise ValueError
    except (ValueError, TypeError, KeyError):
        raise CannotCount(f"{path} is not what workq wrote, so runs cannot be counted: move it "
                          "away to start the count again") from None
    return entries


def _write(folder, entries):
    new = folder / f"runs.{secrets.token_hex(4)}.tmp"
    new.write_text(json.dumps([{**entry, "started": entry["started"].isoformat()}
                               for entry in entries], indent=2) + "\n", encoding="utf-8")
    for attempt in range(100):
        try:
            os.replace(new, folder / "runs.json")
            return
        except PermissionError:  # on Windows, while somebody reads the file
            if attempt == 99:
                raise
            time.sleep(0.05)


def _change(folder, change):
    with locked(folder / "runs.lock", wait=True):
        entries = read(folder)
        result = change(entries)
        _write(folder, entries)
    return result


class Run:
    """A counted run. Unless `keep` is called, it is taken off the count at the end."""

    def __init__(self, folder, ident):
        self.folder, self.ident, self.kept = folder, ident, False

    def keep(self, **said):
        """Count this run, and say what it does, such as its task."""
        self.kept = True

        def change(entries):
            for entry in entries:
                if entry["id"] == self.ident:
                    entry.update(said)

        _change(self.folder, change)


@contextlib.contextmanager
def reserve(limits, *, folder=None, now=None, zone=None):
    """Yield a Run that is counted before anyone else can count, or raise LimitReached."""
    folder = folder or state_dir()
    now = now or datetime.now(timezone.utc)
    ident = secrets.token_hex(8)
    (folder / "running").mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = folder / "running" / ident

    def add(entries):
        if reached := blocked(entries, limits, now, zone, folder):
            raise reached
        entries[:] = [entry for entry in entries if now - entry["started"] < _KEPT
                      or _held(folder / "running" / entry["id"])]
        entries.append({"id": ident, "started": now})

    try:
        with locked(marker):
            _change(folder, add)
            run = Run(folder, ident)
            try:
                yield run
            finally:
                if not run.kept:
                    _change(folder, lambda entries: entries.__setitem__(
                        slice(None), [entry for entry in entries if entry["id"] != ident]))
    finally:
        marker.unlink(missing_ok=True)  # closed by now, which Windows needs


def running(folder, entries):
    """Return the entries whose run goes on now. Nothing is written."""
    return [entry for entry in entries if _held(folder / "running" / entry["id"])]


def _held(path):
    try:
        handle = os.open(path, os.O_RDWR)
    except OSError:
        return False
    try:
        return not _try_lock(handle)
    finally:
        os.close(handle)


def status(limits, *, folder=None, now=None, zone=None):
    """Return the lines of `workq worker --status`."""
    folder = folder or state_dir()
    now = now or datetime.now(timezone.utc)
    entries = read(folder)
    today = _today(entries, _local(now, zone).date(), zone)
    going = running(folder, entries)
    reached = blocked(entries, limits, now, zone, folder)

    def line(entry):
        words = [f"{_local(entry['started'], zone):%Y-%m-%d %H:%M}"]
        words += [f"{entry[key]}" for key in ("task", "worker", "repo") if entry.get(key)]
        return "  " + "  ".join(words)

    return [
        f"runs today: {len(today)} of {limits['tasks_per_day']}", *map(line, today),
        f"hours: {limits['hours']}",
        f"minutes per task: {limits['minutes_per_task']}",
        "running now:" if going else "running now: nothing", *map(line, going),
        f"next run: {reached}" if reached else "next run: may start now",
    ]
