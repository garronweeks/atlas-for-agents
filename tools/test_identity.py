"""Synthetic cases for the local hooks and CI. No publication or user data."""
import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("guard", Path(__file__).with_name("check_identity.py"))
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
GOOD = b"1234+sample@users.noreply.github.com"
BAD = b"sample@example.invalid"


def record(author=GOOD, committer=GOOD, message=b"Test"):
    return b"\0".join((author, committer, message, b""))


class TestIdentity(unittest.TestCase):
    def check(self, data):
        with patch.object(guard, "git", side_effect=[b"false", b"commit", b"commit", data]):
            return guard.check_history(["HEAD"])

    def test_noreply(self):
        self.assertTrue(self.check(record() + record(committer=b"noreply@github.com")))
        self.assertTrue(guard.identity(b"Bot <123+bot[bot]@users.noreply.github.com> 0 +0000"))

    def test_old_author_or_committer(self):
        for item in (record(author=BAD), record(committer=BAD), record(author=GOOD + b".invalid")):
            self.assertFalse(self.check(record() + item))

    def test_trailers(self):
        for key in (b"Co-authored-by", b"Signed-off-by"):
            prefix = b"Change\n\n" + key + b": Sample <"
            self.assertTrue(self.check(record(message=prefix + GOOD + b">")))
            self.assertFalse(self.check(record(message=prefix + BAD + b">")))

    def test_tagger(self):
        with patch.object(guard, "git", side_effect=[b"false", b"tag", b"tagger Sample <" + BAD + b">"]):
            self.assertFalse(guard.check_history(["HEAD"]))

    def test_incomplete_history(self):
        with patch.object(guard, "git", return_value=b"true"), self.assertRaises(ValueError):
            guard.check_history(["HEAD"])
        with self.assertRaises(ValueError):
            self.check(b"")

    def test_multi_ref_input(self):
        refs = [b"src " + c * 40 + b" dst " + b"0" * 40 for c in (b"a", b"0", b"b")]
        self.assertEqual(list(guard.pushed_tips(refs)), ["a" * 40, "b" * 40])
        with self.assertRaises(ValueError):
            list(guard.pushed_tips([b"src --all dst x"]))

    def test_failures_do_not_print_addresses(self):
        with patch.object(guard, "git", side_effect=subprocess.CalledProcessError(1, "git")):
            with patch("sys.argv", ["check_identity.py"]), patch("sys.stderr.write") as write:
                self.assertEqual(guard.main(), 2)
                self.assertNotIn("@", str(write.call_args_list))


if __name__ == "__main__":
    unittest.main()
