"""`workq check-setup`, against a local remote and stand-ins for `git` and `gh`."""
import json
import os
import shutil
import sys
import unittest
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from workq import checking

FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
state = json.loads((here / "gh-state.json").read_text())
args = sys.argv[1:]
if args[:1] == ["--version"]:
    if state.get("version_error"):
        sys.exit(state["version_error"])
    print(state.get("version", "gh version 2.104.0 (2026-11-16)"))
elif args[:2] == ["api", "user"]:
    if state.get("network"):
        sys.exit("error connecting to api.github.com: Could not resolve host: api.github.com")
    if state.get("user_error"):
        sys.exit(state["user_error"])
    if not state.get("logged_in", True):
        sys.exit("To get started with GitHub CLI, please run: gh auth login")
    print(json.dumps({{"login": state.get("login_name", "alice")}}))
elif args[:1] == ["api"] and len(args) > 1 and args[1].startswith("repos/"):
    if state.get("network"):
        sys.exit("error connecting to api.github.com: Could not resolve host: api.github.com")
    if state.get("access_error"):
        sys.exit(state["access_error"])
    print(json.dumps({{"full_name": "lead/project",
                       "html_url": "https://github.com/lead/project",
                       "permissions": {{"push": state.get("push", True)}}}}))
else:
    sys.exit("unexpected gh call: " + repr(args))
"""

FAKE_GIT = f"""#!{sys.executable} -IS
import json, os, subprocess, sys
REAL = __REAL__
LOG = __LOG__
OLD_VERSION = __OLD_VERSION__
LS_REMOTE_ERROR = __LS_REMOTE_ERROR__
PUSH_CODE = __PUSH_CODE__
PUSH_ERROR = __PUSH_ERROR__
args = sys.argv[1:]
if args == ["--version"] and OLD_VERSION:
    print("git version 2.28.0")
    sys.exit(0)
if "ls-remote" in args:
    if LS_REMOTE_ERROR:
        sys.stderr.write(LS_REMOTE_ERROR + "\\n")
        sys.exit(128)
    print("0123456789abcdef0123456789abcdef01234567\\tHEAD")
    sys.exit(0)
if "push" in args:
    with open(LOG, "a", encoding="utf-8", newline="\\n") as log:
        log.write(json.dumps({{
            "args": args,
            "prompt": os.environ.get("GIT_TERMINAL_PROMPT"),
            "ssh": os.environ.get("GIT_SSH_COMMAND", ""),
        }}) + "\\n")
    if PUSH_ERROR:
        sys.stderr.write(PUSH_ERROR + "\\n")
    sys.exit(PUSH_CODE)
sys.exit(subprocess.run([REAL, *args]).returncode)
"""

NAMES = ["git", "git-identity", "python", "gh", "gh-login", "git-credentials",
         "write-access", "workq-repo"]


class CheckSetupTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        self.home = self.root / "home"
        self.home.mkdir()
        home = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        home.start()
        self.addCleanup(home.stop)
        self.real_git = shutil.which("git")
        link_program(self.bin / "gh", FAKE_GH)
        self.gh_state()

    def gh_state(self, **changes):
        state = {"logged_in": True, "login_name": "alice", "push": True}
        state.update(changes)
        (self.bin / "gh-state.json").write_text(json.dumps(state))

    def fake_git(self, name, *, old_version=False, ls_remote_error="", push_code=0,
                 push_error=""):
        directory = self.root / name
        directory.mkdir()
        log = directory / "calls.jsonl"
        source = (FAKE_GIT
                  .replace("__REAL__", repr(self.real_git))
                  .replace("__LOG__", repr(str(log)))
                  .replace("__OLD_VERSION__", repr(old_version))
                  .replace("__LS_REMOTE_ERROR__", repr(ls_remote_error))
                  .replace("__PUSH_CODE__", repr(push_code))
                  .replace("__PUSH_ERROR__", repr(push_error)))
        link_program(directory / "git", source)
        return directory, log

    def run_setup(self, *options, env=None, cwd=None):
        before = dict(os.environ)
        if env is not None:
            os.environ.update(env)
        try:
            if cwd is not None:
                os.chdir(cwd)
            return self.workq("check-setup", *options)
        finally:
            os.environ.clear()
            os.environ.update(before)
            if cwd is not None:
                os.chdir(self.root)

    def checks(self, *options, **kwargs):
        code, out, err = self.run_setup("--json", *options, **kwargs)
        self.assertEqual(err, "")
        return code, {item["name"]: item for item in json.loads(out)["checks"]}

    def assert_only(self, checks, expected):
        self.assertEqual(list(checks), NAMES)
        for name in NAMES:
            status = expected.get(name, "ok")
            self.assertEqual(checks[name]["status"], status, (name, checks[name]))

    def test_all_checks_pass_and_json_has_the_same_facts(self):
        code, out, err = self.run_setup()
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(len(lines), len(NAMES))
        self.assertTrue(all(line.startswith("ok   ") for line in lines), lines)
        self.assertEqual([line.split(":")[0].split()[1] for line in lines], NAMES)
        self.assertNotIn("alice@example.invalid", out)
        code, out, err = self.run_setup("--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertTrue(data["ok"])
        checks = data["checks"]
        self.assertEqual([item["name"] for item in checks], NAMES)
        for item in checks:
            self.assertEqual((item["status"], item["fix"]), ("ok", None))
            self.assertIn(item["detail"], line_for(lines, item["name"]))
        self.assertNotIn("alice@example.invalid", json.dumps(data))

    def test_git_missing_fails_and_skips_what_depends_on_it(self):
        code, checks = self.checks(env={"PATH": str(self.bin)})
        self.assertEqual(code, 1)
        self.assert_only(checks, {"git": "failed", "git-identity": "skipped",
                                  "git-credentials": "skipped", "write-access": "skipped",
                                  "workq-repo": "skipped"})
        self.assertEqual(checks["git"]["fix"], checking.GIT_FIX)
        self.assertIn("cannot check: git is not usable", checks["git-identity"]["detail"])

    def test_an_old_git_fails_and_skips_what_depends_on_it(self):
        old, _ = self.fake_git("old-git", old_version=True)
        code, checks = self.checks(env={"PATH": f"{old}{os.pathsep}{self.bin}"})
        self.assertEqual(code, 1)
        self.assert_only(checks, {"git": "failed", "git-identity": "skipped",
                                  "git-credentials": "skipped", "write-access": "skipped",
                                  "workq-repo": "skipped"})
        self.assertIn("older than 2.29", checks["git"]["detail"])
        self.assertEqual(checks["git"]["fix"], checking.GIT_FIX)

    def test_missing_git_identity_fails_by_itself(self):
        git(self.repo, "config", "--local", "--unset", "user.name")
        git(self.repo, "config", "--local", "--unset", "user.email")
        code, checks = self.checks()
        self.assertEqual(code, 1)
        self.assert_only(checks, {"git-identity": "failed"})
        self.assertIn("user.name and user.email are not set", checks["git-identity"]["detail"])
        self.assertIn("git config --global user.name", checks["git-identity"]["fix"])
        self.assertIn("git config --global user.email", checks["git-identity"]["fix"])

    def test_old_python_fails_by_itself(self):
        with mock.patch.object(checking, "_python_version", return_value=((3, 10, 4), "3.10.4")):
            code, checks = self.checks()
        self.assertEqual(code, 1)
        self.assert_only(checks, {"python": "failed"})
        self.assertIn("older than 3.11", checks["python"]["detail"])
        self.assertEqual(checks["python"]["fix"], checking.PYTHON_FIX)

    def test_missing_gh_fails_and_skips_what_depends_on_it(self):
        only_git, _ = self.fake_git("only-git")
        code, checks = self.checks(env={"PATH": str(only_git)})
        self.assertEqual(code, 1)
        self.assert_only(checks, {"gh": "failed", "gh-login": "skipped",
                                  "write-access": "skipped"})
        self.assertEqual(checks["gh"]["fix"], checking.GH_FIX)
        self.assertIn("cannot check: gh is not installed", checks["gh-login"]["detail"])

    def test_missing_gh_login_fails_and_skips_what_depends_on_it(self):
        self.gh_state(logged_in=False)
        code, checks = self.checks()
        self.assertEqual(code, 1)
        self.assert_only(checks, {"gh-login": "failed", "write-access": "skipped"})
        self.assertIn("not logged in", checks["gh-login"]["detail"])
        self.assertEqual(checks["gh-login"]["fix"], checking.LOGIN_FIX)

    def test_missing_write_access_fails_by_itself(self):
        self.gh_state(push=False)
        code, checks = self.checks()
        self.assertEqual(code, 1)
        self.assert_only(checks, {"write-access": "failed"})
        self.assertIn("does not have write access to lead/project", checks["write-access"]["detail"])
        self.assertIn("accept the invitation", checks["write-access"]["fix"])

    def test_a_repo_not_set_up_for_workq_fails_by_itself(self):
        git(self.remote, "update-ref", "-d", "refs/heads/work-queue")
        code, checks = self.checks()
        self.assertEqual(code, 1)
        self.assert_only(checks, {"workq-repo": "failed"})
        self.assertIn("no work-queue branch", checks["workq-repo"]["detail"])
        self.assertEqual(checks["workq-repo"]["fix"], checking.REPO_FIX)

    def test_everything_missing_at_once_reports_every_check(self):
        empty = self.root / "empty-path"
        empty.mkdir()
        with mock.patch.object(checking, "_python_version", return_value=((3, 10, 4), "3.10.4")):
            code, out, err = self.run_setup(env={"PATH": str(empty)})
        self.assertEqual((code, err), (1, ""))
        lines = out.splitlines()
        self.assertEqual(len(lines), len(NAMES))
        self.assertIn("FAIL git:", out)
        self.assertIn("skip git-identity:", out)
        self.assertIn("FAIL python:", out)
        self.assertIn("FAIL gh:", out)
        self.assertIn("skip gh-login:", out)
        self.assertIn("skip git-credentials:", out)
        self.assertIn("skip write-access:", out)
        self.assertIn("skip workq-repo:", out)
        for fix in (checking.GIT_FIX, checking.PYTHON_FIX, checking.GH_FIX):
            self.assertIn(fix, out)

    def test_no_network_is_reported_without_stopping_the_other_checks(self):
        self.gh_state(network=True)
        net, _ = self.fake_git(
            "no-network-git",
            ls_remote_error="fatal: unable to access 'https://github.com/lead/project.git/': "
                            "Could not resolve host: github.com")
        code, checks = self.checks(env={"PATH": f"{net}{os.pathsep}{self.bin}"})
        self.assertEqual(code, 1)
        self.assert_only(checks, {"gh-login": "failed", "git-credentials": "failed",
                                  "write-access": "skipped", "workq-repo": "failed"})
        self.assertIn("cannot reach GitHub", checks["gh-login"]["detail"])
        self.assertEqual(checks["gh-login"]["fix"], checking.NETWORK_FIX)
        self.assertIn("cannot reach origin", checks["git-credentials"]["detail"])
        self.assertEqual(checks["git-credentials"]["fix"], checking.NETWORK_FIX)
        self.assertIn("cannot reach origin", checks["workq-repo"]["detail"])
        self.assertEqual(checks["workq-repo"]["fix"], checking.NETWORK_FIX)

    def test_ssh_remote_can_push_without_gh_credential_helper(self):
        git(self.repo, "remote", "set-url", "origin", "git@github.com:lead/project.git")
        standin, log = self.fake_git("ssh-git")
        code, checks = self.checks(env={"PATH": f"{standin}{os.pathsep}{self.bin}"})
        self.assertEqual(code, 0)
        self.assert_only(checks, {})
        self.assertEqual(checks["git-credentials"]["detail"], "Git can push to origin")
        [call] = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertIn("--dry-run", call["args"])
        self.assertIn("origin", call["args"])
        self.assertTrue(any(":refs/heads/workq-check-setup-" in arg
                            for arg in call["args"]), call["args"])
        self.assertEqual(call["prompt"], "0")
        self.assertIn("BatchMode=yes", call["ssh"])

    def test_another_credential_helper_passes_for_https(self):
        git(self.repo, "remote", "set-url", "origin", "https://github.com/lead/project.git")
        git(self.repo, "config", "--local", "credential.https://github.com.helper", "store")
        standin, log = self.fake_git("https-git")
        code, checks = self.checks(env={"PATH": f"{standin}{os.pathsep}{self.bin}"})
        self.assertEqual(code, 0)
        self.assert_only(checks, {})
        self.assertEqual(checks["git-credentials"]["detail"], "Git can push to origin")
        self.assertTrue(log.exists())

    def test_a_refused_https_push_suggests_gh_auth_setup_git(self):
        git(self.repo, "remote", "set-url", "origin", "https://github.com/lead/project.git")
        standin, _ = self.fake_git(
            "refused-https", push_code=1,
            push_error="remote: Permission to lead/project.git denied to alice.")
        code, checks = self.checks(env={"PATH": f"{standin}{os.pathsep}{self.bin}"})
        self.assertEqual(code, 1)
        self.assert_only(checks, {"git-credentials": "failed"})
        self.assertIn("denied to alice", checks["git-credentials"]["detail"])
        self.assertEqual(checks["git-credentials"]["fix"], checking.CREDENTIALS_FIX)

    def test_git_without_a_login_is_not_taken_for_a_network_problem(self):
        git(self.repo, "remote", "set-url", "origin", "https://github.com/lead/project.git")
        words = ("fatal: could not read Username for 'https://github.com': "
                 "terminal prompts disabled")
        for name, failure in (("no-login-push", {"push_code": 128, "push_error": words}),
                              ("no-login-read", {"ls_remote_error": words})):
            with self.subTest(name):
                standin, _ = self.fake_git(name, **failure)
                code, checks = self.checks(env={"PATH": f"{standin}{os.pathsep}{self.bin}"})
                self.assertEqual(code, 1)
                self.assertEqual(checks["git-credentials"]["status"], "failed")
                self.assertEqual(checks["git-credentials"]["fix"], checking.CREDENTIALS_FIX)

    def test_a_refused_ssh_push_does_not_suggest_gh_auth_setup_git(self):
        git(self.repo, "remote", "set-url", "origin", "git@github.com:lead/project.git")
        standin, _ = self.fake_git(
            "refused-ssh", push_code=1, push_error="Permission denied (publickey).")
        code, checks = self.checks(env={"PATH": f"{standin}{os.pathsep}{self.bin}"})
        self.assertEqual(code, 1)
        self.assert_only(checks, {"git-credentials": "failed"})
        self.assertIn("Permission denied", checks["git-credentials"]["detail"])
        self.assertEqual(checks["git-credentials"]["fix"], checking.PUSH_FIX)
        self.assertNotIn("gh auth setup-git", checks["git-credentials"]["fix"])

    def test_a_token_in_an_error_is_never_printed(self):
        token = "gho_abcdefghijklmnopqrstuvwxyz12345"
        self.gh_state(user_error=f"HTTP 500: bad token {token}")
        code, out, err = self.run_setup()
        self.assertEqual((code, err), (1, ""))
        self.assertNotIn(token, out)
        self.assertIn("[redacted]", out)

    def test_check_setup_changes_nothing(self):
        before = (
            git(self.repo, "for-each-ref"),
            git(self.repo, "status", "--porcelain=v2", "--branch"),
            git(self.repo, "config", "--local", "--list"),
            git(self.remote, "for-each-ref"),
        )
        code, out, err = self.run_setup()
        self.assertEqual((code, err), (0, ""))
        after = (
            git(self.repo, "for-each-ref"),
            git(self.repo, "status", "--porcelain=v2", "--branch"),
            git(self.repo, "config", "--local", "--list"),
            git(self.remote, "for-each-ref"),
        )
        self.assertEqual(after, before)


def line_for(lines, name):
    return next(line for line in lines if f" {name}:" in line)


if __name__ == "__main__":
    unittest.main()
