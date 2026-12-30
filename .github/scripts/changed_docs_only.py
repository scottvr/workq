#!/usr/bin/env python3
"""Print true when the diff between two commits changes only Markdown files, else false."""
import subprocess
import sys

MARKDOWN_SUFFIXES = (".md", ".markdown")


def docs_only(base, head):
    """Return True only when the branch from `base` to `head` touched only Markdown files.

    Three dots compare from the merge base, so code merged into `base` after the branch started is
    not counted as part of the pull request's change.
    """
    if not base or not head:
        return False
    try:
        result = subprocess.run(
            ["git", "diff", "--no-renames", "--name-only", "-z", f"{base}...{head}"],
            check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    paths = [path for path in result.stdout.split("\0") if path]
    return bool(paths) and all(path.lower().endswith(MARKDOWN_SUFFIXES) for path in paths)


def main(argv):
    print("true" if len(argv) == 2 and docs_only(argv[0], argv[1]) else "false")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
