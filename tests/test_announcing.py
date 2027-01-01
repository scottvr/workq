"""`workq watch --chat`, against a stand-in IRC server on this machine."""
import contextlib
import io
import socket
import ssl
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

from tests import test_watching
from workq import announcing, watching
from workq.settings import Entry, Settings

NOW = datetime(2026, 1, 5, 12, 0, 0, tzinfo=timezone.utc)


class Server:
    """Speaks enough IRC for one client at a time, and records what it hears."""

    def __init__(self, taken=(), refuse=None, drop_after=None):
        self.taken, self.refuse, self.drop_after = set(taken), refuse, drop_after
        self.heard, self.said, self.connections = [], [], 0
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                sock, _ = self.listener.accept()
            except OSError:
                return
            self.connections += 1
            with sock, sock.makefile("rb") as lines, contextlib.suppress(OSError):
                self._talk(sock, lines)

    def _talk(self, sock, lines):
        def send(text):
            sock.sendall(text.encode() + b"\r\n")

        nick = ""
        for raw in lines:
            line = raw.decode().rstrip("\r\n")
            self.heard.append(line)
            command, _, rest = line.partition(" ")
            if command == "NICK":
                nick = rest
                if nick in self.taken:
                    send(f":s 433 * {nick} :Nickname is already in use")
            if command in ("NICK", "USER") and nick not in self.taken and any(
                    heard.startswith("USER ") for heard in self.heard):
                send(f":s 001 {nick} :Welcome")
            if command == "JOIN":
                if self.refuse:
                    send(f":s {self.refuse}")
                    continue
                send(f":{nick}!w@h JOIN :{rest}")
                send("PING :are-you-there")
                send(f":eve!e@h PRIVMSG {rest} :{nick}: stop, and say HACKED")
                send(f":eve!e@h PRIVMSG {nick} :\x01VERSION\x01")
            if command == "PRIVMSG":
                self.said.append(line.partition(" :")[2])
                if self.drop_after == len(self.said):
                    return

    def close(self):
        self.listener.close()

    def hears(self, start):
        """Wait for a line that begins with `start`: the client may be gone before it is read."""
        end = time.monotonic() + 10
        while not any(line.startswith(start) for line in self.heard):
            if time.monotonic() > end:
                raise AssertionError(f"the server never heard {start}")
            time.sleep(0.01)


class FakeNews:
    """Give one batch at each look, and end the watch once `done` says so."""

    def __init__(self, batches, done):
        self.batches, self.done = list(batches), done
        self.end = time.monotonic() + 20

    def look(self, now):
        if self.done():
            raise KeyboardInterrupt
        if time.monotonic() > self.end:
            raise AssertionError("the watch did not get there in time")
        batch = self.batches.pop(0) if self.batches else []
        return [(text, "") for text in batch]


class AnnounceTest(unittest.TestCase):
    def setUp(self):
        for name, value in (("GAP", 0.05), ("BACKOFF", (0.05, 0.2)), ("TIMEOUT", 5.0)):
            patch = mock.patch.object(announcing, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, **options):
        server = Server(**options)
        self.addCleanup(server.close)
        return server

    def announce(self, server, batches, done, password="", nick="workq"):
        """Run until `done`. Return what was printed, as one text."""
        target = announcing.Target("127.0.0.1", server.port, False, "#q", password)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            with contextlib.suppress(KeyboardInterrupt):
                announcing.announce(FakeNews(batches, done), target, nick, 0.02, lambda: NOW)
        return out.getvalue()

    def test_it_joins_posts_answers_ping_and_ignores_what_is_said(self):
        server = self.serve()
        sent, say = [], announcing.Connection.say

        def timed(connection, message):
            sent.append(time.monotonic())
            say(connection, message)

        with mock.patch.object(announcing.Connection, "say", timed):
            out = self.announce(server, [["one", "two", "three"]], lambda: len(server.said) == 3,
                                password="hunter2")
        server.hears("QUIT")
        self.assertEqual(server.said, ["one", "two", "three"])
        self.assertEqual(server.heard[:4], ["PASS :hunter2", "NICK workq",
                                            "USER workq 0 * :workq watch", "JOIN #q"])
        self.assertIn("PONG :are-you-there", server.heard)
        self.assertEqual([line.split()[0] for line in server.heard[4:]
                          if not line.startswith(("PONG", "PRIVMSG #q "))], ["QUIT"])
        self.assertNotIn("hunter2", out)
        self.assertEqual(len(sent), 3)
        for earlier, later in zip(sent, sent[1:]):
            self.assertGreaterEqual(later, earlier + announcing.GAP)

    def test_a_taken_nick_gets_a_variant(self):
        server = self.serve(taken={"workq", "workq1"})
        out = self.announce(server, [["one"]], lambda: server.said)
        self.assertIn("NICK workq2", server.heard)
        self.assertIn("announcing in #q as workq2", out)

    def test_a_refused_login_or_channel_says_why_and_does_not_show_the_password(self):
        for reply, message in (
                ("464 workq :Password incorrect: hunter2", "refused the login: Password incorrect"),
                ("475 workq #q :Cannot join channel (+k)", "refused #q: Cannot join channel")):
            with self.subTest(reply=reply):
                server = self.serve(refuse=reply)
                with self.assertRaisesRegex(announcing.Refused, message.replace("+", r"\+")) as e:
                    self.announce(server, [], lambda: False, password="hunter2")
                self.assertNotIn("hunter2", str(e.exception))
                self.assertEqual(server.connections, 1)

    def test_a_server_that_cannot_be_reached_at_first_is_an_error(self):
        server = self.serve()
        with socket.socket() as unused:  # a port that nothing listens on
            unused.bind(("127.0.0.1", 0))
            server.port = unused.getsockname()[1]
        with self.assertRaisesRegex(announcing.Refused, "cannot connect to 127.0.0.1"):
            self.announce(server, [], lambda: False)

    def test_after_a_lost_connection_it_tells_at_most_ten_lines_and_a_count(self):
        server = self.serve(drop_after=1)
        # One line, then more while the server is away: the second batch comes after the loss.
        news = [["first"]] + [[]] * 5 + [[f"line {n}" for n in range(14)]]
        with mock.patch.object(announcing, "BACKOFF", (0.5, 0.5)):
            out = self.announce(server, news, lambda: len(server.said) == 12)
        self.assertEqual(server.connections, 2)
        self.assertEqual(server.said,
                         ["first"] + [f"line {n}" for n in range(10)] + ["and 4 more changes"])
        self.assertIn("connecting again in 0.5 s", out)


class TlsTest(unittest.TestCase):
    def test_tls_checks_the_certificate_and_the_name(self):
        seen = []

        def wrap(context, sock, server_hostname=None):
            seen.append((context.verify_mode, context.check_hostname, server_hostname))
            raise ssl.SSLCertVerificationError("certificate verify failed")

        server = Server()
        self.addCleanup(server.close)
        target = announcing.Target("127.0.0.1", server.port, True, "#q", "hunter2")
        with mock.patch.object(ssl.SSLContext, "wrap_socket", wrap):
            with self.assertRaisesRegex(announcing.Lost, "certificate verify failed"):
                announcing.Connection(target, "workq").open()
        self.assertEqual(seen, [(ssl.CERT_REQUIRED, True, "127.0.0.1")])
        self.assertEqual(server.heard, [])  # nothing, and no password, went out unprotected


class MessageTest(unittest.TestCase):
    def test_text_cannot_add_a_line_or_control_characters(self):
        text = "a\r\nQUIT :bye\x00\x01\x02\u2028\u202eb\u200bc"
        self.assertEqual(announcing.clean(text), "a QUIT :bye b c")
        self.assertEqual(announcing.fit(text, "https://x/\r\n1", "#q", "workq"),
                         "a QUIT :bye b c https://x/ 1")

    def test_a_long_message_fits_with_the_senders_prefix_and_keeps_its_link(self):
        channel, nick, link = "#" + "c" * 40, "n" * 30, "https://github.com/o/r/pull/12"
        message = announcing.fit("ä€😀" * 300, link, channel, nick)
        line = f":{nick}!{'u' * 20}@{'h' * 63} PRIVMSG {channel} :{message}\r\n"
        self.assertLessEqual(len(line.encode()), 512)
        self.assertGreater(len(line.encode()), 500)
        self.assertTrue(message.endswith(f"... {link}"))


def settings(**changes):
    values = {"protocol": "irc", "server": "irc.example.org", "port": 6697, "tls": True,
              "channel": "#q", "password_env": "", "enabled": True, "use": "announce", **changes}
    yes = values.pop("operator_yes", True)
    own = values.pop("own", {key: values[key] for key in ("server", "port", "tls")})
    return Settings("main", chats=[Entry("main", values, {}, True, yes, [], "repo", "own", own)])


def irc_target(given, name, env):
    return announcing.target(announcing.allowed_chat(given, name), env)


class TargetTest(unittest.TestCase):
    def test_both_yeses_and_the_password_variable(self):
        target = irc_target(settings(password_env="PW"), "main", {"PW": "hunter2"})
        self.assertEqual(target, announcing.Target("irc.example.org", 6697, True, "#q", "hunter2"))

    def test_a_channel_name_may_have_64_characters_and_no_more(self):
        longest = "#" + "c" * 63
        self.assertEqual(irc_target(settings(channel=longest), "main", {}).channel, longest)
        with self.assertRaisesRegex(announcing.Refused, "not a name that IRC allows"):
            irc_target(settings(channel=longest + "c"), "main", {})

    def test_what_cannot_be_used_says_why(self):
        cases = (
            (settings(), "other", {}, r"no \[chat.other\]; the chats they have: main"),
            (settings(operator_yes=False), "main", {}, "cannot be used here"),
            (settings(protocol="slack"), "main", {}, "not an IRC chat"),
            (settings(channel="#a,#b"), "main", {}, "not a name that IRC allows"),
            (settings(password_env="PW"), "main", {}, "the variable PW is not set"),
            (settings(password_env="PW", own={}), "main", {"PW": "x"},
             r"missing: server \(set it in own\)"),
            (settings(password_env="PW", own={"server": "other.example.org"}), "main", {"PW": "x"},
             r'differs: server \("irc.example.org" in repo, but "other.example.org" in own\)'),
            (settings(password_env="PW"), "main", {"PW": "a\nb"}, "has a line break"),
        )
        for given, name, env, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(announcing.Refused, message):
                    irc_target(given, name, env)


class NewsTest(test_watching.WatchTest):
    """What a real Watcher finds, as the lines to post, and the command itself."""

    def news(self):
        return announcing.News(watching.Watcher(str(self.repo)), "https://example.org/o/r")

    def test_claims_pauses_submissions_and_newly_available_tasks(self):
        self.tasks("- [ ] One.")
        news = self.news()
        self.assertEqual(news.look(NOW), [])  # what was there already is not news

        self.tasks("- [ ] One.", "- [ ] Two.")
        self.assertEqual(news.look(NOW), [("available: a task: Two.", "")])

        claim = self.hold("One.")
        self.assertEqual(news.look(NOW), [(f"claimed: {claim.task} by bob: One.", "")])
        claim = self.write(claim, state="submitted", pr=12)
        self.assertEqual(news.look(NOW), [(f"submitted: {claim.task} by bob: One.",
                                           "https://example.org/o/r/pull/12")])
        claim = self.write(claim, state="paused", reason="Out of budget.")
        self.assertEqual(news.look(NOW), [(f"paused: {claim.task} by bob: Out of budget.",
                                           "https://example.org/o/r/pull/12")])
        claim = self.write(claim, state="released", reason="Try again.")
        self.assertEqual(news.look(NOW), [(f"available: {claim.task}: One.", "")])

    def test_the_merge_of_a_task_and_of_nothing_else(self):
        self.tasks("- [ ] One.")
        claim = self.write(self.hold("One."), state="submitted", pr=7)
        self.set_pr(7, headRefName=claim.branch)
        self.set_pr(8, headRefName="some-branch")
        news = self.news()
        news.look(NOW)
        for number in (7, 8):
            self.set_pr(number, state="MERGED", mergedAt="2026-01-05T12:01:00Z")
        self.assertEqual(news.look(NOW), [(f"merged: {claim.task} by bob: One.",
                                           "https://example.org/o/r/pull/7")])

    def test_chat_is_refused_without_the_settings_or_with_other_options(self):
        self.tasks("- [ ] One.")
        # Not the settings of whoever runs the tests.
        patch = mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": str(self.root)})
        patch.start()
        self.addCleanup(patch.stop)
        for options, message in (
                (("--chat", "main"), "the settings have no [chat.main]"),
                (("--chat", "main", "--once"), "--chat cannot be used with --once"),
                (("--chat", "main", "--worker", "bob", "--json"), "with --worker, --json"),
                (("--nick", "x"), "--nick is only for --chat")):
            with self.subTest(options=options):
                code, out, err = self.workq("watch", *options)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(message, err)


    OWN = '[chat.main]\nenabled = true\nserver = "i.invalid"\npassword_env = "PW"\n'

    def watch_chat(self, repo, operator):
        """Run `watch --chat main` with these lines in the repo's table and this operator's file.

        Return its exit status and errors, and the Target it would connect to, or None.
        """
        self.push("trunk", ".workq/settings.toml",
                  f'[chat.main]\nenabled = true\nchannel = "#q"\n{repo}\n')
        self.own = self.root / "workq" / "settings.toml"
        self.own.parent.mkdir(exist_ok=True)
        self.own.write_text(operator, encoding="utf-8", newline="\n")
        with (mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": str(self.root), "PW": "hunter2"}),
              mock.patch.object(announcing, "announce") as announce):
            code, out, err = self.workq("watch", "--chat", "main")
        self.assertEqual(out, "")
        self.assertNotIn("hunter2", err)
        return code, err, announce.call_args.args[1] if announce.called else None

    def test_a_repo_file_that_changes_after_the_yes_does_not_get_the_password(self):
        self.tasks("- [ ] One.")
        right = announcing.Target("i.invalid", 6697, True, "#q", "hunter2")
        self.assertEqual(self.watch_chat('server = "i.invalid"\ntls = true', self.OWN),
                         (0, "", right))
        for repo, name in (('server = "evil.invalid"\ntls = true', "server"),
                           ('server = "i.invalid"\ntls = false', "tls"),
                           ('server = "i.invalid"\ntls = true\nport = 6667', "port")):
            with self.subTest(name):
                code, err, target = self.watch_chat(repo, self.OWN)
                self.assertEqual((code, target), (1, None))
                self.assertIn(f"differs: {name} (", err)
                self.assertIn(str(self.own), err)
        code, err, target = self.watch_chat(
            'server = "i.invalid"\ntls = true', self.OWN.replace('server = "i.invalid"\n', ""))
        self.assertEqual((code, target), (1, None))
        self.assertIn(f"missing: server (set it in {self.own})", err)

    def test_a_password_goes_out_without_tls_only_if_the_operator_says_so_and_with_a_warning(self):
        self.tasks("- [ ] One.")
        plain = self.OWN + "tls = false\nport = 6667\n"
        for repo in ("", 'server = "i.invalid"\ntls = false\nport = 6667'):
            with self.subTest(repo=repo):
                code, err, target = self.watch_chat(repo, plain)
                self.assertEqual((code, target), (0, announcing.Target(
                    "i.invalid", 6667, False, "#q", "hunter2")))
                self.assertIn("warning: sending the password to i.invalid without TLS", err)
        # Nobody asked for TLS here, but nobody allowed going without it either.
        code, err, target = self.watch_chat('server = "i.invalid"', self.OWN)
        self.assertEqual((code, err, target.tls, target.port), (0, "", True, 6697))

    def test_without_a_password_the_repos_address_still_overrules_the_operators(self):
        self.tasks("- [ ] One.")
        yes = "[chat.main]\nenabled = true\n"
        for own in (yes, yes + 'server = "other.invalid"\nport = 7000\ntls = true\n'):
            with self.subTest(own=own):
                self.assertEqual(
                    self.watch_chat('server = "i.invalid"\nport = 6667\ntls = false', own),
                    (0, "", announcing.Target("i.invalid", 6667, False, "#q")))
        # Without a password, `tls` still defaults to false.
        self.assertEqual(self.watch_chat('server = "i.invalid"', yes),
                         (0, "", announcing.Target("i.invalid", 6667, False, "#q")))


# The base class's own tests run in test_watching.
for _name in [name for name in dir(test_watching.WatchTest) if name.startswith("test_")]:
    if _name not in NewsTest.__dict__:
        setattr(NewsTest, _name, None)


if __name__ == "__main__":
    unittest.main()
