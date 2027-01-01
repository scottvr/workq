"""workq gives every field that the dashboard in `workq/dashboard` reads.

The dashboard's own tests need Claude Code and keep the list of those fields, in
`workq/dashboard/tests/fields.ts`. This fills what each look prints, without a repo.
"""
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from workq import (catalog, checking, holds, ledger, limits, overview, prices, proposing, settings,
                   showing, sprints, status, summary, who)
from workq.claims import Claim, Revision
from workq.commands import ledger as ledger_command
from workq.commands import settings as settings_command
from workq.github import Result
from workq.showing import FINISHED
from workq.tasks import parse_tasks

FIELDS = Path(__file__).parent.parent / "workq" / "dashboard" / "tests" / "fields.ts"
NOW = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
[TASK] = parse_tasks("- [ ] Do it.\n  - [ ] A step.\n")
CLAIM = Claim("wq-00000001", "submitted", ("Work",), "Do it.", "0" * 40, "ann", "at-00000001",
              "workq/wq-00000001/at-00000001", NOW, NOW, 7, target="sprint/spring",
              revise=Revision("rv-00000001", "Please.", NOW, False))

COUNTS = dict.fromkeys((status.AVAILABLE, status.CLAIMED, status.IN_REVIEW, status.PAUSED,
                        status.WAITING, status.BLOCKED, FINISHED), 1)


def _overview():
    found = overview.Overview(NOW, "sprint/spring", sprint="sprint/spring",
                              tasks=COUNTS)
    found.waiting = [overview.Waiting("review", "Do it.", "workq review 7", 7, checks="passed")]
    found.working = [overview.Working("ann", CLAIM.task, "Do it.", "working", NOW)]
    found.events = [overview.Happened(NOW, "submitted", CLAIM.task, 7, "ann", "Submit", "Do it.")]
    return found.to_data()


def _status():
    entry = status.Entry(status.IN_REVIEW, None, TASK, CLAIM, on_offer_since=NOW)
    return status.Status(NOW, "sprint/spring", None, [entry], problems=["odd"]).to_data()


def _who():
    person = who.Person("ann", "Ann", "ann@example.com", who.Act("claimed", NOW, "0" * 40, "Claim", CLAIM.task),
                        holds=[who.Held("working", CLAIM)])
    return who.Who(NOW, NOW, [person]).to_data()


def _sprint():
    def sprint(name):
        return sprints.Sprint(f"sprint/{name}", NOW, [Result(3, f"sprint/{name}", "open", None)],
                              COUNTS)
    return sprints.Sprints("sprint/spring", sprint("spring"), sprint("winter"), [sprint("autumn")],
                           [sprint("summer")], ["Merge it."]).to_data()


def _ledger():
    reservation = ledger.Reservation(1, "repo", "Do it.", "at-00000001", "0" * 40, "acme", "big-1",
                                     NOW, Decimal("0.5"))
    return ledger_command._to_data(ledger.Ledger(Path("ledger").absolute()), [reservation])


def _worker():
    with tempfile.TemporaryDirectory() as folder, \
            limits.up("ann", "repo", folder=Path(folder)) as up, \
            limits.reserve(settings.WORKER_DEFAULTS, folder=Path(folder), now=NOW):
        up.waits_for_limit(NOW)
        return limits.facts(settings.WORKER_DEFAULTS, folder=Path(folder), now=NOW)


def _settings():
    worker = settings.Worker(settings.WORKER_DEFAULTS, {}, "settings.toml")
    values = {"enabled": True, "use": "announce", "protocol": "irc", "server": "", "port": 6697,
              "tls": True, "channel": "#room", "password_env": ""}
    chat = settings.Entry("main", values, {}, True, True, [], "repo.toml", "own.toml")
    found = settings.Settings("main", chats=[chat], worker=worker).to_data()
    return {**found, "lead": settings_command._lead(settings.Lead(errors=("wrong",)))}


LOOKS = {
    "overview": _overview, "status": _status, "who": _who, "sprint": _sprint,
    "show": lambda: showing.Listing([showing.Finished(
        "wq-00000001", ["Work"], "Do it.", None, 7, "ann", NOW)]).to_data(),
    "summary": lambda: summary.Summary("worker", [summary.Row("ann", 1)]).to_data(),
    "propose": lambda: {"proposals": [
        proposing.ProposalSummary(8, "An idea", "carl", False, "idea").to_data()]},
    "hold": lambda: {"holds": [holds.Hold(None, ("Work",), "Do it.", "bob", NOW).to_data()]},
    "worker": _worker, "settings": _settings,
    "check-setup": lambda: checking.to_data([checking.Check("git", "failed", "none", "get it")]),
    "prices": lambda: prices._read(prices.SHIPPED).to_data(date(2027, 1, 1)),
    "ledger": _ledger, "commands": catalog.describe,
}


def paths(data, path=""):
    """Return every field in `data`, as in `tasks[].claim.pr`."""
    if isinstance(data, list):
        return {found for item in data for found in paths(item, f"{path}[]")}
    if not isinstance(data, dict):
        return set()
    found = set()
    for key, value in data.items():
        here = f"{path}.{key}" if path else key
        found |= {here} | paths(value, here)
    return found


class DashboardTest(unittest.TestCase):
    def test_workq_gives_every_field_that_the_dashboard_reads(self):
        text = FIELDS.read_text(encoding="utf-8")
        fields = json.loads(text[text.index(" = {") + 3:])
        self.assertEqual(set(fields), set(LOOKS))
        for name, wanted in fields.items():
            with self.subTest(name):
                self.assertEqual(
                    sorted(set(wanted) - paths(LOOKS[name]())), [],
                    f"the dashboard reads these fields of `workq {name} --json`. Keep them, or "
                    "change workq/dashboard/hooks/looks.ts (views.tsx for the overview) and its tests/fields.ts with them")


if __name__ == "__main__":
    unittest.main()
