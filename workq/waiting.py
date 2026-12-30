"""Look again and again until something turns up or the time is up."""
import time

_MINUTE = 60


def looks(wait, every):
    """Yield whenever it is time to look, for `wait` seconds, sleeping in between.

    The first look is now, the next ones are `every` seconds apart, and the last is when the time is
    up. That one is left out if it would come less than a minute after the one before. A look that
    takes longer than `every` is followed by the next one as soon as a minute has passed since it
    began.
    """
    began = time.monotonic()
    end = began + wait
    while True:
        yield
        due = min(began + every, end)
        if due - began < _MINUTE:
            return
        time.sleep(max(0, due - time.monotonic()))
        now = time.monotonic()
        # Go by the plan if this is on time, so that waking a little late never adds up.
        began = due if now - due < 1 else now
        if began > end:
            return
