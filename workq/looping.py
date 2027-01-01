"""Keep `workq worker` going: one agent run after another until something stops it."""
import contextlib
import signal
import threading
import time

from workq.claims import GitError, PushRefused
from workq.github import GitHubError
from workq.limits import LimitReached

LOOK_EVERY = 5 * 60.0  # seconds from one look for work to the next
FAILURES = 3  # runs in a row without a submission that stop the worker

sleep = time.sleep  # tests replace it, so that they do not wait


class Stop:
    """What Ctrl-C asks for. Once: finish the run at hand. Twice, or while idle: stop now."""

    def __init__(self, note):
        self.note = note
        self.asked = False
        self.busy = False  # whether an agent runs

    def handle(self, *_):
        if self.busy and not self.asked:
            self.asked = True
            self.note("stopping after this task; press Ctrl-C again to stop the agent now")
            return
        self.asked = True
        raise KeyboardInterrupt

    @contextlib.contextmanager
    def listening(self):
        """Take Ctrl-C for a while. Only the main thread can, and gets it."""
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        before = signal.signal(signal.SIGINT, self.handle)
        try:
            yield
        finally:
            signal.signal(signal.SIGINT, before if before is not None else signal.SIG_DFL)


def keep_going(step, stop, note):
    """Call `step` until it is time to stop, and return whether the runs stopped it.

    `step` looks for work and does it. It returns None if there was none, or else a pair: whether
    the run delivered, and the line about it. It raises GitError or GitHubError if it could not
    look, as when the network is down, which does not count as a run, or LimitReached, and then it
    is waited for.
    """
    failed, said = [], None
    while not stop.asked:
        try:
            done = step()
            said = None
        except LimitReached as reached:
            if str(reached) != said:
                said = str(reached)
                note(f"{said}; waiting")
            done = None
        except PushRefused:
            raise
        except (GitError, GitHubError) as error:
            note(f"cannot look for work, and will try again: {error}")
            done = None
        if done is None:
            if not stop.asked:
                sleep(LOOK_EVERY)
            continue
        delivered, line = done
        if delivered:
            failed.clear()
            continue
        failed.append(line)
        if len(failed) == FAILURES:
            note(f"stopping, because {FAILURES} runs in a row ended without a submission:")
            for reason in failed:
                note(f"  {reason}")
            return True
    return False
