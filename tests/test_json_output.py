"""JSON that workq prints has no control or invisible character in it, and says the same."""
import ast
import json
import unittest
from pathlib import Path

from tests import test_choosing
from workq.visibility import escaped, to_json

ROOT = Path(__file__).resolve().parent.parent
# A C1 control that starts an escape sequence, a direction override, ESC, DEL, a line separator,
# an invisible character beyond 16 bits, and half a surrogate pair.
STEERING = "\x9b2J \u202e \x1b \x7f \u2028 \U000e0001 \udc9b"
REASON = f"Grüße, Ελληνικά, 日本語 😀 {STEERING}"


def bare(text):
    """Return the characters of `text` that could steer a terminal or cannot be seen."""
    return {character for character in text if not character.isprintable() and character != "\n"}


class ToJsonTest(unittest.TestCase):
    def test_a_program_reads_the_same_and_letters_stay_readable(self):
        data = {"reason": REASON, REASON: [1, None, True, 'a\\b "c"\n']}
        for indent in (2, None):
            with self.subTest(indent=indent):
                text = to_json(data, indent=indent)
                self.assertEqual(json.loads(text), data)
                self.assertEqual(bare(text), set())
                self.assertIn("Grüße, Ελληνικά, 日本語 😀", text)
                self.assertIn("\\u009b2J \\u202e \\u001b \\u007f \\u2028 \\udb40\\udc01", text)

    def test_ordinary_json_is_written_as_before(self):
        data = {"text": "Ordinary, with ümlauts.\tAnd a tab.", "list": [1, 2]}
        plain = json.dumps(data, indent=2, ensure_ascii=False)
        self.assertEqual(to_json(data), plain)
        self.assertEqual(escaped(plain + "\n"), plain + "\n")

    def test_no_command_prints_json_in_another_way(self):
        for path in sorted((ROOT / "workq" / "commands").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "print"
                        and node.args):
                    continue
                printed = ast.unparse(node.args[0])
                with self.subTest(file=path.name, printed=printed):
                    self.assertNotIn("json.dumps", printed)
                    if ".to_json()" in printed:
                        self.assertTrue(printed.startswith("escaped("))


class CommandTest(test_choosing.ChoosingTest):
    def test_the_json_of_commands_and_records_is_escaped(self):
        self.tasks("- [ ] One.")
        reason = f"Grüße \x9b2J \u202e"
        claim = self.write(self.hold("One."), state="paused", reason=reason)
        for args, read in ((("status", "--json"),
                            lambda data: data["tasks"][0]["reason"]),
                           (("show", claim.task, "--json"),
                            lambda data: data["attempts"][0]["reason"]),
                           (("watch", "--once", "--json"), None),
                           (("release", claim.task, "--maintainer", "--reason", reason),
                            lambda data: data["reason"])):
            with self.subTest(args[0]):
                _, out, err = self.workq(*args)
                self.assertTrue(out, err)
                self.assertEqual(bare(out), set())
                self.assertIn("\\u009b2J \\u202e", out)
                if read:
                    self.assertIn(reason, read(json.loads(out)))


if __name__ == "__main__":
    unittest.main()
