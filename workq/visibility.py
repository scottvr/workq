"""Show text that somebody else wrote, so that it cannot steer the terminal.

An escape sequence in the reason of a pause or a change request could clear the screen, change what
earlier lines say or set the window's title. In JSON that is printed such characters are written as
escapes, so that a program reads the same text. The records on `work-queue` keep it as it is.
"""
import json


def to_json(data, *, indent=2):
    """Return `data` as JSON to print, with each control or invisible character as an escape."""
    return escaped(json.dumps(data, indent=indent, ensure_ascii=False))


def escaped(text):
    """Return the JSON `text` with each control or invisible character in its strings as an escape.

    Outside its strings, JSON that `json.dumps` wrote has only printable characters and newlines.
    """
    return "".join(character if character.isprintable() or character == "\n"
                   else json.dumps(character)[1:-1]
                   for character in text)


def visible(text):
    """Return `text` with each control or invisible character written out, except line breaks and
    tabs."""
    return "".join(character if character.isprintable() or character in "\n\t"
                   else character.encode("unicode_escape").decode("ascii")
                   for character in str(text).replace("\r\n", "\n"))


def say(*parts, file=None, flush=False):
    """Print as `print` does, with everything made visible."""
    print(visible(" ".join(str(part) for part in parts)), file=file, flush=flush)
