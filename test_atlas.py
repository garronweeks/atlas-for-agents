"""Black-box tests. Each run uses isolated, fictional workspaces under .test-work/."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest

HERE = Path(__file__).resolve().parent
WORK = HERE / ".test-work"
WORK.mkdir(exist_ok=True)


def config(name="catalog", owner="Example team", purpose="Index products", inspect=True):
    return (f'[[project]]\nname = "{name}"\nowner = "{owner}"\n'
            f'purpose = "{purpose}"\ninspect = {str(inspect).lower()}\n')


class AtlasCLI(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=WORK))
        self.project = self.root / "catalog"
        (self.project / ".git").mkdir(parents=True)
        self.registry = self.root / ".atlas.toml"
        self.registry.write_text(config(), encoding="utf-8")

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, "-IB", str(HERE / "atlas.py"), *args],
                                cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(str(self.root), result.stdout + result.stderr)
        self.assertNotIn("private-canary", result.stdout + result.stderr)
        if code == 2:
            self.assertTrue(result.stderr)
            self.assertEqual(result.stdout, "")
        return result.stdout.strip()

    def rows(self, *flags, code=0):
        return json.loads(self.cli("check", self.root, "--json", *flags, code=code))["projects"]

    def prepare(self, file="AGENTS.md"):
        value = self.cli("baseline", self.root, "catalog")
        self.assertRegex(value, "^[0-9a-f]{64}$")
        self.registry.write_text(config() + f'baseline = "{value}"\n', encoding="utf-8")
        block = self.cli("header", self.root, "catalog")
        (self.project / file).write_bytes(("User notes\n" + block + "\n").replace("\n", "\r\n").encode())
        return block

    def test_demo_never_needs_workspace(self):
        self.registry.write_bytes(b"\xff")
        demo = json.loads(self.cli("check", "--demo", "--json"))["projects"]
        self.assertEqual({r["name"]: r["issues"] for r in demo}, {
            "catalog": ["scope changed"], "storefront": [], "orders-api": ["missing header"]})
        self.cli("check", "--demo", "--strict", code=1)
        self.cli("check", self.root, "--demo", code=2)
        self.cli("check", code=2)

    def test_discover_is_shallow_and_read_only(self):
        (self.root / "api").mkdir()
        (self.root / "api" / ".git").write_text("private-canary")
        (self.root / "parent" / "nested" / ".git").mkdir(parents=True)
        (self.root / ".hidden" / ".git").mkdir(parents=True)
        before = self.registry.read_bytes()
        data = tomllib.loads(self.cli("discover", self.root))
        self.assertEqual([p["name"] for p in data["project"]], ["api", "catalog"])
        self.assertTrue(all(p["inspect"] is False for p in data["project"]))
        self.assertEqual(self.registry.read_bytes(), before)

    def test_inventory_blocks_without_strict(self):
        self.registry.write_text(config("other"))
        self.assertEqual([r["status"] for r in self.rows(code=1)], ["unregistered", "missing"])

    def test_disabled_is_membership_only(self):
        self.registry.write_text(config().split("inspect")[0])
        (self.project / "AGENTS.md").write_bytes(b"\xff")
        (self.project / "README.md").mkdir()
        self.assertEqual(self.rows("--strict")[0]["status"], "skipped")
        for cmd in ("header", "baseline"):
            self.cli(cmd, self.root, "catalog", code=2)

    def test_map_lists_relationships_without_exporting_them_in_headers(self):
        self.registry.write_text(config() + 'related = ["billing"]\n' + config("billing"))
        self.assertIn("Related: billing", self.cli("map", self.root))
        self.assertNotIn("billing", self.cli("header", self.root, "catalog"))

    def test_header_variants(self):
        block = self.prepare("GEMINI.md")
        peer = self.project / "CLAUDE.md"
        peer.write_text("See GEMINI.md")
        self.assertEqual(self.rows("--strict")[0]["status"], "ok")
        peer.write_text(block)
        self.assertIn("duplicate header", self.rows()[0]["issues"])
        peer.write_text("<!-- atlas:start -->")
        self.assertIn("malformed header", self.rows()[0]["issues"])
        peer.write_text("See GEMINI.md")
        self.registry.write_text(self.registry.read_text().replace("Example team", "Other team"))
        self.assertEqual(self.rows("--strict", code=1)[0]["issues"], ["stale header"])

    def test_warnings_and_scope(self):
        self.assertEqual(set(self.rows()[0]["issues"]), {"missing baseline", "missing header"})
        self.prepare()
        for name in ("build", "dist", "node_modules", ".cache"):
            (self.project / name).mkdir()
        self.assertEqual(self.rows("--strict")[0]["status"], "ok")
        readme = self.project / "README.md"
        readme.write_text("private-canary")
        self.assertEqual(self.rows()[0]["issues"], ["scope changed"])
        self.prepare()
        readme.write_text("Updated purpose")
        self.assertEqual(self.rows("--strict", code=1)[0]["issues"], ["scope changed"])
        self.prepare()
        (self.project / "exports").mkdir()
        self.assertEqual(self.rows()[0]["issues"], ["scope changed"])

    def test_invalid_registry_fails_without_echo(self):
        for bad in ("private-canary", config("../escape"), config("a/b"), config() * 2,
                    config() + 'related = ["ghost"]', config() + 'baseline = "oops"',
                    config().replace("true", '"false"'), config() + "typo = 1",
                    config().replace("Example team", "a\\nb")):
            with self.subTest(bad=bad):
                self.registry.write_text(bad)
                self.cli("check", self.root, code=2)

    def test_size_limit(self):
        (self.project / "README.md").write_bytes(b"x" * (1024 * 1024 + 1))
        self.cli("check", self.root, code=2)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "Needs POSIX named pipes")
    def test_non_regular_input(self):
        os.mkfifo(self.project / "AGENTS.md")
        self.cli("check", self.root, code=2)

    @unittest.skipIf(os.name == "nt", "Creating links may require elevated privileges")
    def test_links_are_not_followed(self):
        (self.root / "alias").symlink_to(self.project, target_is_directory=True)
        self.assertNotIn("alias", self.cli("discover", self.root))
        (self.project / "README.md").symlink_to(self.registry)
        self.cli("check", self.root, code=2)
        other = self.root / "other"
        other.mkdir()
        (other / ".atlas.toml").symlink_to(self.registry)
        self.cli("map", other, code=2)


if __name__ == "__main__":
    unittest.main()
