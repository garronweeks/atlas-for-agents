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
        self.vault = self.root / "vault"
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

    def cli(self, *args, code=0, limits=None):
        command = [sys.executable, "-IB", str(HERE / "atlas.py")]
        if limits:
            # Use the real CLI with small limits so both boundaries are cheap to exercise.
            command[2:] = ["-c", "import runpy,sys; m=runpy.run_path(sys.argv[1]); "
                           "main=m['main']; main.__globals__.update(MEMORY_MAX=int(sys.argv[2]), "
                           "MEMORY_BYTES=int(sys.argv[3])); sys.exit(main(sys.argv[4:]))",
                           str(HERE / "atlas.py"), *map(str, limits)]
        result = subprocess.run([*command, *args],
                                cwd=self.root, capture_output=True, text=True, input="", timeout=10,
                                env=dict(os.environ, ATLAS_MEMORY_HOME=str(self.vault)))
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(str(self.root), result.stdout + result.stderr)
        self.assertNotIn("private-canary", result.stdout + result.stderr)
        if code == 2:
            self.assertTrue(result.stderr)
            if args[0] != "start":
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

    def test_html_export_through_windows_text_pipe(self):
        import html
        self.registry.write_text(config(purpose="Café <山>"), encoding="utf-8")
        script = ("import runpy, sys; sys.stdout.reconfigure(encoding='cp1252'); "
                  "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')")
        result = subprocess.run([sys.executable, "-IB", "-c", script, str(HERE / "atlas.py"),
                                 "map", str(self.root), "--html"], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        page = result.stdout.decode("ascii")
        self.assertNotIn("<山>", page)
        self.assertIn("Café <山>", html.unescape(page))
        self.assertIn("Links to →", html.unescape(page))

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



    def fresh(self):
        folder = self.root / "First Project"
        folder.mkdir()
        return folder

    def starter(self, folder, *flags):
        draft = self.cli("start", folder, "--preview", *flags)
        return draft.split("--apply ")[1].splitlines()[0]

    def wizard(self, responses, *args, code=0):
        result = subprocess.run([sys.executable, "-IB", str(HERE / "atlas.py"),
                                 "start", "--interactive", *args],
                                cwd=self.root, input="\n".join(responses) + "\n",
                                env=dict(os.environ, ATLAS_MEMORY_HOME=str(self.vault)),
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    def test_first_folder_demo(self):
        before = set(self.root.iterdir())
        self.assertIn("Trail Notes", self.cli("start", "--demo"))
        self.assertIn("Fictional demo", self.wizard([""]))
        self.cli("start", "--demo", self.root, code=2)
        self.assertEqual(set(self.root.iterdir()), before)

    def test_interactive_help_and_selection(self):
        folder = self.fresh()
        output = self.wizard(["?", "1", "2", "2", "Trail Notes", "Record a hike", "2",
                              "1", "?", "1", "2", "1", "CREATE"], folder)
        self.assertIn("Git saves versions", output)
        self.assertIn("git diff --cached", output)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), [".gitignore", "AGENTS.md", "README.md"])
        self.assertIn("Record a hike", (folder / "README.md").read_text())
        self.assertIn("home page", (folder / "AGENTS.md").read_text())

    def test_cancel_at_confirmation_or_input_end(self):
        folder = self.fresh()
        answers = ["1", "1", "1", "New project", "", "1", "1", "1", "1"]
        self.assertIn("Cancelled", self.wizard(answers + [""], folder))
        self.wizard(answers, folder, code=130)
        self.wizard(["q"], folder, code=130)
        self.assertFalse(list(folder.iterdir()))

    def test_guide_only(self):
        folder = self.fresh()
        self.assertIn("New Repository", self.cli("start", folder, "--guide-only"))
        self.assertIn("git init", self.cli("start", folder, "--workflow", "terminal", "--guide-only"))
        self.assertFalse(list(folder.iterdir()))
        self.assertIn("Add Local Repository", self.wizard(["3", "1"], self.project))
        self.assertNotIn("git init", self.cli("start", self.project, "--guide-only", "--workflow", "terminal"))

    def test_single_checkout_and_empty_init(self):
        self.assertIn("Existing Git project", self.cli("init", self.project, "--preview"))
        self.assertIn("Empty folder", self.cli("init", self.fresh(), "--preview"))
        self.assertEqual([p.name for p in self.project.iterdir()], [".git"])

    def test_project_type_and_ai_rules(self):
        for filename, clue, agent, target in (
            ("index.html", "home page", "codex", "AGENTS.md"),
            ("package.json", "sample input", "claude", "CLAUDE.md"),
            ("pyproject.toml", "Python function", "gemini", "GEMINI.md"),
            ("Cargo.toml", "Rust function", "none", None),
        ):
            folder = self.root / ("case-" + agent)
            folder.mkdir()
            (folder / filename).write_bytes(b"\xffprivate-canary")
            (folder / ".env").write_text("private-canary")
            flags = ("--agent", agent, "--title", "Sample", "--purpose", "Help a reader")
            token = self.starter(folder, *flags)
            self.assertEqual(len(list(folder.iterdir())), 2)
            output = self.cli("start", folder, *flags, "--apply", token)
            self.assertIn("Privacy reminder", output)
            self.assertIn(clue, (folder / "README.md").read_text())
            self.assertIn(".env", (folder / ".gitignore").read_text())
            self.assertEqual((folder / ".env").read_text(), "private-canary")
            if target:
                self.assertTrue((folder / target).is_file())
            self.assertIn("No new files", self.cli("start", folder, *flags))
            self.assertFalse((folder / ".git").exists())

    def test_only_selected_files_and_unchanged_rerun(self):
        folder = self.fresh()
        (folder / "readme.rst").write_bytes(b"private-canary\r\n")
        (folder / "CLAUDE.md").write_text("private-canary")
        flags = ("--only", "TODO.md", "--agent", "gemini")
        token = self.starter(folder, *flags)
        self.cli("start", folder, *flags, "--apply", token)
        self.assertEqual(len(list(folder.iterdir())), 3)
        self.assertEqual((folder / "readme.rst").read_bytes(), b"private-canary\r\n")
        preview = self.cli("start", folder, "--preview", "--agent", "gemini")
        self.assertNotIn("--- README", preview)
        self.assertNotIn("--- GEMINI", preview)
        self.cli("start", folder, *flags, "--apply", token, code=2)

    def test_stale_plan_and_wrong_folder(self):
        folder = self.fresh()
        other = self.root / "second"
        other.mkdir()
        token = self.starter(folder)
        self.cli("start", other, "--apply", token, code=2)
        self.cli("start", folder, "--title", "Changed", "--apply", token, code=2)
        (folder / "new.py").touch()
        self.cli("start", folder, "--apply", token, code=2)
        self.assertEqual([p.name for p in folder.iterdir()], ["new.py"])
        self.assertFalse(list(other.iterdir()))

    def test_start_avoids_workspace_and_git_internals(self):
        self.cli("start", self.ws, code=2)
        self.cli("start", self.project / ".git", code=2)
        bare = self.fresh()
        for part in ("HEAD", "objects", "refs"):
            (bare / part).touch()
        self.cli("start", bare, code=2)

    def test_refuse_unsafe_text(self):
        folder = self.fresh()
        for text in ("private-canary@example.com", "key\nline", "a" * 200, "<html>"):
            self.cli("start", folder, "--title", text, code=2)
        self.assertFalse(list(folder.iterdir()))

    @unittest.skipIf(os.name == "nt", "Link creation may require extra privileges")
    def test_start_linked_targets(self):
        folder = self.fresh()
        alias = self.root / "pointer"
        alias.symlink_to(folder, target_is_directory=True)
        self.cli("start", alias, "--preview", code=2)
        (folder / "README.md").symlink_to(self.registry)
        original = self.registry.read_bytes()
        token = self.starter(folder)
        self.cli("start", folder, "--apply", token)
        self.assertTrue((folder / "README.md").is_symlink())
        self.assertEqual(self.registry.read_bytes(), original)



    def memory_files(self):
        return sorted(self.vault.glob("*/*.json"))

    def test_memory_opt_in_no_project_files_written(self):
        self.assertIn("Memory is off", self.cli("resume", self.project))
        self.cli("note", self.project, "--next", "Add a chart", code=2)
        self.assertFalse(self.vault.exists())
        self.cli("memory", self.project, "on")
        self.cli("memory", self.project, "on")
        self.cli("resume", self.project)
        self.assertEqual(len(self.memory_files()), 1)
        self.assertEqual([p.name for p in self.project.iterdir()], [".git"])
        self.cli("note", self.project, "--next", "Add a chart")
        self.cli("memory", self.project, "off")
        self.assertNotIn("Add a chart", self.cli("resume", self.project))
        self.cli("brief", self.project, "--with-notes", code=2)
        self.assertEqual(len(self.memory_files()), 3)

    def test_change_comparison_and_isolation(self):
        a = self.fresh()
        b = self.root / "other" / a.name
        b.mkdir(parents=True)
        (a / "src").mkdir()
        f = a / "src" / "garden.py"
        f.write_text("private-canary")
        self.cli("memory", a, "on")
        self.cli("note", a, "--done", "Draw garden", "--evidence", "Layout test", "--next", "Add trees")
        self.cli("note", a, "--done", "Draw garden", "--evidence", "Layout test", "--next", "Add trees")
        self.assertEqual(len(self.memory_files()), 2)
        self.assertNotIn("garden", self.cli("brief", a))
        self.assertIn("Draw garden", self.cli("brief", a, "--with-notes"))
        self.assertIn("Memory is off", self.cli("resume", b))
        f.write_text("A different length")
        (a / "src" / "tree.py").touch()
        (a / ".env").write_text("private-canary")
        (a / "credentials.json").touch()
        (a / "vendor").mkdir()
        (a / "vendor" / "ignore").touch()
        text = self.cli("resume", a, "--no-record")
        self.assertIn("1 added, 1 modified, 0 removed", text)
        self.assertIn("earlier snapshot", text)
        self.assertEqual(len(self.memory_files()), 2)
        self.assertIn("1 modified", self.cli("resume", a))
        self.assertIn("0 modified", self.cli("resume", a))
        self.assertEqual(len(self.memory_files()), 3)
        for data in self.memory_files():
            s = data.read_text()
            for term in ("garden.py", "private-canary", str(a), "tree.py", "credentials.json"):
                self.assertNotIn(term, s)
        self.cli("note", a, "--done", "Second pass")
        self.assertNotIn("Layout test", self.cli("resume", a))
        self.assertIn("Layout test", self.cli("memory", a, "history"))

    def test_lessons_require_evidence_and_prevention(self):
        p = self.project
        self.cli("memory", p, "on")
        args = ("lesson", p, "--problem", "Empty filter", "--fix", "Return full list")
        self.cli(*args, code=2)
        self.cli(*args, "--evidence", "Unit test", code=2)
        self.cli(*args, "--evidence", "Unit test", "--prevent", "Test empty input")
        self.cli("note", p, "--blocker", "Confirm expected output", "--next", "Try sample")
        self.assertIn("Recheck the recorded blocker", self.cli("resume", p))
        self.cli("note", p, "--clear-blocker")
        text = self.cli("resume", p)
        self.assertIn("Test empty input", text)
        self.assertNotIn("Confirm expected output", text)
        filtered = self.cli("memory", p, "history", "--find", "FILTER")
        self.assertIn("Unit test", filtered)
        self.assertNotIn("Try sample", filtered)
        self.assertNotIn("Unit test", self.cli("brief", p))

    def test_resurface_older_lesson_and_keep_recall_read_only(self):
        p = self.project
        self.cli("memory", p, "on")
        for problem, fix, guard in (("Blank filter hides results", "Reset the filter", "Check blank and exact"),
                                    ("Export loses accents", "Encode HTML", "Try non-ASCII output")):
            self.cli("lesson", p, "--problem", problem, "--fix", fix,
                     "--evidence", "Fixture test", "--prevent", guard)
        self.cli("note", p, "--blocker", "A BLANK filter failed again")
        before = [f.read_bytes() for f in self.memory_files()]
        for result in [self.cli("resume", p, "--no-record"), self.cli("recall", p, "blank filter")]:
            self.assertIn("Possible match", result)
            self.assertIn("Reset the filter", result)
            self.assertIn("Check blank and exact", result)
            self.assertIn("Fixture test", result)
            self.assertNotIn("Encode HTML", result)
        self.assertIn("No matching", self.cli("recall", p, "filter layout"))
        self.assertIn("No matching", self.cli("recall", p, "blank filter text color button hover focus contrast layout"))
        self.assertIn("Same symptom text", self.cli("recall", p, "blank filter hides results"))
        self.assertIn("No matching", self.cli("recall", p, "error failed again"))
        (p / "newfile.py").touch()
        self.assertRegex(self.cli("resume", p, "--no-record"), r"Possible match .*earlier snapshot")
        self.assertNotIn("Reset the filter", self.cli("brief", p))
        self.assertEqual(before, [f.read_bytes() for f in self.memory_files()])
        self.cli("note", p, "--clear-blocker")
        self.assertIn("Encode HTML", self.cli("resume", p))
        self.cli("memory", p, "off")
        self.cli("recall", p, "blank filter", code=2)

    def test_unsafe_notes_and_bad_data_fail_closed(self):
        p = self.project
        self.cli("memory", p, "on")
        for bad in ("private-canary@example.com", "password=private-canary", "one\ntwo", "x" * 321):
            self.cli("note", p, "--next", bad, code=2)
        self.assertEqual(len(self.memory_files()), 1)
        record = self.memory_files()[0]
        for data in (b"42\n", b"{}\n", b'{"v":1}\n{"v":2}', b"broken"):
            record.write_bytes(data)
            self.cli("resume", p, code=2)
            self.assertEqual(record.read_bytes(), data)

    def test_swapped_history_rejected(self):
        p = self.project
        self.cli("memory", p, "on")
        first = self.memory_files()[0]
        self.cli("memory", self.fresh(), "on")
        other = next(f for f in self.memory_files() if f != first)
        first.write_bytes(other.read_bytes())
        self.cli("resume", p, code=2)

    def test_reserve_pause_before_appending_notes(self):
        p = self.project
        self.cli("memory", p, "on", limits=(2, 4096))
        before = self.memory_files()[0].read_bytes()
        self.cli("note", p, "--next", "Later", limits=(2, 4096), code=2)
        # A note fits in the remaining bytes but a note plus pause does not.
        self.cli("note", p, "--next", "Later", limits=(8, len(before) + 300), code=2)
        self.assertEqual([f.read_bytes() for f in self.memory_files()], [before])
        self.cli("memory", p, "off", limits=(2, len(before) + 300))
        self.assertIn("Memory off", self.cli("memory", p, "status", limits=(2, len(before) + 300)))

    def test_pause_existing_full_history_once(self):
        p = self.project
        self.cli("memory", p, "on")
        first = self.memory_files()[0].read_bytes()
        limits = (1, len(first))
        self.cli("memory", p, "off", limits=limits)
        self.cli("memory", p, "off", limits=limits)
        self.assertIn("Memory off", self.cli("memory", p, "status", limits=limits))
        self.cli("memory", p, "on", limits=limits, code=2)
        self.assertEqual(len(self.memory_files()), 2)
        self.assertEqual(self.memory_files()[0].read_bytes(), first)

    def test_exact_byte_fit_when_pause_gains_a_digit(self):
        p = self.project
        self.cli("memory", p, "on")
        for n in range(2, 9):
            self.cli("note", p, "--next", f"Step {n}")
        files = self.memory_files()
        note = json.loads(files[-1].read_bytes())
        pause = dict(note, type="off", index=10, basis="", data={})
        size = sum(f.stat().st_size for f in files) + files[-1].stat().st_size
        size += len(json.dumps(pause, sort_keys=True, separators=(",", ":"))) + 1
        self.cli("note", p, "--next", "Step 9", limits=(10, size - 1), code=2)
        self.cli("note", p, "--next", "Step 9", limits=(10, size))
        self.cli("memory", p, "off", limits=(10, size))
        self.assertEqual(sum(f.stat().st_size for f in self.memory_files()), size)

    def test_only_a_final_pause_can_exceed_previous_limits(self):
        p = self.project
        self.cli("memory", p, "on")
        self.cli("note", p, "--next", "Later")
        size = sum(f.stat().st_size for f in self.memory_files())
        self.cli("memory", p, "status", limits=(1, 4096), code=2)
        self.cli("memory", p, "status", limits=(9, size - 1), code=2)
        self.cli("memory", p, "off")
        self.cli("memory", p, "status", limits=(1, 4096), code=2)
        self.cli("memory", p, "status", limits=(9, size - 1), code=2)

    def test_private_location(self):
        self.vault = self.project / ".local"
        self.cli("memory", self.project, "on", code=2)
        self.assertFalse(self.vault.exists())

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_memory_permissions_and_links(self):
        actual = self.root / "actual"
        actual.mkdir(mode=0o700)
        self.vault.symlink_to(actual, target_is_directory=True)
        self.cli("memory", self.project, "on", code=2)
        self.vault = actual
        self.cli("memory", self.project, "on")
        f = self.memory_files()[0]
        self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        f.chmod(0o644)
        self.cli("memory", self.project, "history", code=2)

    def test_one_project_and_spaces(self):
        p = self.fresh()
        (p / "index.html").touch()
        self.assertIn("Website", self.cli("brief", p))
        self.assertIn("First Project", self.cli("map", p, "--html"))
        self.assertIn("Website".lower(), self.cli("scan", p, "--json"))
        self.cli("check", p, "--strict", code=1)
        for name in ("README.md", "AGENTS.md", ".gitignore"):
            (p / name).touch()
        self.cli("check", p, "--strict")
        (self.ws / "Other Project" / ".git").mkdir(parents=True)
        self.cli("init", self.ws, "--inspect-all")
        self.assertIn("Other Project", self.cli("map", self.ws))
        self.apply("Other Project")
        self.assertIn("Other Project", self.cli("brief", self.ws, "Other Project"))

    def test_memory_demo_and_return_menu(self):
        self.assertIn("Fictional", self.cli("resume", "--demo"))
        self.assertFalse(self.vault.exists())
        self.wizard(["4", "4", "ENABLE"], self.project)
        self.assertIn("Memory on", self.cli("memory", self.project, "status"))
        self.wizard(["4", "2", "First steps", "", "", "Run sample", ""], self.project)
        self.assertIn("Run sample", self.wizard(["4", "1"], self.project))

    def test_coach_stands_alone(self):
        overview = self.cli("coach")
        for topic in ("start", "stuck", "fix", "test", "empty", "retry", "share", "release", "handoff"):
            self.assertIn(topic, overview)
            self.assertEqual(len(self.cli("coach", topic).splitlines()), 3)
        self.assertFalse(self.vault.exists())

    def test_over_budget_is_not_an_empty_success(self):
        p = self.project
        self.cli("memory", p, "on")
        (p / "a/b/c/d/e/f/g").mkdir(parents=True)
        self.cli("resume", p, code=2)
        self.assertEqual(len(self.memory_files()), 1)
        self.cli("memory", p, "off")

    def test_missing_record_blocks_append(self):
        self.cli("memory", self.project, "on")
        record = self.memory_files()[0]
        later = record.with_name("00000003.json")
        later.write_bytes(record.read_bytes())
        later.chmod(0o600)
        self.cli("note", self.project, "--decision", "No silent repair", code=2)
        self.assertFalse(record.with_name("00000002.json").exists())

    def test_memory_guard_checked_before_appending(self):
        self.cli("memory", self.project, "on")
        guard = self.memory_files()[0].parent / ".gitignore"
        self.assertEqual(guard.read_bytes(), b"*\n")
        guard.write_bytes(b"!*.json\n")
        self.cli("note", self.project, "--next", "Check guard", code=2)
        self.assertEqual(len(self.memory_files()), 1)

    def test_reenable_without_summarizing_paused_interval(self):
        p = self.project
        self.cli("memory", p, "on")
        self.cli("memory", p, "off")
        (p / "changed-while-paused").touch()
        self.cli("memory", p, "on")
        self.assertIn("0 added", self.cli("resume", p))
        self.assertEqual(len(self.memory_files()), 3)

    def test_no_sibling_history_in_single_project_check(self):
        self.cli("memory", self.project, "on")
        self.cli("note", self.project, "--decision", "Keep the first draft")
        single = self.fresh()
        self.cli("memory", single, "on")
        self.assertNotIn("first draft", self.cli("brief", single, "--with-notes"))
        self.cli("brief", self.ws, "store", "--with-notes", code=2)
        self.cli("memory", self.ws, "on", code=2)
        self.assertNotIn("first draft", self.cli("map", self.project))


if __name__ == "__main__":
    unittest.main()
