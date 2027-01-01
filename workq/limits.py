"""Keep `workq worker` within `tasks_per_day` and `hours` of its operator's [worker] table.

Runs are counted in one file for this user, whatever the worker and the repo. A day and the hours
are those of the local clock. `zone` is for tests; without it, the system's time zone applies.

Each worker that is up also says what it does, in a file of its own that `--status` reads. It holds
a lock beside that file, which the system frees however the worker ends, so that one which is gone
is not listed and nothing has to be cleaned up by hand.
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
_RECHECK = 0.005  # seconds, which is longer than a look holds a lock that it checks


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
    """Return workq's folder in the operator's own part of the machine. It might not be there."""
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
    _replace(folder / "runs.json", [{**entry, "started": entry["started"].isoformat()}
                                    for entry in entries])


def _replace(path, data):
    """Write `data` to `path` as JSON, so that a reader sees the old file or the new one."""
    new = path.with_name(f"{path.stem}.{secrets.token_hex(4)}.tmp")
    new.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    for attempt in range(100):
        try:
            os.replace(new, path)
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
    """Return whether somebody keeps the lock on `path`. Another look takes a free lock for a moment
    to check it, so one that is found held is checked again."""
    try:
        handle = os.open(path, os.O_RDWR)
    except OSError:
        return False
    try:
        if _try_lock(handle):
            return False
        time.sleep(_RECHECK)
        return not _try_lock(handle)
    finally:
        os.close(handle)


class Up:
    """What one worker that is up says it does. It is only for `--status`, so that a file which
    cannot be written does not stop the worker."""

    def __init__(self, path, worker, repo):
        self.path, self.who = path, {"worker": worker, "repo": repo}

    def waits_for_task(self):
        self._say(state="waits-for-task")

    def waits_for_limit(self, when):
        """`when` is the time from which a run may start, or None if that is not known."""
        self._say(state="waits-for-limit", until=when and when.isoformat())

    def runs(self, task):
        self._say(state="runs-agent", task=task)

    def _say(self, **facts):
        if self.path:
            with contextlib.suppress(OSError):
                _replace(self.path, {**self.who, **facts})


@contextlib.contextmanager
def up(worker, repo, *, folder=None):
    """Yield the Up of a worker, which `--status` lists until this ends."""
    workers = (folder or state_dir()) / "workers"
    ident = secrets.token_hex(8)
    lock, path = workers / f"{ident}.lock", workers / f"{ident}.json"
    try:
        workers.mkdir(mode=0o700, parents=True, exist_ok=True)
        _sweep(workers)
        held = locked(lock)
        held.__enter__()
    except OSError:
        yield Up(None, worker, repo)  # it works, and is not listed
        return
    try:
        said = Up(path, worker, repo)
        said.waits_for_task()
        yield said
    finally:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
        held.__exit__(None, None, None)  # closed before it is removed, which Windows needs
        with contextlib.suppress(OSError):
            lock.unlink(missing_ok=True)


def _sweep(workers):
    """Remove what workers left that ended without doing so themselves."""
    for path in workers.glob("*.json"):
        lock = path.with_suffix(".lock")
        if not _held(lock):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
                lock.unlink(missing_ok=True)


def workers_up(folder):
    """Return what each worker that is up says it does. Nothing is written."""
    found = []
    for path in (folder / "workers").glob("*.json"):
        if not _held(path.with_suffix(".lock")):
            continue
        try:
            said = json.loads(path.read_text(encoding="utf-8"))
            said["worker"], said["repo"], said["state"]
        except (OSError, ValueError, TypeError, KeyError):
            continue  # it ended just now, or the file is not what workq wrote
        found.append(said)
    return sorted(found, key=lambda said: (said["repo"], said["worker"]))


def facts(limits, *, folder=None, now=None, zone=None):
    """Return what `workq worker --status` shows, as data for `--json`."""
    folder = folder or state_dir()
    now = now or datetime.now(timezone.utc)
    entries = read(folder)
    today = _today(entries, _local(now, zone).date(), zone)
    reached = blocked(entries, limits, now, zone, folder)

    def run(entry):
        return {"started": _local(entry["started"], zone).isoformat(timespec="seconds"),
                **{key: entry.get(key) for key in ("task", "worker", "repo")}}

    return {
        "tasks_per_day": limits["tasks_per_day"], "hours": limits["hours"],
        "minutes_per_task": limits["minutes_per_task"],
        "runs_today": [run(entry) for entry in today],
        "running": [run(entry) for entry in running(folder, entries)],
        "workers": [{**said, "until": _shown(said.get("until"), zone)}
                    for said in workers_up(folder)],
        "next_run": {"may_start_now": not reached, "reason": str(reached) if reached else None,
                     "when": reached.when.isoformat() if reached and reached.when else None},
    }


def _shown(moment, zone):
    """Return the stored time `moment` on the local clock, or None."""
    try:
        return _local(datetime.fromisoformat(moment), zone).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def status(limits, *, folder=None, now=None, zone=None):
    """Return the lines of `workq worker --status`."""
    found = facts(limits, folder=folder, now=now, zone=zone)

    def clock_of(moment):
        return f"{datetime.fromisoformat(moment):%Y-%m-%d %H:%M}"

    def line(run):
        words = [clock_of(run["started"])]
        words += [f"{run[key]}" for key in ("task", "worker", "repo") if run[key]]
        return "  " + "  ".join(words)

    def doing(said):
        if said["state"] == "runs-agent":
            what = f"runs an agent on {said.get('task')}"
        elif said["state"] == "waits-for-limit":
            what = "waits for a limit" + (f" until {clock_of(said['until'])}" if said["until"]
                                          else "")
        else:
            what = "waits for a task"
        return f"  {said['worker']}  {said['repo']}  {what}"

    going, workers = found["running"], found["workers"]
    return [
        f"runs today: {len(found['runs_today'])} of {found['tasks_per_day']}",
        *map(line, found["runs_today"]),
        f"hours: {found['hours']}",
        f"minutes per task: {found['minutes_per_task']}",
        "running now:" if going else "running now: nothing", *map(line, going),
        "workers up:" if workers else "workers up: none", *map(doing, workers),
        f"next run: {found['next_run']['reason'] or 'may start now'}",
    ]
