"""`workq worker` in the IRC channel, against a stand-in server."""
import threading
import time
import unittest
from unittest import mock

from tests import test_announcing, test_working
from workq import announcing, looping, presence, working

REPO_CHAT = '''[chat.main]
enabled = true
server = "127.0.0.1"
port = {port}
tls = false
channel = "#q"
'''


def wait_for(condition, what):
    end = time.monotonic() + 10
    while not condition():
        if time.monotonic() > end:
            raise AssertionError(f"never {what}")
        time.sleep(0.01)


def quick(test):
    for name, value in (("BACKOFF", (0.05, 0.2)), ("TIMEOUT", 5.0)):
        patch = mock.patch.object(announcing, name, value)
        patch.start()
        test.addCleanup(patch.stop)
    patch = mock.patch.object(presence, "_LOOK", 0.01)
    patch.start()
    test.addCleanup(patch.stop)


class NickTest(unittest.TestCase):
    def test_a_worker_id_becomes_a_nick(self):
        for worker, nick in (("alice-1", "alice-1"), ("1st", "w1st"), ("a.b c", "a-b-c"),
                             ("-x", "w-x"), ("a" * 40, "a" * 28)):
            with self.subTest(worker):
                self.assertEqual(presence.nick_for(worker), nick)
                announcing.check_nick(presence.nick_for(worker))


class PresenceTest(unittest.TestCase):
    def setUp(self):
        quick(self)
        self.notes = []

    def there(self, port):
        target = announcing.Target("127.0.0.1", port, False, "#q")
        return presence.Presence(target, "alice-1", self.notes.append)

    def serve(self, **options):
        server = test_announcing.Server(**options)
        self.addCleanup(server.close)
        return server

    def test_it_is_away_while_it_waits_and_says_which_task_it_takes(self):
        server = self.serve()
        with self.there(server.port) as there:
            server.hears("AWAY :waiting for a task")
            there.works("wq-1", "Do \\x it.\r\nQUIT")
            server.hears("NOTICE #q :working on wq-1: Do")
            server.hears("AWAY")
            self.assertIn("AWAY", server.heard)  # back again
            there.limited("hours: it is outside 22:00-07:00", "22:00-07:00")
            server.hears("AWAY :outside its hours (22:00-07:00)")
            there.limited("tasks_per_day: 3 runs", "00:00-24:00")
            server.hears("AWAY :no more tasks today")
        server.hears("QUIT :workq worker ended")
        self.assertIn("NICK alice-1", server.heard)
        self.assertIn("USER workq 0 * :workq worker", server.heard)
        self.assertIn("JOIN #q", server.heard)
        self.assertFalse([line for line in server.heard if line.startswith("QUIT ")][1:])
        # The server said things to it, and it answers only the pings.
        self.assertFalse([line for line in server.heard if line.startswith("PRIVMSG")])

    def test_it_connects_again_and_shows_the_same_as_before(self):
        class Dropping(test_announcing.Server):
            def _talk(self, sock, lines):
                def upto_the_first_away():
                    for raw in lines:
                        yield raw
                        if raw.startswith(b"AWAY") and self.connections == 1:
                            return

                super()._talk(sock, upto_the_first_away())

        server = Dropping()
        self.addCleanup(server.close)
        with self.there(server.port):
            wait_for(lambda: server.heard.count("AWAY :waiting for a task") == 2, "came back")
        self.assertEqual(server.connections, 2)
        self.assertEqual(sum("tries again later" in note for note in self.notes), 1)

    def test_a_server_that_cannot_be_reached_is_said_once_and_tried_again(self):
        tries = threading.Semaphore(0)

        def refuse(*args, **kwargs):
            tries.release()
            raise OSError("refused")

        with mock.patch.object(announcing.socket, "create_connection", refuse):
            with self.there(1):
                for _ in range(3):
                    self.assertTrue(tries.acquire(timeout=10))
        [note] = self.notes
        self.assertIn("cannot connect", note)

    def test_a_refusal_ends_the_chat_and_is_not_tried_again(self):
        server = self.serve(refuse="474 x #q :banned")
        with self.there(server.port) as there:
            there.thread.join(10)
            self.assertFalse(there.thread.is_alive())
            there.works("wq-1", "Still works.")
        self.assertEqual(server.connections, 1)
        self.assertIn("the work goes on without it", self.notes[-1])


class WorkerPresenceTest(test_working.AgentRepo):
    """`workq worker` with `presence` in `[worker]`."""

    def setUp(self):
        super().setUp()
        quick(self)
        self.server = test_announcing.Server()
        self.addCleanup(self.server.close)
        self.push("trunk", ".workq/settings.toml", REPO_CHAT.format(port=self.server.port))

    def once(self, *, presence_on=True, own_yes=True):
        """Run one task, with the operator's yes to the chat and perhaps the switch."""
        switch = {"presence": "true"} if presence_on else {}
        self.agent("finish", **switch)
        if own_yes:
            path = self.root / "config" / "workq" / "settings.toml"
            with path.open("a", encoding="utf-8") as file:
                file.write("[chat.main]\nenabled = true\n")
        return self.workq("worker", "--once", "--worker", "w1")

    def test_it_is_in_the_channel_while_it_works_and_the_agent_hears_nothing_of_it(self):
        run_agent = working.run_agent

        def agent(*args, **options):
            self.server.hears("NOTICE #q :working on wq-")
            return run_agent(*args, **options)

        with mock.patch.object(working, "run_agent", agent):
            code, _, err = self.once()
        self.assertEqual(code, 0, err)
        self.server.hears("QUIT")
        self.assertIn("NICK w1", self.server.heard)
        self.assertNotIn("HACKED", self.prompt_file.read_text(encoding="utf-8"))

    def test_without_the_switch_or_the_operators_yes_it_stays_out(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        for switch, yes in ((False, True), (True, False)):
            with self.subTest(switch=switch, yes=yes):
                code, _, err = self.once(presence_on=switch, own_yes=yes)
                self.assertEqual(code, 0, err)
                self.assertEqual(self.server.connections, 0)
                self.assertEqual("no IRC chat can be used" in err, switch)

    def test_a_worker_that_keeps_going_says_why_it_waits(self):
        def wait(seconds):
            self.server.hears("AWAY :no more tasks today, because tasks_per_day is reached")
            raise KeyboardInterrupt

        self.agent("finish", presence="true", tasks_per_day=1)
        path = self.root / "config" / "workq" / "settings.toml"
        with path.open("a", encoding="utf-8") as file:
            file.write("[chat.main]\nenabled = true\n")
        with mock.patch.object(looping, "sleep", wait):
            code, _, err = self.workq("worker", "--worker", "w1")
        self.assertEqual(code, 130, err)

    def test_work_goes_on_without_a_server(self):
        self.server.close()
        code, _, err = self.once()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.claim().state, "submitted")


if __name__ == "__main__":
    unittest.main()
