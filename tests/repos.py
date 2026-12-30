"""Git repos for tests, made while starting `git` as rarely as possible.

Starting `git` takes most of the suite's time. A kind of repo that many tests start from is prepared
once in each process and copied, and a commit that only sets the scene is written in one command.
"""
import functools
import io
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

_WINDOWS = sys.platform == "win32"

# Background upkeep and flushing to disk are of no use to a repo that lasts a second.
# Git for Windows may be set to give files CRLF line endings: a test that is about that says so.
_SETTINGS = ("gc.auto=0", "maintenance.auto=false", "receive.autoGC=false", "core.fsync=none",
             "core.autocrlf=false")


def _skip_wrapper():
    """Make `git` start the real program, for the tests and for the code they test.

    On a Mac, `git` on the PATH is a wrapper that looks for the installed tools each time, which
    takes longer than most of the commands. On Windows it is usually one that starts the real one.
    Git says where its own programs are.
    """
    programs = subprocess.run(["git", "--exec-path"], check=True, capture_output=True,
                              text=True).stdout.strip()
    name = {"darwin": "git", "win32": "git.exe"}.get(sys.platform)
    if name and os.access(os.path.join(programs, name), os.X_OK):
        os.environ["PATH"] = os.path.normpath(programs) + os.pathsep + os.environ["PATH"]


_skip_wrapper()


def git(directory, *args):
    return subprocess.run(["git", "-C", str(directory), *args], check=True,
                          capture_output=True, encoding="utf-8").stdout.strip()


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


class _Prepared:
    def __init__(self, name):
        self.name = name


@functools.cache
def _prepared(prepare):
    shared = os.environ.get("WORKQ_PREPARED_DIR")
    if not shared:
        directory = tempfile.TemporaryDirectory(prefix="workq-prepared-")
        prepare(Path(directory.name))
        return directory  # it is removed when the process ends
    owner = getattr(prepare, "__self__", None)
    name = owner.__qualname__ if owner is not None else prepare.__qualname__
    label = f"{prepare.__module__}.{name}.{prepare.__name__}".replace(".", "_")
    target = Path(shared) / label
    lock = Path(shared) / (label + ".lock")
    deadline = time.monotonic() + 120
    while not target.exists():
        try:
            lock.mkdir()
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"waited more than two minutes for the lock {lock}")
            time.sleep(0.05)
    else:
        return _Prepared(target)
    try:
        if not target.exists():
            building = Path(tempfile.mkdtemp(prefix=label + "-", dir=shared))
            try:
                prepare(building)
                os.rename(building, target)
            except BaseException:
                shutil.rmtree(building, ignore_errors=True)
                raise
    finally:
        shutil.rmtree(lock, ignore_errors=True)
    return _Prepared(target)


def copy_prepared(prepare, root):
    """Fill `root` with a copy of what `prepare(directory)` makes, calling that only once.

    Clones in it get the remotes beside them in the copy.
    """
    original = os.fspath(_prepared(prepare).name)
    shutil.copytree(original, root, symlinks=True, dirs_exist_ok=True)
    for config in Path(root).glob("*/.git/config"):
        text = config.read_text(encoding="utf-8")
        # Git on Windows writes the path with each backslash doubled, and reads one with slashes.
        text, count = re.subn(r"(?m)^(\s*url = ).*(?:/|\\\\)",
                              lambda found: f"{found[1]}{Path(root).as_posix()}/", text)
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
    path.write_text(source, encoding="utf-8", newline="\n")
    if not _WINDOWS:  # where a file that cannot be written cannot be deleted either
        path.chmod(0o555)  # writing through a link to it would change it for every test
    return directory, path


@functools.cache
def _launcher():
    """Return the program that pip puts in front of a script to make an .exe of it.

    Python brings pip along for new virtual environments.
    """
    import ensurepip  # some Linux packages of Python lack it
    [wheel] = (Path(ensurepip.__file__).parent / "_bundled").glob("pip-*.whl")
    name = "t64-arm.exe" if platform.machine() == "ARM64" else "t64.exe"
    with zipfile.ZipFile(wheel) as pip:
        return pip.read(f"pip/_vendor/distlib/{name}")


@functools.cache
def _program(source):
    """Make an .exe of a Python script. It runs the script that is in a ZIP file at its end."""
    start, _, rest = source.partition("\n")
    script = io.BytesIO()
    with zipfile.ZipFile(script, "w") as file:
        # The script finds the files beside it by its own path, not by one inside the ZIP file.
        file.writestr("__main__.py", f"import sys; __file__ = sys.argv[0]\n{rest}")
    directory = tempfile.TemporaryDirectory(prefix="workq-program-")
    path = Path(directory.name, "program.exe")
    path.write_bytes(_launcher() + f"{start}\n".encode() + script.getvalue())
    return directory, path


def link_script(path, source):
    """Put an executable script at `path`, as a link to the one copy this process makes of it.

    A Mac checks each new program when it is first run, which takes half a second. To change the
    script, call this again. On Windows only Git can run it, as a hook: see `link_program`.
    """
    _link(path, _script(source)[1])


def link_program(path, source):
    """Put a Python script, such as a stand-in for `gh`, where any program can run it as `path`.

    Windows starts only an .exe by its bare name, and pays no attention to a `#!` line.
    """
    if _WINDOWS:
        _link(path.with_suffix(".exe"), _program(source)[1])
    else:
        link_script(path, source)


def _link(path, target):
    path.unlink(missing_ok=True)
    if _WINDOWS:
        os.link(target, path)  # a symbolic link needs a right that few users have
    else:
        path.symlink_to(target)
