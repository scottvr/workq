"""Run an agent's command for one attempt, with a time limit, and leave nothing of it running.

On Linux and macOS the command gets a session of its own. Ending it covers its process group and
whatever descends from that, and on Linux also every process that has its WORKQ_ATTEMPT. On Windows
it runs in a job, which holds everything it starts.
"""
import contextlib
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass

from workq.claims import ClaimsError

ATTEMPT = "WORKQ_ATTEMPT"
GRACE = 10.0  # seconds between asking the command to end and ending it
_POLL = 0.05


class AgentError(ClaimsError):
    """The command cannot be run."""


@dataclass
class Outcome:
    ended: str  # "exited", "timed-out" or "interrupted"
    status: int  # the exit status; on Linux and macOS, minus the signal that ended it
    seconds: float


def run(command, folder, prompt, log, attempt, *, timeout, tick=None, interval=60.0,
        report=None, grace=GRACE, hide=()):
    """Run `command`, a list, in `folder` and return its Outcome.

    It reads `prompt` from standard input, and what it prints goes to the new file `log`, which
    only the operator can read. While it runs, `tick` is called every `interval` seconds, on a
    thread of its own; if it fails, `report` is told and the run goes on. After `timeout` seconds,
    or on Ctrl-C, the command is asked to end, and after `grace` seconds it is ended. Whatever it
    started is ended with it, also when it ends by itself. The environment variables that `hide`
    names are left out of the command's environment.
    """
    if ATTEMPT in os.environ:
        raise AgentError(f"{ATTEMPT} is set, so this already runs for an agent, and an agent does "
                         "not start a worker")
    if isinstance(command, (str, bytes)) or not command:
        raise AgentError("the command has to be a list of a program and its arguments")
    report = report or (lambda message: print(f"workq: {message}", file=sys.stderr, flush=True))
    family = (_Job if os.name == "nt" else _Session)(attempt)
    with tempfile.TemporaryFile() as stdin:
        stdin.write(prompt.encode("utf-8"))
        stdin.seek(0)
        try:
            output = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError as error:
            raise AgentError(f"cannot write {log}: {error}") from None
        with _signals(), contextlib.closing(family):
            started = time.monotonic()
            try:
                process = family.start(command, cwd=folder, stdin=stdin, stdout=output,
                                       stderr=subprocess.STDOUT,
                                       env={**_environment(hide), ATTEMPT: attempt})
            except (OSError, ValueError) as error:
                os.close(output)
                os.unlink(log)
                raise AgentError(f"cannot start {command[0]}: {error}") from None
            os.close(output)
            ticks = _Ticks(tick, interval, report)
            ended = "exited"
            try:
                while process.poll() is None:
                    if time.monotonic() - started >= timeout:
                        ended = "timed-out"
                        break
                    ticks.run_if_due()
                    time.sleep(_POLL)
            except KeyboardInterrupt:
                ended = "interrupted"
            finally:
                _end(family, process, grace, report)
                seconds = time.monotonic() - started
                ticks.wait(report)
    return Outcome(ended, process.returncode, seconds)


def _environment(hide):
    """Return this process's environment without the variables that `hide` names."""
    # Windows does not tell capital and small letters apart in these names.
    same = str.upper if os.name == "nt" else str
    hidden = {same(name) for name in hide}
    return {name: value for name, value in os.environ.items() if same(name) not in hidden}


def _end(family, process, grace, report):
    """Ask everything that is still running to end, and after `grace` seconds, end it."""
    try:
        if process.poll() is None or family.alive():
            family.ask()
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline and (process.poll() is None or family.alive()):
                time.sleep(_POLL)
    except KeyboardInterrupt:
        pass  # a second Ctrl-C: do not wait any longer
    with _deaf():
        if process.poll() is None or family.alive():
            family.kill()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            report(f"process {process.pid} did not end")
        deadline = time.monotonic() + 5
        while family.alive():
            if time.monotonic() > deadline:
                report("some of what the command started is still running")
                break
            family.kill()
            time.sleep(_POLL)


class _Ticks:
    """Call a function at an interval, never twice at once, and without holding up the run."""

    def __init__(self, function, interval, report):
        self.function, self.interval, self.report = function, interval, report
        self.due = time.monotonic() + interval
        self.thread = None

    def run_if_due(self):
        if self.function is None or time.monotonic() < self.due:
            return
        if self.thread is None or not self.thread.is_alive():
            self.due = time.monotonic() + self.interval
            self.thread = threading.Thread(target=self._call, daemon=True)
            self.thread.start()

    def _call(self):
        try:
            self.function()
        except Exception as error:
            self.report(f"while the agent ran: {error}")

    def wait(self, report):
        """Wait for a call that is under way, so that it does not overlap what comes next."""
        if self.thread is not None:
            self.thread.join(30)
            if self.thread.is_alive():
                report("a call made while the agent ran has not returned")


@contextlib.contextmanager
def _handlers(wanted):
    """Set signal handlers for a while. Only the main thread can, and gets signals."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = {number: signal.signal(number, handler) for number, handler in wanted.items()}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler if handler is not None else signal.SIG_DFL)


def _signals():
    """Take being told to stop, or losing the terminal, like Ctrl-C: the command has a session
    or group of its own, so it would go on running."""
    names = ("SIGTERM", "SIGHUP", "SIGBREAK")
    return _handlers({getattr(signal, name): signal.default_int_handler
                      for name in names if hasattr(signal, name)})


def _deaf():
    """Ignore further requests to stop, while what is running is being ended."""
    names = ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK")
    return _handlers({getattr(signal, name): signal.SIG_IGN
                      for name in names if hasattr(signal, name)})


class _Session:
    """What a command starts on Linux and macOS."""

    def __init__(self, attempt):
        self.marker = f"{ATTEMPT}={attempt}".encode()
        self.group = None
        self.seen = set()

    def start(self, command, **options):
        process = subprocess.Popen(command, start_new_session=True, **options)
        self.group = process.pid
        return process

    def _find(self, table):
        """Return the processes in `table` that the command started."""
        if self.group is None:
            return set()
        found = {pid for pid, (parent, group) in table.items()
                 if group == self.group or pid in self.seen or self._marked(pid)}
        while True:
            children = {pid for pid, (parent, _) in table.items()
                        if parent in found and pid not in found}
            if not children:
                break
            found |= children
        found.discard(os.getpid())
        self.seen = found
        return found

    def _marked(self, pid):
        """Whether the process has the command's WORKQ_ATTEMPT. Only Linux says."""
        try:
            with open(f"/proc/{pid}/environ", "rb") as environ:
                return self.marker in environ.read().split(b"\0")
        except OSError:
            return False

    def alive(self):
        return bool(self._find(_processes()))

    def _signal(self, number):
        # Each process once: a second signal could come while an agent cleans up after the first.
        table = _processes()
        found = self._find(table)
        outside = [pid for pid in found if table[pid][1] != self.group]
        if len(outside) < len(found):
            with contextlib.suppress(OSError):
                os.killpg(self.group, number)
        for pid in outside:
            with contextlib.suppress(OSError):
                os.kill(pid, number)

    def ask(self):
        self._signal(signal.SIGTERM)

    def kill(self):
        self._signal(signal.SIGKILL)

    def close(self):
        pass


def _processes():
    """Return {pid: (parent, process group)} of the processes that run, without ended ones."""
    found = {}
    if os.path.exists("/proc/self/stat"):
        for name in os.listdir("/proc"):
            if name.isdigit():
                with contextlib.suppress(OSError, ValueError, IndexError):
                    with open(f"/proc/{name}/stat", "rb") as stat:
                        # After the name, which may hold spaces: state, parent, group.
                        state, parent, group = stat.read().rpartition(b")")[2].split()[:3]
                    if state not in (b"Z", b"X"):
                        found[int(name)] = int(parent), int(group)
        return found
    listing = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid=,stat="], capture_output=True,
                             encoding="utf-8", errors="replace").stdout
    for line in listing.splitlines():
        words = line.split()
        if len(words) >= 4 and not words[3].startswith("Z"):
            found[int(words[0])] = int(words[1]), int(words[2])
    return found


class _Job:
    """What a command starts on Windows: a job, which ends with everything in it."""

    def __init__(self, attempt):
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        class Accounting(ctypes.Structure):
            _fields_ = [("Times", ctypes.c_int64 * 4), ("TotalPageFaultCount", wintypes.DWORD),
                        ("TotalProcesses", wintypes.DWORD), ("ActiveProcesses", wintypes.DWORD),
                        ("TotalTerminatedProcesses", wintypes.DWORD)]

        self.ctypes, self.Accounting = ctypes, Accounting
        kernel = self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = wintypes.HANDLE
        kernel.CreateJobObjectW.restype = handle
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.SetInformationJobObject.argtypes = [handle, ctypes.c_int, ctypes.c_void_p,
                                                   wintypes.DWORD]
        kernel.QueryInformationJobObject.argtypes = [handle, ctypes.c_int, ctypes.c_void_p,
                                                     wintypes.DWORD, ctypes.c_void_p]
        kernel.AssignProcessToJobObject.argtypes = [handle, handle]
        kernel.TerminateJobObject.argtypes = [handle, wintypes.UINT]
        kernel.CloseHandle.argtypes = [handle]
        self.job = kernel.CreateJobObjectW(None, None)
        if not self.job:
            raise AgentError(f"cannot make a job: {ctypes.WinError(ctypes.get_last_error())}")
        limits = Extended()
        limits.Basic.LimitFlags = 0x2000  # end the job's processes when its last handle closes
        if not kernel.SetInformationJobObject(self.job, 9, ctypes.byref(limits),
                                              ctypes.sizeof(limits)):
            raise AgentError(f"cannot set up a job: {ctypes.WinError(ctypes.get_last_error())}")
        self.process = None

    def start(self, command, **options):
        # Suspended until it is in the job, so that nothing it starts can be outside.
        process = subprocess.Popen(
            command, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | 0x4, **options)
        ntdll = self.ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = [self.ctypes.c_void_p]
        handle = int(process._handle)
        if not self.kernel.AssignProcessToJobObject(self.job, handle):
            error = self.ctypes.WinError(self.ctypes.get_last_error())
            process.kill()
            process.wait()
            raise OSError(f"cannot put it in a job: {error}")
        ntdll.NtResumeProcess(handle)
        self.process = process
        return process

    def alive(self):
        counts = self.Accounting()
        if not self.kernel.QueryInformationJobObject(
                self.job, 1, self.ctypes.byref(counts), self.ctypes.sizeof(counts), None):
            return False
        return counts.ActiveProcesses > 0

    def ask(self):
        # Reaches the command's process group, if there is a console to carry it.
        with contextlib.suppress(OSError):
            os.kill(self.process.pid, signal.CTRL_BREAK_EVENT)

    def kill(self):
        self.kernel.TerminateJobObject(self.job, 1)

    def close(self):
        self.kernel.CloseHandle(self.job)
