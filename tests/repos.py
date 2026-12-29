"""Git repos for tests, made while starting `git` as rarely as possible.

Starting `git` takes most of the suite's time. A kind of repo that many tests start from is prepared
once in each process and copied, and a commit that only sets the scene is written in one command.
"""
import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Background upkeep and flushing to disk are of no use to a repo that lasts a second.
_SETTINGS = ("gc.auto=0", "maintenance.auto=false", "receive.autoGC=false", "core.fsync=none")


def _skip_wrapper():
    """Make `git` start the real program, for the tests and for the code they test.

    On a Mac, `git` on the PATH is a wrapper that looks for the installed tools each time, which
    takes longer than most of the commands. Git says where its own programs are.
    """
    programs = subprocess.run(["git", "--exec-path"], check=True, capture_output=True,
                              text=True).stdout.strip()
    if sys.platform == "darwin" and os.access(os.path.join(programs, "git"), os.X_OK):
        os.environ["PATH"] = programs + os.pathsep + os.environ["PATH"]


_skip_wrapper()


def git(directory, *args):
    return subprocess.run(["git", "-C", str(directory), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def init_bare(path, *options):
    # An empty template leaves out Git's sample hooks, which would be copied for every test.
    subprocess.run(["git", "init", "--quiet", "--bare", "--template=", *options, str(path)],
                   check=True)
    _configure(path)


def clone(remote, path):
    """Clone `remote`, with an identity named after the clone and a commit of its own detached."""
    subprocess.run(["git", "clone", "--quiet", "--template=", str(remote), str(path)], check=True,
                   capture_output=True)
    _configure(path / ".git", f"user.name={path.name}", f"user.email={path.name}@example.invalid")
    git(path, "commit", "--quiet", "--allow-empty", "-m", "Start")
    git(path, "checkout", "--quiet", "--detach")


def _configure(git_dir, *settings):
    with open(git_dir / "config", "a", encoding="utf-8") as config:
        for setting in (*_SETTINGS, *settings):
            name, value = setting.split("=")
            section, key = name.split(".")
            config.write(f"[{section}]\n\t{key} = {value}\n")


@functools.cache
def _prepared(prepare):
    directory = tempfile.TemporaryDirectory(prefix="workq-prepared-")
    prepare(Path(directory.name))
    return directory  # it is removed when the process ends


def copy_prepared(prepare, root):
    """Fill `root` with a copy of what `prepare(directory)` makes, calling that only once.

    Clones in it get the remotes beside them in the copy.
    """
    original = _prepared(prepare).name
    shutil.copytree(original, root, symlinks=True, dirs_exist_ok=True)
    for config in Path(root).glob("*/.git/config"):
        text = config.read_text(encoding="utf-8")
        text, count = re.subn(r"(?m)^(\s*url = ).*/", lambda found: f"{found[1]}{root}/", text)
        if count != 1:
            raise ValueError(f"{config} has {count} remotes, not 1")
        config.write_text(text, encoding="utf-8")


def commit_file(remote, branch, path, content):
    """Commit one file straight to a branch of a bare repo, starting the branch if it is new.

    The file is deleted if `content` is None.
    It stands for somebody else's push: no clone has the commit until it fetches, and no hook runs.
    Returns the commit.
    """
    ref = f"refs/heads/{branch}"
    # Were the branch packed instead, Git would refuse to replace it with an unrelated commit.
    parent = f"from {ref}^0\n" if (Path(remote) / ref).exists() else ""
    message = f"Edit {path}".encode()
    if content is None:
        change = f"D {path}\n".encode()
    else:
        data = content.encode()
        change = f"M 100644 inline {path}\ndata {len(data)}\n".encode() + data + b"\n"
    stream = b"".join((
        f"commit {ref}\nmark :1\n".encode(),
        f"committer test <test@example.invalid> {int(time.time())} +0000\n".encode(),
        f"data {len(message)}\n".encode(), message, b"\n", parent.encode(),
        change, b"get-mark :1\n"))
    return subprocess.run(["git", "-C", str(remote), "fast-import", "--quiet"], input=stream,
                          check=True, capture_output=True).stdout.decode().strip()


@functools.cache
def _script(source):
    directory = tempfile.TemporaryDirectory(prefix="workq-script-")
    path = Path(directory.name, "script")
    path.write_text(source, encoding="utf-8")
    path.chmod(0o555)  # writing through a link to it would change it for every test
    return directory, path


def link_script(path, source):
    """Put an executable script at `path`, as a link to the one copy this process makes of it.

    A Mac checks each new program when it is first run, which takes half a second. To change the
    script, call this again.
    """
    path.unlink(missing_ok=True)
    path.symlink_to(_script(source)[1])
