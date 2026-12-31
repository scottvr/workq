"""A repo's standing orders, `.workq/templates/standing-orders.md` on the default branch.

They are shown to whoever claims or looks at a task, so that a rule need not be copied into every
task, where it would stay old when it changes.
"""
import posixpath
import re
from dataclasses import dataclass
from urllib.parse import unquote

from workq.claims import ORDERS as PATH
from workq.proposing import safe_body, safe_line

LIMIT = 40  # lines

# The target of an inline link or image, or of a reference definition.
_LINK = re.compile(r"\]\(\s*(<[^<>\n]*>|[^()\s]+)(?:\s+[\"'][^\n]*?[\"'])?\s*\)"
                   r"|^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*(<[^<>\n]*>|\S+)", re.MULTILINE)
_URL = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://\S+")
_EXTENSIONS = "c|cfg|cpp|css|go|h|html|ini|java|js|json|md|py|rb|rs|sh|sql|toml|ts|txt|yaml|yml"
# A word that names a file, by an extension that files often have, or a folder, by a final slash.
_PATH = re.compile(r"(?<![\w./<>*{}$~:-])((?:\.{0,2}[\w-][\w.-]*|\.[\w-]+)(?:/[\w.-]+)*"
                   rf"(?:\.(?:{_EXTENSIONS})(?![\w/<>*{{}}$-])|/(?![\w.<>*{{}}$-])))")
_SPAN = re.compile(r"(`+)(.+?)\1", re.DOTALL)


@dataclass(frozen=True)
class Orders:
    text: str  # safe to print, and cut if it was too long
    branch: str  # where they are from
    warnings: tuple = ()


def load(queue):
    """Return the Orders on the default branch, or None if there are none."""
    branch = queue.default_branch()
    commit = queue.fetch_branch(branch)
    text = queue.read_file(commit, PATH)
    if text is None or not text.strip():
        return None
    text = text.removeprefix("\ufeff")
    warnings = tuple(f"{PATH} names {safe_line(name)}, which {problem}"
                     for name, problem in _broken(queue, commit, branch, text))
    lines = safe_body(text.expandtabs(4)).rstrip("\n").split("\n")
    if len(lines) > LIMIT:
        lines = lines[:LIMIT] + [f"[cut after {LIMIT} of {len(lines)} lines; the rest is in {PATH} "
                                 f"on {branch}: git show origin/{branch}:{PATH}]"]
    return Orders("\n".join(lines), branch, warnings)


def _broken(queue, commit, branch, text):
    """Return each link or path that leads nowhere, with what is wrong with it."""
    # A link is relative to the file that holds it, as GitHub shows it. A path in the text is taken
    # from the root of the repo, as in `docs/TEST_CRITERIA.md`.
    wanted = {}
    for match in _LINK.finditer(_SPAN.sub(" ", text)):
        name = (match.group(1) or match.group(2)).strip("<>")
        target = unquote(re.split(r"[#?]", name)[0])
        if not target or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:|//", name):
            continue
        start = "" if target.startswith("/") else posixpath.dirname(PATH)
        wanted[name] = posixpath.join(start, target.lstrip("/"))
    # Paths, except those that are part of a link or an address.
    for match in _PATH.finditer(_URL.sub(" ", _LINK.sub("]", text))):
        wanted.setdefault(match.group(1), match.group(1))
    broken = []
    for name, path in wanted.items():
        path = posixpath.normpath(path)
        if path == ".." or path.startswith("../"):
            broken.append((name, "leads out of the repo"))
        elif path != "." and not queue.has_path(commit, path):
            broken.append((name, f"is not in the repo on {branch}"))
    return broken
