"""`workq watch --chat` in a Discord chat, against a stand-in server on this machine."""
import contextlib
import http.client
import http.server
import io
import json
import os
import re
import ssl
import threading
import traceback
import unittest
from datetime import datetime, timezone
from unittest import mock

from tests import test_settings
from workq import announcing, discord

NOW = datetime(2026, 1, 5, 12, 0, 0, tzinfo=timezone.utc)
ID, TOKEN = "123456789012345678", "s3cr3t-Token_77"
URL = f"https://discord.com/api/webhooks/{ID}/{TOKEN}"
REPO = '[chat.discord]\nenabled = true\nprotocol = "discord"\n'
OWN = '[chat.discord]\nenabled = true\nwebhook_env = "MY_HOOK"\n'


class Server:
    """Answers each POST with the next of `answers`, (status, headers, body), and then with 200."""

    def __init__(self, answers=()):
        self.answers, self.requests = list(answers), []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((self.path, self.headers, json.loads(body)))
                answer = outer.answers.pop(0) if outer.answers else (200, {}, "{}")
                if answer is None:  # hang up without an answer
                    return
                status, headers, text = answer
                self.send_response(status)
                for name, value in {**headers, "Content-Length": str(len(text))}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *args):
                pass

        self.http = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

    def connect(self, host, *, timeout, context):
        """Stand in for HTTPSConnection."""
        self.host, self.context = host, context
        return http.client.HTTPConnection(*self.http.server_address, timeout=timeout)

    def close(self):
        self.http.shutdown()
        self.http.server_close()


class Clock:
    """A clock that only sleeping moves."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeNews:
    """Give one batch at each look, and end the watch after the last."""

    def __init__(self, batches):
        self.batches = list(batches)

    def look(self, now):
        if not self.batches:
            raise KeyboardInterrupt
        return [(text, "") for text in self.batches.pop(0)]


class StandInTest(unittest.TestCase):
    def serve(self, *answers):
        server = Server(answers)
        self.addCleanup(server.close)
        patch = mock.patch.object(http.client, "HTTPSConnection", server.connect)
        patch.start()
        self.addCleanup(patch.stop)
        return server

    def post(self, *answers):
        """Return the server and the exception that posting one message raises, or None."""
        server = self.serve(*answers)
        try:
            discord.Webhook(ID, TOKEN).post("hello")
        except (discord.SlowDown, discord.Refused, discord.Lost) as error:
            shown = "".join(traceback.format_exception(error))
            self.assertNotIn(TOKEN, shown)
            self.assertNotIn(ID, shown)
            return server, error
        return server, None


class PostTest(StandInTest):
    def test_one_request_that_notifies_nobody(self):
        server, error = self.post()
        self.assertIsNone(error)
        [(path, headers, body)] = server.requests
        # Without the version, Discord gives Retry-After in milliseconds.
        self.assertEqual((server.host, path), ("discord.com",
                                               f"/api/v10/webhooks/{ID}/{TOKEN}?wait=true"))
        self.assertEqual(body, {"content": "hello", "allowed_mentions": {"parse": []}, "flags": 4})
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertTrue(headers["User-Agent"].startswith("DiscordBot ("))

    def test_it_checks_the_certificate_and_the_name(self):
        server, _ = self.post()
        self.assertEqual((server.context.verify_mode, server.context.check_hostname),
                         (ssl.CERT_REQUIRED, True))

    def test_a_redirect_is_not_followed_and_not_shown(self):
        for status in (301, 302, 307, 308):
            with self.subTest(status):
                server, error = self.post((status, {"Location": f"{URL}?elsewhere"}, TOKEN))
                self.assertIsInstance(error, discord.Lost)
                self.assertIn(f"redirect ({status})", str(error))
                self.assertNotIn("elsewhere", str(error))
                self.assertEqual(len(server.requests), 1)

    def test_a_webhook_that_is_gone_or_refused(self):
        for status in (400, 401, 403, 404):
            with self.subTest(status):
                _, error = self.post(
                    (status, {}, json.dumps({"message": f"Unknown {URL}\x1b[2J"})))
                self.assertIsInstance(error, discord.Refused)
                self.assertIn(f"{status} Unknown https://discord.com/api/webhooks/***/*** [2J",
                              str(error))

    def test_what_may_work_later(self):
        for answer in ((500, {}, "oops"), (503, {}, "[1]"), (408, {}, ""), (429, {}, "<html>"),
                       (429, {"Retry-After": "nan"}, '{"retry_after": -1}'), None):
            with self.subTest(answer):
                self.assertIsInstance(self.post(answer)[1], discord.Lost)

    def test_errors_of_the_connection_do_not_show_the_url(self):
        for error in (OSError(f"no route to {URL}"), http.client.InvalidURL(URL),
                      ssl.SSLCertVerificationError("certificate verify failed"), TimeoutError()):
            with self.subTest(error):
                with mock.patch.object(http.client.HTTPConnection, "request", side_effect=error):
                    _, raised = self.post()
                self.assertIsInstance(raised, discord.Lost)
                self.assertIn("cannot post to discord.com: ", str(raised))

    def test_slowing_down_takes_the_longest_time_told(self):
        for headers, body, seconds in (
                ({}, '{"retry_after": 1.5}', 1.5),
                ({"Retry-After": "65"}, "<html>", 65),
                ({"Retry-After": "2", "X-RateLimit-Reset-After": "1.2"},
                 '{"retry_after": 1.3}', 2)):
            with self.subTest(body=body):
                _, error = self.post((429, headers, body))
                self.assertIsInstance(error, discord.SlowDown)
                self.assertEqual(error.seconds, seconds)


class AnnounceTest(StandInTest):
    def announce(self, server, batches, every=60):
        """Return what was said, when, and what was printed."""
        clock, out, times = Clock(), io.StringIO(), []
        hook = discord.Webhook(ID, TOKEN)
        post = discord.Webhook.post

        def timed(self, content):
            times.append(clock())
            post(self, content)

        with (mock.patch.object(discord.Webhook, "post", timed),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(out)):
            try:
                with contextlib.suppress(KeyboardInterrupt):
                    discord.announce(FakeNews(batches), hook, "discord", every, lambda: NOW,
                                     clock, clock.sleep)
            finally:
                self.assertNotIn(TOKEN, out.getvalue())
                self.assertNotIn(ID, out.getvalue())
        return [body["content"] for _, _, body in server.requests], times, out.getvalue()

    def test_the_same_pace_as_irc(self):
        said, times, out = self.announce(self.serve(), [["one", "two", "three"], ["four"]])
        self.assertEqual(said, ["one", "two", "three", "four"])
        self.assertEqual(times, [0, announcing.GAP, 2 * announcing.GAP, 60])
        self.assertIn("announcing in chat discord", out)

    def test_after_an_outage_it_tells_at_most_ten_lines_and_a_count(self):
        batches = [[f"line {n}"] for n in range(14)]
        said, times, out = self.announce(self.serve(*[(500, {}, "")] * 3),
                                         batches + [[]] * 3, every=10)
        self.assertEqual(times[:4], [0, 5, 15, 35])  # it waits 5, 10 and then 20 seconds
        self.assertEqual(said[:3], ["line 0"] * 3)
        self.assertIn("trying again in 20 s", out)
        # Four lines were waiting when it was back, so none is left out.
        self.assertEqual(said[3:], [f"line {n}" for n in range(14)])

        said, _, _ = self.announce(self.serve((500, {}, "")),
                                   [[f"line {n}" for n in range(14)]])
        self.assertEqual(said[1:], [f"line {n}" for n in range(10)] + ["and 4 more changes"])

    def test_a_long_outage_counts_every_line_once_and_the_waits_have_a_limit(self):
        failures = [(500, {}, "")] * 9
        said, times, _ = self.announce(self.serve(*failures),
                                       [["a"] * 11] + [["b"]] * 20 + [[]] * 3)
        waits = [later - earlier for earlier, later in zip(times, times[1:])][:9]
        self.assertEqual(waits, [5, 10, 20, 40, 80, 160, 300, 300, 300])
        self.assertEqual(said[9:19], ["a"] * 10)
        # It was back after 1215 seconds, when all 31 lines were waiting.
        self.assertEqual(said[19:], ["and 21 more changes"])

    def test_a_success_starts_the_waits_from_the_beginning(self):
        failed, good = (500, {}, ""), (200, {}, "")
        _, times, _ = self.announce(self.serve(failed, failed, good, failed), [["one", "two"]])
        self.assertEqual(times, [0, 5, 15, 17, 22])

    def test_it_waits_as_long_as_it_is_told_and_leaves_nothing_out(self):
        lines = [f"line {n}" for n in range(14)]
        said, times, out = self.announce(
            self.serve((429, {}, '{"retry_after": 130.5}'), (429, {}, '{"retry_after": 0.3}')),
            [lines, [], [], [], []])
        self.assertEqual(said, ["line 0", "line 0", *lines])
        self.assertEqual(times[:3], [0, 130.5, 130.5 + announcing.GAP])
        self.assertIn("slow down; waiting 130.5 s", out)

    def test_it_stops_when_the_webhook_is_gone(self):
        server = self.serve((200, {}, ""), (404, {}, '{"message": "Unknown Webhook"}'))
        with self.assertRaisesRegex(discord.Refused, "404 Unknown Webhook"):
            self.announce(server, [["one", "two", "three"]])
        self.assertEqual(len(server.requests), 2)


class MessageTest(unittest.TestCase):
    def test_text_cannot_format_link_or_mention(self):
        for text, expected in (
                ("claimed: wq-1 by bob_x: Fix.", r"claimed: wq-1 by bob\_x: Fix."),
                ("[here](https://evil.example)", r"\[here\]\(https\://evil.example\)"),
                ("<https://evil.example>", r"\<https\://evil.example\>"),
                ("@everyone <@1> <#2>", r"\@everyone \<\@1\> \<\#2\>"),
                ("**b** ~~s~~ ||h|| `c`", r"\*\*b\*\* \~\~s\~\~ \|\|h\|\| \`c\`"),
                (r"\*b* <:x:1>", r"\\\*b\* \<\:x\:1\>"),
                ("a\r\n# b\n> c\u202e\u200b", r"a \# b \> c")):
            with self.subTest(text):
                self.assertEqual(discord.compose(text, ""), expected)

    def test_a_long_message_fits_and_keeps_its_link_and_its_escapes(self):
        link = "https://github.com/o/r_x/pull/12"
        for text in ("x" * 5000, "*" * 5000, "x" + "*" * 5000, "\U0001f600" * 5000):
            with self.subTest(text[:2]):
                message = discord.compose(text, link)
                size = len(message.encode("utf-16-le")) // 2
                self.assertLessEqual(size, 2000)
                self.assertGreater(size, 1990)
                self.assertTrue(message.endswith(f"... {link}"))
                cut = message.removesuffix(f"... {link}")
                self.assertIsNone(re.search(r"(?<!\\)(\\\\)*\\$", cut))
        exact = "x" * (2000 - len(link) - 1)
        self.assertEqual(discord.compose(exact, link), f"{exact} {link}")


class CommandTest(test_settings.SettingsTest):
    """The settings of a Discord chat, and the command itself."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"MY_HOOK": URL})
        patch.start()
        self.addCleanup(patch.stop)

    def everything(self):
        """Return the exit status, the JSON, and all that `settings` and `watch` print."""
        code, data, err = self.data()
        _, out, text_err = self.settings()
        with mock.patch.object(discord, "announce"):
            watched = self.workq("watch", "--chat", "discord")
        shown = json.dumps(data) + err + out + text_err + "".join(map(str, watched))
        self.assertNotIn(TOKEN, shown)
        self.assertNotIn(ID, shown)
        return code, data, shown

    def test_a_discord_chat_with_two_yeses(self):
        self.repo_settings(REPO)
        path = self.operator_settings(OWN)
        code, data, shown = self.everything()
        self.assertEqual((code, data["warnings"], self.allowed(data)), (0, [], {"discord": True}))
        self.assertEqual(data["settings"]["chat"]["discord"],
                         {"enabled": True, "use": "announce", "protocol": "discord",
                          "webhook_env": "MY_HOOK"})
        self.assertIs(data["chat"]["discord"]["webhook_set"], True)
        self.assertIsNone(data["chat"]["discord"]["command"])
        self.assertIn("may use chat.discord: yes\n", self.settings()[1])
        self.assertIn("whose URL is in the variable MY_HOOK", shown)

        with mock.patch.dict(os.environ, {"MY_HOOK": ""}):
            _, data, shown = self.everything()
        self.assertIs(data["chat"]["discord"]["webhook_set"], False)
        self.assertIn("missing: the variable MY_HOOK is not set here", shown)
        self.assertIn("the variable MY_HOOK is not set", shown)

        for repo, own, message in (
                (REPO.replace("true", "false"), OWN, "the project's yes is missing"),
                (REPO, OWN.replace("true", "false"), "the operator's yes is missing"),
                (REPO, "[chat.discord]\nenabled = true\n",
                 f"missing: webhook_env (set it in {path})")):
            with self.subTest(message):
                self.repo_settings(repo + f"# {message[:12]}\n")
                self.operator_settings(own)
                code, data, shown = self.everything()
                self.assertEqual((code, self.allowed(data)), (0, {"discord": False}))
                self.assertIn(message, shown)
                self.assertIn("chat discord cannot be used here", shown)

    def test_a_webhook_url_in_either_file_is_an_error_and_is_not_repeated(self):
        other = f"https://ptb.discordapp.com/api/v10/webhooks/{ID}/{TOKEN}?wait=true"
        for repo, own, line in (
                (REPO + f'webhook_env = "{URL}"\n', OWN, 4),
                (REPO + f'server = "{URL}"\n', OWN, 4),
                (REPO + f'"{URL}" = 1\n', OWN, 4),
                (REPO + f"# {URL}\n", OWN, 4),
                (REPO + f"{URL}\n", OWN, 4),
                (REPO + f'[lead]\nlogins = ["{URL}"]\n', OWN, 5),
                (REPO, OWN.replace("MY_HOOK", URL), 3),
                (REPO, OWN.replace("MY_HOOK", other), 3),
                (REPO, OWN + f'[worker]\ncommand = ["x", "{URL}"]\n', 5),
                (REPO, OWN + f'[chat."{URL}"]\n', 4)):
            with self.subTest(repo=repo, own=own):
                self.repo_settings(repo)
                path = self.operator_settings(own)
                code, data, shown = self.everything()
                where = ".workq/settings.toml on trunk" if own == OWN else path
                self.assertEqual(code, 1)
                self.assertIn(f"{where}: there is a webhook URL on line {line}. ", shown)
                self.assertIn("belongs only in an environment variable", shown)
                if "[worker]" in own:
                    self.assertFalse(data["worker"]["allowed"])
                in_chat = 'webhook_env = "http' in repo + own or "server" in repo or " = 1" in repo
                if in_chat:
                    self.assertEqual(self.allowed(data), {"discord": False})

    def test_webhook_env_in_the_repos_file_is_an_error(self):
        self.operator_settings(OWN)
        for repo, message in (
                (REPO + 'webhook_env = "HIDDEN_NAME"\n',
                 "chat.discord.webhook_env belongs only in the operator's own file"),
                ('webhook_env = "HIDDEN_NAME"\n' + REPO, "webhook_env looks like a secret"),
                ('[chat]\nwebhook_env = "HIDDEN_NAME"\n' + REPO,
                 "chat.webhook_env looks like a secret")):
            with self.subTest(message):
                self.repo_settings(repo)
                code, _, shown = self.everything()
                self.assertEqual(code, 1)
                self.assertIn(message, shown)
                self.assertNotIn("HIDDEN_NAME", shown)

    def test_webhook_env_must_be_a_name_and_settings_for_irc_are_not_used(self):
        self.repo_settings(REPO + 'channel = "#a"\n')
        self.operator_settings(OWN.replace("MY_HOOK", f"{ID}/{TOKEN}"))
        code, _, shown = self.everything()
        self.assertEqual(code, 1)
        self.assertIn("Put the webhook's URL in that variable", shown)
        self.operator_settings(OWN + "port = 7000\n")
        code, data, _ = self.everything()
        self.assertEqual((code, self.allowed(data)), (0, {"discord": True}))
        self.assertEqual([re.search(r"chat\.discord\.\w+ is not used", warning)[0]
                          for warning in data["warnings"]],
                         ["chat.discord.channel is not used", "chat.discord.port is not used"])
        self.repo_settings('[chat.discord]\nenabled = true\nserver = "i.invalid"\n')
        self.operator_settings(OWN)
        _, data, _ = self.everything()
        self.assertIn('chat.discord.webhook_env is not used, because the protocol in '
                      '.workq/settings.toml on trunk is "irc"', data["warnings"][0])

    def test_only_a_discord_webhook_url_is_used(self):
        self.repo_settings(REPO)
        self.operator_settings(OWN)
        for url in (URL.replace("https", "http"), URL.replace("discord.com", "evil.example"),
                    URL.replace("discord.com", "discord.com.evil.example"),
                    URL.replace("discord.com", "discord.com@evil.example"),
                    URL.replace("discord.com", "discord.com:444"), URL + "?x=1", URL + "/../x",
                    URL + "\n", URL.replace("webhooks", "channels")):
            with self.subTest(url), mock.patch.dict(os.environ, {"MY_HOOK": url}):
                self.assertIn("MY_HOOK is not a webhook URL", self.everything()[2])

    def test_the_command_announces_in_the_chat(self):
        self.repo_settings(REPO)
        self.operator_settings(OWN)
        with mock.patch.object(discord, "announce") as announce:
            code, out, err = self.workq("watch", "--chat", "discord", "--every", "30")
        self.assertEqual((code, out, err), (0, "", ""))
        news, hook, name, every, _ = announce.call_args.args
        self.assertIsInstance(news, announcing.News)
        self.assertEqual((hook, name, every), (discord.Webhook(ID, TOKEN), "discord", 30))
        self.assertNotIn(TOKEN, repr(hook))
        with mock.patch.object(discord, "announce", side_effect=discord.Refused("gone")):
            code, _, err = self.workq("watch", "--chat", "discord")
        self.assertEqual((code, err), (1, "workq: gone\n"))
        code, _, err = self.workq("watch", "--chat", "discord", "--nick", "x")
        self.assertEqual(code, 1)
        self.assertIn("--nick is only for IRC", err)


# The base class's own tests run in test_settings.
for _name in [name for name in dir(test_settings.SettingsTest) if name.startswith("test_")]:
    if _name not in CommandTest.__dict__:
        setattr(CommandTest, _name, None)


if __name__ == "__main__":
    unittest.main()
