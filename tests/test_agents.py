"""Running an agent's command, with small Python programs as the agents."""
import _thread
import os
import signal
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from workq import agents

# Writes to the file in its first argument for as long as it runs, and does not end when asked.
BEAT = """
import signal, sys, time
for name in ("SIGTERM", "SIGHUP", "SIGBREAK", "SIGINT"):
    if hasattr(signal, name):
        signal.signal(getattr(signal, name), signal.SIG_IGN)
while True:
    with open(sys.argv[1], "a") as beats:
        beats.write(".")
    time.sleep(0.02)
"""

# Starts a BEAT for each file in its arguments, the second in a session of its own where there are
# sessions, and waits until each has written.
START = """
import os, subprocess, sys, time
for number, beats in enumerate(sys.argv[2:]):
    subprocess.Popen([sys.executable, "-c", sys.argv[1], beats],
                     start_new_session=number == 1)
while not all(os.path.exists(beats) for beats in sys.argv[2:]):
    time.sleep(0.01)
"""

# Says when it is ready, and what it was asked, then ends.
POLITE = """
import signal, sys, time
def asked(number, frame):
    print("asked", flush=True)
    sys.exit(0)
signal.signal(getattr(signal, "SIGBREAK", signal.SIGTERM), asked)
print("ready", flush=True)
while True:
    time.sleep(0.02)
"""


class AgentTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.log = self.root / "agent.log"
        self.reports = []
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("WORKQ_ATTEMPT", None)  # the tests may run in an agent's session
        # One of its own: on Linux, ending a run ends every process that has its attempt.
        self.attempt = f"at-{os.urandom(4).hex()}"

    def run_agent(self, code, *args, prompt="", timeout=30, **options):
        return agents.run([sys.executable, "-c", code, *map(str, args)], self.root, prompt,
                          self.log, self.attempt, timeout=timeout, grace=0.5,
                          report=self.reports.append, **options)

    def assert_stopped(self, *files):
        before = [path.stat().st_size for path in files]
        time.sleep(0.3)
        self.assertEqual([path.stat().st_size for path in files], before, "still running")

    def test_it_gets_the_prompt_and_folder_and_its_output_is_the_operators_only(self):
        code = ("import os, sys; print(sys.stdin.buffer.read().decode()); "
                "print('folder: ' + os.getcwd()); "
                "print(os.environ['WORKQ_ATTEMPT']); print('oops', file=sys.stderr); sys.exit(3)")
        outcome = self.run_agent(code, prompt="Do it: ä €\n" * 20000)
        self.assertEqual((outcome.ended, outcome.status), ("exited", 3))
        self.assertGreater(outcome.seconds, 0)
        text = self.log.read_bytes().decode("utf-8", "replace")
        [folder] = [line[8:] for line in text.splitlines() if line.startswith("folder: ")]
        self.assertTrue(os.path.samefile(folder, self.root), folder)
        self.assertEqual(text.count("Do it: "), 20000)
        self.assertIn(self.attempt, text)
        self.assertIn("oops", text)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.log.stat().st_mode), 0o600)
        self.assertNotIn("WORKQ_ATTEMPT", os.environ)

    def test_an_agent_cannot_start_a_worker(self):
        os.environ["WORKQ_ATTEMPT"] = "at-00000000"
        with self.assertRaisesRegex(agents.AgentError, "does not start a worker"):
            self.run_agent("raise SystemExit")
        self.assertFalse(self.log.exists())

    def test_what_cannot_be_run_says_why_and_leaves_no_log(self):
        for command, message in (("python -c pass", "has to be a list"), ([], "has to be a list"),
                                 ([str(self.root / "missing")], "cannot start")):
            with self.subTest(command=command):
                with self.assertRaisesRegex(agents.AgentError, message):
                    agents.run(command, self.root, "", self.log, self.attempt, timeout=5)
                self.assertFalse(self.log.exists())
        self.log.write_text("earlier")
        with self.assertRaisesRegex(agents.AgentError, "cannot write"):
            self.run_agent("pass")
        self.assertEqual(self.log.read_text(), "earlier")

    def test_the_function_is_called_while_it_runs_and_its_errors_do_not_end_the_run(self):
        calls = self.root / "calls"

        def tick():
            with calls.open("a") as file:
                file.write(".")
            if calls.stat().st_size == 1:
                raise RuntimeError("the remote is away")

        # Ends by itself once the function has been called three times.
        code = ("import os, sys, time\n"
                "while not os.path.exists('calls') or os.path.getsize('calls') < 3:\n"
                "    time.sleep(0.01)")
        outcome = self.run_agent(code, tick=tick, interval=0.05)
        self.assertEqual((outcome.ended, outcome.status), ("exited", 0))
        self.assertEqual(self.reports, ["while the agent ran: the remote is away"])

    def test_when_the_time_is_up_it_is_asked_to_end(self):
        outcome = self.run_agent(POLITE, timeout=3)
        self.assertEqual((outcome.ended, outcome.status), ("timed-out", 0))
        self.assertIn("asked", self.log.read_text())
        self.assertLess(outcome.seconds, 10)

    def test_one_that_does_not_end_is_ended_with_everything_it_started(self):
        beats = [self.root / "one", self.root / "two"]
        # Detached ones with no parent left are found only on Linux and in a Windows job.
        code = START + "\nimport signal\n" + BEAT.replace("sys.argv[1]", "sys.argv[2] + '.own'")
        outcome = self.run_agent(code, BEAT, *beats, timeout=3)
        self.assertEqual(outcome.ended, "timed-out")
        self.assertNotEqual(outcome.status, 0)
        self.assert_stopped(*beats, self.root / "one.own")
        self.assertEqual(self.reports, [])

    def test_what_it_leaves_running_when_it_ends_is_ended_too(self):
        # A session of its own, whose parent has gone, cannot be found on macOS.
        beats = [self.root / "one"]
        if sys.platform != "darwin":
            beats.append(self.root / "two")
        outcome = self.run_agent(START, BEAT, *beats)
        self.assertEqual((outcome.ended, outcome.status), ("exited", 0))
        self.assert_stopped(*beats)

    def test_ctrl_c_ends_it(self):
        def interrupt_once_ready():
            if "ready" in self.log.read_text():
                _thread.interrupt_main()

        # A shell starts what ends in `&` with SIGINT ignored, and then nothing is interrupted.
        before = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGINT, before)
        outcome = self.run_agent(POLITE, tick=interrupt_once_ready, interval=0.1)
        self.assertEqual((outcome.ended, outcome.status), ("interrupted", 0))
        self.assertIn("asked", self.log.read_text())

    def test_each_process_is_asked_to_end_only_once(self):
        # 10 leads the group, 11 is in it, and 12 has left it. 13 is not the command's.
        table = {10: (1, 10), 11: (10, 10), 12: (11, 12), 13: (1, 13)}
        family, asked = agents._Session("at-1"), []
        family.group = 10
        with mock.patch.object(agents, "_processes", return_value=table), \
                mock.patch.object(family, "_marked", return_value=False), \
                mock.patch.object(agents.os, "killpg", create=True,
                                  side_effect=lambda group, _: asked.append(("group", group))), \
                mock.patch.object(agents.os, "kill",
                                  side_effect=lambda pid, _: asked.append(("process", pid))):
            family.ask()
        self.assertEqual(asked, [("group", 10), ("process", 12)])


if __name__ == "__main__":
    unittest.main()
