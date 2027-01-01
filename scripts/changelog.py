"""Put the entries in `changelog/` into CHANGELOG.md under a version's heading.

Run it from anywhere as `python3 scripts/changelog.py VERSION`, which only shows the section it
would add. With `--write`, it adds the section and removes the entries. It needs no packages.
"""
import argparse
import datetime
import re
import sys
from pathlib import Path

ENTRIES = "changelog"
_NAME = re.compile(r"[A-Za-z0-9-]+\.md")
_VERSION = re.compile(r"\d+\.\d+\.\d+")
_FORM = ("an entry has, in this order, `What you have to do:` with `nothing` or a list, "
         "`What is new:` with a list, and `Claim format:` with `unchanged.` or what changed; "
         f"see {ENTRIES}/README.md")


class BadEntry(Exception):
    """A file in `changelog/` cannot be read as an entry, or there is nothing to release."""


def read_entry(text):
    """Return (what to do, what is new, claim format) of an entry, as lists of bullets and a line."""
    match = re.fullmatch(
        r"\s*What you have to do:[ \t]*(nothing\.?[ \t]*\n\s*|\n.*?)"
        r"^What is new:[ \t]*\n(.*?)"
        r"^Claim format:[ \t]*([^\n]+?)\s*", text, re.DOTALL | re.MULTILINE)
    if not match:
        raise BadEntry(_FORM)
    to_do, new, claim = match.groups()
    to_do = [] if to_do.startswith("nothing") else _bullets(to_do, "What you have to do:")
    return to_do, _bullets(new, "What is new:"), claim


def _bullets(text, under):
    """Return the list items under a label, each with the indented lines that belong to it."""
    items = []
    for line in text.split("\n"):
        if line.startswith("- "):
            items.append(line.rstrip())
        elif line.startswith((" ", "\t")) and line.strip() and items:
            items[-1] += "\n" + line.rstrip()
        elif line.strip():
            raise BadEntry(f"`{under}` has a line that is not part of a list: {line.strip()!r}")
    if not items:
        raise BadEntry(f"`{under}` has no list item; {_FORM}")
    return items


def read_entries(root):
    """Return the files in `changelog/` and what each says, in the order of their names."""
    folder = Path(root) / ENTRIES
    paths = sorted(path for path in folder.glob("*")
                   if path.name != "README.md" and not path.name.startswith("."))
    entries, problems = [], []
    for path in paths:
        where = f"{ENTRIES}/{path.name}"
        try:
            if not _NAME.fullmatch(path.name):
                raise BadEntry("name it after the task, such as wq-3f9a1c2e.md")
            entries.append((path, read_entry(path.read_text(encoding="utf-8"))))
        except (BadEntry, OSError, UnicodeDecodeError) as error:
            problems.append(f"{where}: {error}")
    if problems:
        raise BadEntry("\n".join(problems))
    return entries


def section(version, date, entries):
    """Return the version's part of CHANGELOG.md."""
    to_do = [item for _, entry in entries for item in entry[0]]
    new = [item for _, entry in entries for item in entry[1]]
    changed = [entry[2] for _, entry in entries if entry[2].rstrip(".") != "unchanged"]
    lines = [f"## {version}", "", f"Released on {date}.", ""]
    if to_do:
        lines += ["**What you have to do:**", "", *to_do, ""]
    lines += ["**What is new:**", "", *new, "",
              f"Claim format: {' '.join(changed) or 'unchanged.'}", ""]
    return "\n".join(lines) + "\n"


def release(root, version, date, *, write=False):
    """Return the new section. With `write`, add it to CHANGELOG.md and remove the entries."""
    if not _VERSION.fullmatch(version):
        raise BadEntry(f"not a version, such as 0.4.0: {version!r}")
    entries = read_entries(root)
    if not entries:
        raise BadEntry(f"there is nothing to release: {ENTRIES}/ has no entries")
    path = Path(root) / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8")
    if re.search(rf"(?m)^## {re.escape(version)}$", text):
        raise BadEntry(f"CHANGELOG.md has {version} already")
    added = section(version, date, entries)
    if write:
        # Above the newest released version, and so below what says where unreleased changes are.
        newest = re.search(r"(?m)^## \d", text)
        at = newest.start() if newest else len(text)
        path.write_text(text[:at] + added + text[at:], encoding="utf-8", newline="\n")
        for entry, _ in entries:
            entry.unlink()
    return added


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("version", metavar="VERSION", help="the version's number, such as 0.4.0")
    parser.add_argument("--date", default=datetime.date.today().isoformat(), metavar="DATE",
                        help="the day of the release, as YYYY-MM-DD (default: today)")
    parser.add_argument("--write", action="store_true",
                        help="change CHANGELOG.md and remove the entries")
    options = parser.parse_args(args)
    try:
        added = release(Path(__file__).resolve().parent.parent, options.version, options.date,
                        write=options.write)
    except (BadEntry, OSError) as error:
        print(f"changelog: {error}", file=sys.stderr)
        return 1
    print(added, end="")
    print(f"Added to CHANGELOG.md, and removed the entries from {ENTRIES}/." if options.write
          else "Nothing was changed. Run again with --write to do it.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
