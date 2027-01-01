"""Show text that somebody else wrote, so that it cannot steer the terminal.

An escape sequence in the reason of a pause or a change request could clear the screen, change what
earlier lines say or set the window's title. `--json` and the records keep the text as it is.
"""


def visible(text):
    """Return `text` with each control or invisible character written out, except line breaks and
    tabs."""
    return "".join(character if character.isprintable() or character in "\n\t"
                   else character.encode("unicode_escape").decode("ascii")
                   for character in str(text).replace("\r\n", "\n"))


def say(*parts, file=None, flush=False):
    """Print as `print` does, with everything made visible."""
    print(visible(" ".join(str(part) for part in parts)), file=file, flush=flush)
