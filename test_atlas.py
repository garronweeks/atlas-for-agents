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
        self.ws = self.root / "workspace"
        self.config = self.ws / ".atlas.toml"
        for name in ("api", "store"):
            (self.ws / name / ".git").mkdir(parents=True)
        self.manifest = self.ws / "api" / "pyproject.toml"
        self.manifest.write_text('[project]\nname="demo_api"\ndescription="Order service"\n')
        (self.ws / "store" / "pyproject.toml").write_text(
            '[project]\nname="store"\ndescription="Order products"\ndependencies=["demo-api>=1"]\n')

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


    def preview(self, *args):
        return self.cli("sync", self.ws, *args).split("Apply with --apply ")[-1]

    def apply(self, *args):
        token = self.preview(*args)
        self.assertRegex(token, "^[a-f0-9]{64}$")
        self.cli("sync", self.ws, *args, "--apply", token)

    def test_onboarding(self):
        args = ("init", self.ws, "--inspect-all", "--exclude", "store")
        (self.ws / "store" / "README.md").mkdir()
        draft = self.cli(*args, "--preview")
        self.assertFalse(self.config.exists())
        self.cli(*args)
        self.assertEqual(draft, self.config.read_text().strip())
        if os.name == "posix":
            self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.cli(*args, code=2)
        self.assertIn("inventory only", self.cli("scan", self.ws))
        self.cli("sync", self.ws, "store", code=2)
        self.cli("brief", self.ws, "store", code=2)
        self.cli("check", self.ws)

    def test_connected_workspace(self):
        self.cli("init", self.ws, "--inspect-all")
        scan = json.loads(self.cli("scan", self.ws, "--json"))["projects"]
        self.assertEqual(scan[1]["related"], ["api"])
        self.assertEqual(scan[1]["source"], "pyproject.toml")
        self.assertIn("Used by: store", self.cli("brief", self.ws, "api"))
        self.assertIn('href="#p-api"', self.cli("map", self.ws, "--html"))
        self.apply("store", "--agent", "gemini")
        self.apply("api", "--agent", "claude")
        self.cli("check", self.ws, "--strict")
        self.assertIn("already current", self.cli("sync", self.ws, "api"))
        self.assertTrue((self.ws / "store" / "GEMINI.md").exists())

    def test_registration_and_ambiguity(self):
        self.cli("init", self.ws, "--inspect-all")
        (self.ws / "copy" / ".git").mkdir(parents=True)
        (self.ws / "copy" / "pyproject.toml").write_bytes(self.manifest.read_bytes())
        self.cli("check", self.ws, code=1)
        self.apply("copy", "--register")
        self.assertIn("None detected", self.cli("brief", self.ws, "store"))
        self.apply("store", "--organize")
        self.assertEqual(tomllib.loads(self.config.read_text())["project"][1]["related"], [])

    def test_inline_array_refuses_registration_before_preview_or_write(self):
        original = b'project = [{name="api", owner="Example", purpose="Orders", inspect=false}]'
        self.config.write_bytes(original)
        self.cli("map", self.ws)
        self.cli("sync", self.ws, "store", "--register", code=2)
        self.cli("sync", self.ws, "store", "--register", "--apply", "a" * 64, code=2)
        self.assertEqual(self.config.read_bytes(), original)

    def test_header_requires_exact_preview(self):
        target = self.ws / "api" / "AGENTS.md"
        self.cli("init", self.ws, "--inspect", "api")
        target.write_bytes(b"private-canary\r\n")
        pending = self.preview("api")
        self.assertEqual(target.read_bytes(), b"private-canary\r\n")
        target.write_bytes(b"private-canary\r\nNew\r\n")
        self.cli("sync", self.ws, "api", "--apply", pending, code=2)
        self.apply("api")
        self.assertTrue(target.read_bytes().endswith(b"private-canary\r\nNew\r\n"))
        self.config.write_text(self.config.read_text().replace("Unassigned", "Team"))
        self.apply("api")
        self.assertIn(b"Owner: Team\r\n", target.read_bytes())
        self.assertTrue(target.read_bytes().endswith(b"private-canary\r\nNew\r\n"))
        self.cli("sync", self.ws, "api", "--agent", "gemini", code=2)

    def test_no_unreviewed_overwrite(self):
        self.cli("init", self.ws, "--inspect-all")
        path = self.ws / "api" / "CLAUDE.md"
        for block in ("<!-- atlas:start -->", "<!-- atlas:start -->\nKeep me\n<!-- atlas:end -->"):
            path.write_text(block)
            self.cli("sync", self.ws, "api", code=2)
            self.assertEqual(path.read_text(), block)

    def test_review_new_scope(self):
        self.cli("init", self.ws)
        self.apply("api", "--organize")
        self.apply("api")
        self.cli("check", self.ws, "--strict")
        self.manifest.write_text('[project]\nname="new-name"\n')
        self.cli("check", self.ws, "--strict", code=1)
        token = self.preview("api", "--refresh")
        self.manifest.write_text('[project]\nname="changed-again"\n')
        self.cli("sync", self.ws, "api", "--refresh", "--apply", token, code=2)
        self.apply("api", "--refresh")
        self.cli("check", self.ws, "--strict")

    def test_package_metadata_and_html_escaping(self):
        self.manifest.write_text("invalid TOML")
        (self.ws / "api" / "README.md").write_text("# Useful <script> example")
        (self.ws / "api" / "package.json").write_text('{"name":"@demo/api"}')
        (self.ws / "store" / "package.json").write_text('{"devDependencies":{"@demo/api":"^1"}}')
        self.cli("init", self.ws, "--inspect-all")
        page = self.cli("map", self.ws, "--html")
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("Used by: store", self.cli("brief", self.ws, "api"))

    def test_only_approved_content(self):
        self.manifest.write_text('[project]\ndescription="private-canary@example.com"\n')
        self.cli("init", self.ws, "--inspect", "api")
        self.cli("map", self.ws)
        self.assertNotIn("private-canary", self.config.read_text())

    @unittest.skipIf(os.name == "nt", "Link creation may require extra privileges")
    def test_refuse_linked_writes(self):
        self.cli("init", self.ws, "--inspect-all")
        before = self.config.read_bytes()
        (self.ws / "api" / "AGENTS.md").symlink_to(self.config)
        self.cli("sync", self.ws, "api", code=2)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse(list(self.ws.rglob(".atlas-*.tmp")))


if __name__ == "__main__":
    unittest.main()
