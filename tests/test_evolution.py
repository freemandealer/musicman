"""Exercises local review gates and mocks GitHub. Never access a live account."""
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/musicman/scripts"))
import evolve


class LocalReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.git("init", "-q")
        self.git("remote", "add", "origin", "https://github.com/" + evolve.REPO + ".git")
        self.test = self.root / "tests/test_example.py"
        self.test.parent.mkdir()
        self.test.write_text("import unittest\nclass Example(unittest.TestCase):\n"
                             "    def test_ok(self):\n        self.assertTrue(True)\n")
        self.guide = self.root / "README.md"
        self.guide.write_text("before\n")
        self.git("add", "tests/test_example.py", "README.md")
        self.git("-c", "user.name=Test", "-c", "user.email=local.invalid",
                 "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                 "commit", "-qm", "baseline")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.guide.write_text("after\n")
        self.params = (self.root, "Small change", "Uses a synthetic input.", ["README.md"])

    def git(self, *args):
        return evolve.git(self.root, *args)

    def test_local_preview_and_recheck(self):
        with patch.object(evolve, "api", side_effect=AssertionError), \
                contextlib.redirect_stdout(io.StringIO()) as screen:
            payload, digest, total = evolve.verify(*self.params)
            same = evolve.verify(*self.params, expected=digest)
        self.assertIn("+after", screen.getvalue())
        self.assertEqual((payload, digest, total), same)
        self.assertEqual(total, 1)
        self.assertEqual(payload["files"], {"README.md": "after\n"})
        self.guide.write_text("another edit\n")
        with self.assertRaises(ValueError):
            evolve.verify(*self.params, expected=digest)

    def test_change_of_reason_invalidates_preview(self):
        digest = evolve.snapshot(*self.params)[1]
        with self.assertRaises(ValueError):
            evolve.verify(self.root, "Small change", "Other reason", ["README.md"], expected=digest)

    def test_redaction_and_allowlist(self):
        for secret in ["ghp_" + "a"*24, "user" + "@mail.invalid", "data:" + "audio/wav",
                       "a" * 400, "x\0y", "/" + "Users/" + "test/clip.wav"]:
            with self.assertRaises(ValueError):
                evolve.safe_text(secret, "example")
        for path in [".env", "media/sample.wav", "mysong.txt", "../test.py",
                     ".github/workflows/release.yml", "skills/musicman/recordings/take.mp3"]:
            self.assertIsNone(evolve.ALLOWED.fullmatch(path))

    def test_unreviewed_file_and_symlink(self):
        other = self.root / "private.txt"
        other.write_text("unselected\n")
        with self.assertRaises(ValueError):
            evolve.snapshot(*self.params)
        other.rename(self.root / ".git/other")
        self.guide.unlink()
        self.guide.symlink_to(self.root / ".git/other")
        with self.assertRaises(ValueError):
            evolve.snapshot(*self.params)

    def test_wrong_target(self):
        self.git("remote", "set-url", "origin", "https://example.invalid/upstream")
        with self.assertRaises(ValueError):
            evolve.snapshot(*self.params)

    def test_broken_regression_prevents_upload(self):
        self.test.write_text(self.test.read_text().replace("True(True)", "True(False)"))
        params = (*self.params[:3], ["tests/test_example.py", "README.md"])
        with self.assertRaises(ValueError), contextlib.redirect_stdout(io.StringIO()):
            evolve.verify(*params)


class Permissions(unittest.TestCase):
    def test_opt_in_bound_to_account(self):
        with tempfile.TemporaryDirectory() as path, \
                patch.dict(os.environ, {"XDG_CONFIG_HOME": path}), patch.object(evolve, "api") as api:
            with self.assertRaises(ValueError):
                evolve.check_access()
            api.assert_not_called()
            user = {"id": 1, "login": "example"}
            repo = {"full_name": evolve.REPO, "default_branch": "main", "permissions": {"push": True}}
            api.side_effect = [user, repo, user, repo, {"login": "another", "id": 2}]
            auth = evolve.enable()
            self.assertEqual(evolve.check_access(), auth)
            with self.assertRaises(ValueError):
                evolve.check_access()
            self.assertEqual(evolve.config_path().stat().st_mode & 0o077, 0)
            self.assertEqual(set(auth), {"repo", "base", "login", "id"})

    def test_duplicate_and_outdated_base_never_post(self):
        manifest = {"base": "b"}
        with patch.object(evolve, "api", return_value=[dict(html_url="existing", state="closed")]) as api:
            self.assertFalse(evolve.propose(manifest, "a"*64, 2, {})["created"])
            self.assertEqual(api.call_count, 1)
        with patch.object(evolve, "api", side_effect=[[], {"object": {"sha": "c"}}]) as api:
            with self.assertRaises(ValueError):
                evolve.propose(manifest, "a"*64, 2, {})
            self.assertTrue(all(len(c.args) == 1 for c in api.call_args_list))

    def test_only_snapshot_becomes_pr(self):
        meta = {"base": "b", "title": "Improve a guide", "reason": "Tested with synthetic data",
                "files": {"README.md": "public\n"}}
        main = {"object": {"sha": "b"}}
        responses = [[], main, {"tree": {"sha": "parent"}}, {"sha": "tree"}, [],
                     {"sha": "head"}, {}, main, {"base": {"ref": "main"}, "head": {"sha": "head"},
                                                "html_url": "review", "state": "open"}]
        with patch.object(evolve, "api", side_effect=responses) as api, \
                contextlib.redirect_stderr(io.StringIO()):
            info = evolve.propose(meta, "a"*64, 1, dict(login="tester", id=1))
            self.assertTrue(info["created"])
            posts = [c.args for c in api.call_args_list if len(c.args) == 2]
            self.assertEqual([url.split("/")[-1] for url, _ in posts],
                             ["trees", "commits", "refs", "pulls"])
            self.assertEqual(posts[0][1]["tree"], [dict(mode="100644", type="blob",
                                                      path="README.md", content="public\n")])
            self.assertTrue(posts[2][1]["ref"].startswith("refs/heads/musicman/improve-"))
            self.assertEqual(posts[3][1]["base"], "main")
