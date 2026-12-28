#!/usr/bin/env python3
"""Start your first project, map local repositories and guide coding agents."""

import argparse
import hashlib
import html
import json
import os
import re
import shlex
import stat
import sys
import tomllib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

VERSION = "0.4.0"
LIMIT = 1024 * 1024
INSTRUCTIONS = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
IGNORED = {*INSTRUCTIONS, "node_modules", "__pycache__", "dist", "build", "target", "venv", "coverage"}
START, END = "<!-- atlas:start -->", "<!-- atlas:end -->"
MARKER = re.compile(r"<!--\s*/?\s*atlas\b", re.I)
FIELDS = {"name", "owner", "purpose", "inspect", "related", "baseline"}


class Invalid(Exception):
    """A diagnostic safe to display without revealing input values."""


def linked(info):
    return stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


class Directory:
    """Pin directories on POSIX. Reject links and Windows reparse points."""

    def __init__(self, path, fd=None):
        self.path, self.fd = path, fd

    def entries(self):
        return os.listdir(self.path if self.fd is None else self.fd)

    def child(self, name):
        return self.path / name if self.fd is None else name

    def kind(self, name):
        try:
            info = os.lstat(self.child(name), dir_fd=self.fd)
        except FileNotFoundError:
            return None
        return 0 if linked(info) else stat.S_IFMT(info.st_mode)

    @contextmanager
    def enter(self, name):
        if self.kind(name) != stat.S_IFDIR:
            raise Invalid("Expected a real directory. Links are unsupported.")
        if os.name == "nt":
            yield Directory(self.path / name)
            return
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(self.child(name), flags, dir_fd=self.fd)
        try:
            yield Directory(self.path / name, fd)
        finally:
            os.close(fd)

    def read(self, name):
        kind = self.kind(name)
        if kind is None:
            return None
        if kind != stat.S_IFREG:
            raise Invalid("Input must be a regular file without links.")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        if os.name != "nt":
            flags |= os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(self.child(name), flags, dir_fd=self.fd)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if linked(info) or not stat.S_ISREG(info.st_mode):
                raise Invalid("Unsafe input file.")
            data = stream.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise Invalid("Input exceeds the 1 MiB limit.")
        return data


def valid_name(value):
    return isinstance(value, str) and value == value.strip() and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_. -]*", value)


def inventory(root):
    found = set()
    for name in root.entries():
        if name.startswith(".") or root.kind(name) != stat.S_IFDIR:
            continue
        with root.enter(name) as child:
            if child.kind(".git") in (stat.S_IFREG, stat.S_IFDIR):
                if not valid_name(name):
                    raise Invalid("A Git directory has an unsupported project name.")
                found.add(name)
    return found


def registry(root):
    data = root.read(".atlas.toml")
    if data is None:
        raise Invalid("Missing .atlas.toml. Run init to create one.")
    try:
        doc = tomllib.loads(data.decode("utf-8"))
    except (ValueError, RecursionError, OverflowError):
        raise Invalid("Invalid .atlas.toml. Check TOML syntax and UTF-8 encoding.") from None
    rows = doc.get("project")
    if set(doc) != {"project"} or not isinstance(rows, list) or not rows:
        raise Invalid("Expected one or more [[project]] entries in .atlas.toml.")
    projects = {}
    for row in rows:
        if not isinstance(row, dict) or row.keys() - FIELDS:
            raise Invalid("Invalid project or unknown project field.")
        name = row.get("name")
        if not valid_name(name) or name in projects:
            raise Invalid("Use unique, safe project directory names.")
        for field in ("owner", "purpose"):
            value = row.get(field)
            if not isinstance(value, str) or not value.strip() or not value.isprintable():
                raise Invalid("Each project needs single-line owner and purpose text.")
        if not isinstance(row.get("inspect", False), bool):
            raise Invalid("Set inspect to true or false.")
        related = row.get("related", [])
        if not isinstance(related, list) or not all(map(valid_name, related)):
            raise Invalid("Use a list of project names for related.")
        if "baseline" in row:
            digest = row["baseline"]
            if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
                raise Invalid("Expected a 64-digit hexadecimal baseline.")
        projects[name] = row
    if any(set(p.get("related", [])) - projects.keys() for p in rows):
        raise Invalid("Every related name must refer to a registered project.")
    return projects


def template(name):
    return (f'[[project]]\nname = "{name}"\nowner = "TODO"\npurpose = "TODO"\n'
            'inspect = false\nrelated = []')


def markdown(text):
    return re.sub(r"([\\`*_\[\]|])", r"\\\1", html.escape(text, quote=False))


def describe(project):
    return (f"## {project['name']}\n\nOwner: {markdown(project['owner'])}\n\n"
            f"Purpose: {markdown(project['purpose'])}")


def project_map(projects):
    sections = ["# Project map"]
    for name in sorted(projects):
        project = projects[name]
        related = ", ".join(project.get("related", [])) or "None"
        sections.append(f"{describe(project)}\n\nRelated: {related}")
    return "\n\n".join(sections)


def header(project):
    return f"{START}\n{describe(project)}\n{END}"


def header_issue(project, documents):
    blocks = []
    for text in documents:
        lines = text.replace("\r\n", "\n").split("\n")
        markers = [i for i, line in enumerate(lines) if MARKER.search(line)]
        if len(markers) % 2:
            return "malformed header"
        for left, right in zip(markers[::2], markers[1::2]):
            if lines[left] != START or lines[right] != END:
                return "malformed header"
            blocks.append("\n".join(lines[left:right + 1]))
    if not blocks:
        return "missing header"
    if len(blocks) > 1:
        return "duplicate header"
    if blocks[0] != header(project):
        return "stale header"
    return None


def scope(purpose, entries, readme):
    names = sorted(n for n in entries if not n.startswith(".") and n not in IGNORED)
    digest = None if readme is None else hashlib.sha256(readme).hexdigest()
    payload = json.dumps([purpose, names, digest], separators=(",", ":"))
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def baseline(project, directory):
    entries = directory.entries()
    for file in MANIFESTS:
        data = directory.read(file)
        if data is not None:
            entries.append(file + "\0" + hashlib.sha256(data).hexdigest())
    return scope(project["purpose"], entries, directory.read("README.md"))


def inspect_project(root, project):
    with root.enter(project["name"]) as directory:
        digest = baseline(project, directory)
        texts = [(directory.read(name) or b"").decode("utf-8") for name in INSTRUCTIONS]
        return digest, texts


def check(projects, found, inspect):
    results = []
    for name in sorted(projects.keys() | found):
        project = projects.get(name)
        if project is None:
            status, issues = "unregistered", ["unregistered repository"]
        elif name not in found:
            status, issues = "missing", ["missing repository"]
        elif not project.get("inspect", False):
            status, issues = "skipped", []
        else:
            digest, documents = inspect(project)
            issue = header_issue(project, documents)
            issues = [issue] if issue else []
            if "baseline" not in project:
                issues.append("missing baseline")
            elif project["baseline"].lower() != digest:
                issues.append("scope changed")
            status = "review" if issues else "ok"
        results.append({"name": name, "status": status, "issues": issues})
    return results


def demo():
    projects, samples = {}, {}
    for name, purpose in (("storefront", "Display products"), ("catalog", "Index products"),
                          ("orders-api", "Process orders")):
        project = dict(name=name, owner="Example team", purpose=purpose, inspect=True)
        projects[name] = project
        project["baseline"] = scope(purpose, ["src"], None)
        entries = ["src", "imports"] if name == "catalog" else ["src"]
        documents = [] if name == "orders-api" else [header(project)]
        samples[name] = scope(purpose, entries, None), documents
    return check(projects, set(projects), lambda p: samples[p["name"]])


def report(rows, args):
    if args.json:
        print(json.dumps({"projects": rows}))
    else:
        for row in rows:
            details = ", ".join(row["issues"])
            print(f"{row['name']}  {row['status']}" + (f"  ({details})" if details else ""))
        if any(row["status"] == "review" for row in rows):
            print("Review changes before copying a new header or baseline.")
        if any(row["status"] in ("missing", "unregistered") for row in rows):
            print("Compare discover output with .atlas.toml.")
    blocking = {"missing", "unregistered"}
    if args.strict:
        blocking.add("review")
    return int(any(row["status"] in blocking for row in rows))


MANIFESTS = ("pyproject.toml", "package.json", "Cargo.toml")
LANGUAGES = {"pyproject.toml": "Python", "package.json": "JavaScript", "Cargo.toml": "Rust",
             ".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript",
             ".jsx": "JavaScript", ".rs": "Rust", ".go": "Go", ".rb": "Ruby", ".java": "Java"}
PRIVATE = re.compile(r"@|://|www\.|\b[\w-]+\.[a-z]{2,}\b|[\w-]{28,}|gh[pousr]_|sk-|AKIA|"
                     r"password|passwd|secret|token|api[ _-]?key|private key|bearer", re.I)


def summary(value):
    if isinstance(value, str):
        text = " ".join(value.split())
        if text and text.isprintable() and not PRIVATE.search(text):
            return text if len(text) <= 160 else text[:159].rstrip() + "…"


def readme_summary(data):
    heading = None
    lines = (data or b"")[:8192].decode("utf-8-sig", "ignore").strip().splitlines()
    for line in lines:
        line = line.strip()
        if line.startswith("#"):
            if heading:
                break
            heading = summary(line.strip("# "))
        elif line.startswith(("```", "~~~", "---")):
            break
        elif line and line[0].isalnum():
            return summary(line) or heading
    return heading


def package_key(file, name):
    if not isinstance(name, str):
        return None
    if file == "pyproject.toml" and re.fullmatch(r"[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?", name, re.I | re.A):
        return file, re.sub(r"[-_.]+", "-", name.lower())
    if file == "package.json" and re.fullmatch(r"(?:@[a-z0-9_-][a-z0-9_.-]*/)?[a-z0-9][a-z0-9_.-]*", name):
        return file, name
    if file == "Cargo.toml" and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]*", name):
        return file, name


def dependencies(file, doc):
    if file == "pyproject.toml":
        values = doc.get("dependencies")
        for item in values if isinstance(values, list) else []:
            if isinstance(item, str) and (match := re.match(r"\s*([\w.-]+)\s*(?=$|[\[<>=!~;@(])", item)):
                yield match[1]
        return
    for field in ("dependencies", "devDependencies" if file == "package.json" else "dev-dependencies"):
        values = doc.get(field)
        if isinstance(values, dict):
            for key, spec in values.items():
                if isinstance(spec, str) and not spec.strip().startswith("npm:"):
                    yield key
                elif file == "Cargo.toml" and isinstance(spec, dict):
                    yield spec.get("package", key)


def unique_object(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)


def analyze(root, selected):
    projects, providers, needed = {}, {}, {}
    for name in sorted(selected):
        with root.enter(name) as directory:
            entries = set(directory.entries())
            languages = {LANGUAGES[Path(n).suffix] for n in entries if Path(n).suffix in LANGUAGES}
            tests = any(directory.kind(n) == stat.S_IFDIR for n in ("test", "tests", "__tests__"))
            purpose, source, needed[name] = None, "inferred", set()
            for file in MANIFESTS:
                data = directory.read(file)
                if data is None:
                    continue
                languages.add(LANGUAGES[file])
                try:
                    doc = (json.loads(data, object_pairs_hook=unique_object)
                           if file == "package.json" else tomllib.loads(data.decode()))
                except (ValueError, RecursionError, OverflowError):
                    continue
                table = "project" if file == "pyproject.toml" else "package"
                info = doc if file == "package.json" else doc.get(table)
                if not isinstance(info, dict):
                    continue
                if not purpose and (purpose := summary(info.get("description"))):
                    source = file
                if key := package_key(file, info.get("name")):
                    providers[key] = name if key not in providers else None
                for dep in dependencies(file, info if file == "pyproject.toml" else doc):
                    if key := package_key(file, dep):
                        needed[name].add(key)
                scripts = info.get("scripts")
                tests |= file == "package.json" and isinstance(scripts, dict) and "test" in scripts
            if not purpose and (purpose := readme_summary(directory.read("README.md"))):
                source = "README.md"
            purpose = purpose or ("/".join(sorted(languages)) + " project" if languages else "Project")
            row = dict(purpose=purpose, source=source, languages=sorted(languages), tests=tests)
            row["baseline"] = baseline(row, directory)
            projects[name] = row
    for name, row in projects.items():
        row["related"] = sorted({providers.get(key) for key in needed[name]} - {name, None})
    return projects


def create_private(directory, name, data, mode=0o600):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".", "..") or len(data) > LIMIT:
        raise Invalid("Invalid output name or size.")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    fd = os.open(directory.child(name), flags | getattr(os, "O_NOFOLLOW", 0),
                 0o600, dir_fd=directory.fd)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        if os.name != "nt":
            os.fchmod(fd, mode)
        os.fsync(fd)


def replace_checked(directory, name, original, updated):
    if name not in (*INSTRUCTIONS, ".atlas.toml") or directory.read(name) != original:
        raise Invalid("Input changed. Preview again.")
    if original is None:
        create_private(directory, name, updated)
    else:
        dest = directory.child(name)
        info = os.lstat(dest, dir_fd=directory.fd)
        if linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Invalid("Expected an unlinked regular file.")
        temp = ".atlas-" + os.urandom(16).hex() + ".tmp"
        create_private(directory, temp, updated, info.st_mode & 0o777)
        if directory.read(temp) != updated or directory.read(name) != original:
            raise Invalid("Input changed. Preview again.")
        os.replace(directory.child(temp), dest, src_dir_fd=directory.fd, dst_dir_fd=directory.fd)
    if directory.read(name) != updated:
        raise Invalid("Could not verify the written file. Inspect it before proceeding.")


def sync_header(root, project, target, apply):
    if target is not None and target not in INSTRUCTIONS:
        raise Invalid("Choose a supported instruction file.")
    name = project["name"]
    config = root.read(".atlas.toml")
    if not project.get("inspect") or registry(root).get(name) != project:
        raise Invalid("Check the registered project and inspection setting.")
    with root.enter(name) as directory:
        files = {key: directory.read(key) for key in INSTRUCTIONS}
        docs = {key: data.decode("utf-8") for key, data in files.items() if data is not None}
        issue = header_issue(project, docs.values())
        markers = sum(len(MARKER.findall(doc)) for doc in docs.values())
        if issue in ("malformed header", "duplicate header") or markers != (0 if issue == "missing header" else 2):
            raise Invalid("Repair malformed or duplicate Atlas markers before syncing.")
        managed = next((key for key, text in docs.items() if START in text), None)
        if managed and target and managed != target:
            raise Invalid("The Atlas block already exists in another instruction file.")
        target = managed or target or (next(iter(docs)) if len(docs) == 1 else "AGENTS.md")
        label = f"{name}/{target}"
        text = docs.get(target, "")
        newline = "\r\n" if "\r\n" in text else "\n"
        block = header(project).replace("\n", newline)
        if managed:
            old = text[text.index(START) + len(START):text.index(END)].replace("\r\n", "\n")
            if not re.fullmatch(r"\n## [\w. -]+\n\nOwner: [^\n]+\n\nPurpose: [^\n]+\n", old):
                raise Invalid("Unexpected text in the managed block. Review it manually.")
            proposed = text[:text.index(START)] + block + text[text.index(END) + len(END):]
        else:
            proposed = block + newline + (newline + text if text else "")
        updated = proposed.encode("utf-8")
        if len(updated) > LIMIT:
            raise Invalid("Proposed instruction file exceeds the 1 MiB limit.")
        inputs = [str(root.path.resolve()), project, target, config.hex(), updated.hex(),
                  {k: None if v is None else v.hex() for k, v in files.items()}]
        digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        if apply is not None and apply.lower() != digest:
            raise Invalid("Plan changed or invalid digest. Preview again.")
        if issue is None:
            print(f"{label} already current.")
            return 0
        if apply is None:
            print(f"Preview {label}\n{header(project)}\nReview the suggested text before sharing it.\nApply with --apply {digest}")
            return 0
        if root.read(".atlas.toml") != config or any(directory.read(k) != v for k, v in files.items()):
            raise Invalid("Input changed. Preview again.")
        replace_checked(directory, target, files[target], updated)
        print(f"Updated {label}")
        return 0


def project_text(project):
    lines = ["[[project]]"]
    for key in ("name", "owner", "purpose", "inspect", "related", "baseline"):
        if key in project:
            lines.append(f"{key} = {json.dumps(project[key], ensure_ascii=False)}")
    return "\n".join(lines)


def suggestions(found, facts):
    projects = {}
    for name in sorted(found):
        row = dict(name=name, owner="Unassigned", purpose="Unreviewed", inspect=name in facts,
                   related=[])
        if name in facts:
            for key in ("purpose", "related", "baseline"):
                row[key] = facts[name][key]
        projects[name] = row
    return projects


def show_scan(found, facts, as_json=False):
    if as_json:
        print(json.dumps({"projects": [dict(name=n, inspect=n in facts, **facts.get(n, {}))
                                       for n in sorted(found)]}))
        return
    for name in sorted(found):
        if name not in facts:
            print(f"{name}  inventory only")
            continue
        f = facts[name]
        print(f"{name}  {', '.join(f['languages']) or 'Unknown stack'}  [{f['source']}]")
        print("  " + f["purpose"])
        if f["related"]:
            print("  Declared dependencies here: " + ", ".join(f["related"]))


def onboard(root, found, args):
    if not found:
        if args.inspect_all or args.inspect or args.exclude:
            raise Invalid("No sibling checkouts found. For a single project use atlas-repos start FOLDER.")
        print("One project found. For single folders, use atlas-repos start FOLDER.")
        return main(["start"] + (["--preview"] if args.preview else []) + ["--", args.root])
    if root.kind(".atlas.toml") is not None:
        raise Invalid("Registry already exists. Use scan or check instead.")
    exclude = set(args.exclude)
    selected = found - exclude if args.inspect_all else set(args.inspect)
    if (exclude | selected) - found or exclude & selected:
        raise Invalid("Unknown or conflicting selection. Check discover output.")
    facts = analyze(root, selected)
    draft = suggestions(found, facts)
    data = ("\n\n".join(map(project_text, draft.values())) + "\n").encode()
    if len(data) > LIMIT:
        raise Invalid("Registry exceeds the 1 MiB limit.")
    if args.preview:
        print(data.decode(), end="")
        return
    create_private(root, ".atlas.toml", data)
    show_scan(found, facts)
    print(f"Created .atlas.toml for {len(found)} projects. Review suggestions locally.")
    if selected:
        print("Next: map ROOT --html or brief ROOT NAME. Preview instructions with sync ROOT NAME.")
    else:
        print("Inventory only. To analyze a project, set inspect = true in its entry.")


def brief(root, project, facts):
    name = project["name"]
    f = facts[name]
    print(describe(project))
    print("\nStack: " + (", ".join(f["languages"]) or "Unknown"))
    print("Test signal: " + ("detected" if f["tests"] else "not detected"))
    print("Declared dependencies here: " + (", ".join(f["related"]) or "None detected"))
    users = sorted(n for n in facts if name in facts[n]["related"])
    print("Used by: " + (", ".join(users) or "None detected"))
    links = project.get("related", [])
    if links:
        print("Registry links: " + ", ".join(links))
    status = check({name: project}, {name}, lambda p: inspect_project(root, p))[0]
    print("Review: " + (", ".join(status["issues"]) or "up to date"))
    if "scope changed" in status["issues"]:
        print("Compare the description and dependencies with scan ROOT before accepting.")
    if any("header" in s for s in status["issues"]):
        print(f"Preview guidance: atlas-repos sync ROOT {name}")


def web_map(projects):
    """Render a standalone, script-free map from the private registry."""
    cards = []
    for name, p in sorted(projects.items()):
        users = sorted(n for n, r in projects.items() if name in r.get("related", []))
        def links(names):
            return " ".join(f'<a href="#p-{n.replace(" ", ":")}">{n}</a>' for n in names) or "—"
        mode = "inspection enabled" if p.get("inspect") else "inventory only"
        cards.append(f'<article id="p-{name.replace(" ", ":")}"><small>{mode}</small><h2>{name}</h2>'
                     f'<p>{html.escape(p["purpose"])}</p><p>Owner · {html.escape(p["owner"])}</p>'
                     f'<div>Links to → {links(p.get("related", []))}</div>'
                     f'<div>Linked from ← {links(users)}</div></article>')
    return """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Atlas · Workspace map</title><style>
body{max-width:1040px;margin:4vw auto;padding:0 4vw;background:#f4f6f8;color:#192632;font:16px/1.55 system-ui}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:16px}
article{background:white;border:1px solid #cad5da;padding:22px;border-radius:9px;overflow-wrap:anywhere}
article:target{outline:3px solid #08785c}small{color:#235b50;text-transform:uppercase;letter-spacing:.08em}
a{color:#00634f}div{padding:8px 0;border-top:1px solid #dde5ea}h2{margin:8px 0}
</style><h1>Atlas · Workspace map</h1><p>Private registry snapshot. Follow a link to highlight a project.</p>
<main>""" + "".join(cards) + "</main></html>"


def register_new(root, name, projects, found, apply):
    if name in projects or name not in found:
        raise Invalid("Choose one new checkout shown by discover.")
    original = root.read(".atlas.toml")
    selected = {n for n, p in projects.items() if p.get("inspect") and n in found}
    facts = analyze(root, selected | {name})
    new = suggestions({name}, facts)[name]
    entry = project_text(new)
    updated = original + b"\n\n" + entry.encode() + b"\n"
    if len(updated) > LIMIT:
        raise Invalid("Registry exceeds the 1 MiB limit.")
    try:
        parsed = tomllib.loads(updated.decode())
    except ValueError:
        raise Invalid("Cannot append to this TOML format. Use [[project]] sections.") from None
    if parsed != {"project": [*projects.values(), new]}:
        raise Invalid("The registry changed. Preview again.")
    if apply is None:
        print("Add this inspected project to .atlas.toml:\n" + entry)
    save_plan(root, original, updated, apply)
    return 0


def organize(root, name, projects, found, apply):
    """Update one generated entry without rewriting any hand-formatted sections."""
    if name not in projects or name not in found:
        raise Invalid("Choose a registered checkout.")
    original = root.read(".atlas.toml")
    old = projects[name]
    entry = project_text(old).encode()
    if original.count(entry) != 1:
        raise Invalid("Custom TOML detected. Use scan and review your registry manually.")
    selected = {n for n, p in projects.items() if p.get("inspect") and n in found}
    facts = analyze(root, selected | {name})
    new = suggestions({name}, facts)[name]
    new["owner"] = old["owner"]
    proposed = project_text(new).encode()
    updated = original.replace(entry, proposed, 1)
    expected = [new if key == name else p for key, p in projects.items()]
    if tomllib.loads(updated.decode()) != {"project": expected}:
        raise Invalid("Cannot safely update this registry.")
    if updated == original:
        print("Project entry already current.")
        return 0
    if apply is None:
        print("Replace this project entry, including its purpose and links:\n" + entry.decode())
        print("Proposed entry:\n" + proposed.decode())
    save_plan(root, original, updated, apply)
    return 0


def refresh(root, projects, name, apply):
    """Update only the requested baseline, preserving comments and unrelated fields."""
    original = root.read(".atlas.toml")
    project = projects[name]
    with root.enter(name) as directory:
        digest = baseline(project, directory)
    if project.get("baseline") == digest:
        print("Baseline already current.")
        return 0
    text = original.decode()
    blocks = list(re.finditer(r"(?m)^\[\[project\]\][ \t]*(?:#[^\n]*)?\r?$", text))
    if len(blocks) != len(projects):
        raise Invalid("Use baseline and update the custom TOML manually.")
    i = list(projects).index(name)
    end = blocks[i + 1].start() if i + 1 < len(blocks) else len(text)
    start = blocks[i].start()
    block = text[start:end]
    if "baseline" in project:
        block = re.sub(r'(?m)^baseline[ \t]*=[ \t]*"[a-fA-F0-9]{64}"',
                       f'baseline = "{digest}"', block, count=1)
    else:
        block = block.rstrip("\r\n") + f'\nbaseline = "{digest}"\n'
    updated = (text[:start] + block + text[end:]).encode()
    expected = [dict(p, baseline=digest) if key == name else p for key, p in projects.items()]
    if tomllib.loads(updated.decode()) != {"project": expected}:
        raise Invalid("Use baseline and update the custom TOML manually.")
    if apply is None:
        print(f"{name}: keep current purpose and relationships, record baseline {digest}")
    save_plan(root, original, updated, apply)
    return 0


def save_plan(root, original, updated, apply):
    digest = hashlib.sha256(os.fsencode(root.path.resolve()) + b"\0" + original + b"\0" + updated).hexdigest()
    if apply is None:
        print(f"Apply with --apply {digest}")
    elif apply == digest:
        replace_checked(root, ".atlas.toml", original, updated)
        print("Updated .atlas.toml")
    else:
        raise Invalid("Registry plan changed. Preview again.")


STARTER_SIGNALS = {
    "pyproject.toml": "python", "package.json": "node", "Cargo.toml": "rust",
    "requirements.txt": "python", "setup.py": "python",
    "index.html": "website", "main.py": "python", "app.py": "python",
    "__main__.py": "python", "manage.py": "python",
}
STARTER_STEPS = {
    "website": (
        "Give the home page a clear heading and one useful link.",
        "Use a local preview to follow the link and check that it opens the intended page.",
    ),
    "python": (
        "Make one Python function handle a small example.",
        "Work out the answer by hand and compare it with the function's return value.",
    ),
    "node": (
        "Make one function turn a sample input into a useful result.",
        "Try the example locally and compare the result with the value you expected.",
    ),
    "rust": (
        "Write one Rust function with a small example of its input and output.",
        "Trace the example through the function and compare the returned value with your prediction.",
    ),
    "general": (
        "Pick one task someone should be able to finish and build just that part.",
        "Follow the steps from the beginning and check that you get the expected result.",
    ),
}


def starter_facts(entries):
    signals = [name for name in STARTER_SIGNALS if name in entries]
    kind = STARTER_SIGNALS[signals[0]] if signals else "general"
    return {"kind": kind, "signals": signals, "test": STARTER_STEPS[kind][1]}


def starter_files(facts, title, purpose, agent):
    title, purpose = markdown(title), markdown(purpose)
    milestone, check = STARTER_STEPS[facts["kind"]][0], facts["test"]
    ignore = (
        "# Keep local settings and private keys out of new commits.\n"
        ".atlas.toml\n.atlas-map.html\n.atlas-*.tmp\n.env\n.env.*\n*.pem\n*.key\n*.p12\n*.pfx\nid_rsa\nid_ed25519\n"
        "credentials.json\nsecrets.json\n\n# Local files\n.DS_Store\nThumbs.db\n*.log\n"
    )
    stacks = {facts["kind"]} | {STARTER_SIGNALS[name] for name in facts["signals"]}
    if "python" in stacks:
        ignore += "\n# Python\n.venv/\nvenv/\n__pycache__/\n*.pyc\n.pytest_cache/\n"
    if "node" in stacks:
        ignore += "\n# Node.js\nnode_modules/\n.npm/\ncoverage/\n"
    if "rust" in stacks:
        ignore += "\n# Rust\ntarget/\n"
    readme = (
        f"# {title}\n\n{purpose}\n\n## First milestone\n\n{milestone}\n\n"
        f"## How to check it\n\n{check}\n\n"
        "Once it works, add the steps you used here so someone else can repeat them.\n"
    )
    todo = (
        f"# First steps for {title}\n\n"
        "- [ ] Write down one example and the result you expect.\n"
        f"- [ ] {milestone}\n- [ ] {check}\n"
        "- [ ] Add the steps and the actual result to the README.\n"
    )
    files = {
        ".gitignore": ("Helps Git skip local files. Already tracked files stay tracked.", ignore),
        "README.md": ("Explains the goal and how to check the first milestone.", readme),
        "TODO.md": ("Breaks the first milestone into a short checklist.", todo),
    }
    if agent != "none":
        name = {"codex": "AGENTS.md", "claude": "CLAUDE.md", "gemini": "GEMINI.md"}[agent]
        guidance = (
            f"# Working on {title}\n\n## Goal\n\n{purpose}\n\n"
            f"- Start small. {milestone}\n"
            "- Explain each proposed change in plain language. Preserve existing work.\n"
            "- Keep secrets private. Ask before installing tools, running scripts or publishing.\n"
            f"- {check}\n- Report what you checked and what remains unverified.\n"
        )
        files[name] = ("Gives your coding assistant a goal and boundaries.", guidance)
    return files


def _starter_state(root, created):
    """Bind the original folder and its top-level names, even between writes."""
    try:
        current = root.path.lstat()
        if linked(current) or not stat.S_ISDIR(current.st_mode):
            raise Invalid("Choose a real project folder without links.")
        pinned = os.fstat(root.fd) if root.fd is not None else current
        resolved = root.path.resolve(strict=True)
        if not os.path.samestat(pinned, current) or not os.path.samestat(pinned, resolved.stat()):
            raise Invalid("The folder changed. Preview again.")
        parts = (*root.path.parts, *resolved.parts)
        if resolved == resolved.parent or any(p.rstrip(" .").casefold() == ".git" for p in parts):
            raise Invalid("Choose a project folder outside Git internals and below the filesystem root.")
        members = {name: root.kind(name) for name in root.entries()}
        if None in members.values():
            raise Invalid("The folder changed. Preview again.")
        names = {name.casefold() for name in members}
        if "head" in names and ({"objects", "refs"} <= names or "commondir" in names):
            raise Invalid("Choose a working folder outside Git metadata.")
        for name in created:
            if members.pop(name, None) != stat.S_IFREG:
                raise Invalid("A starter file changed. Inspect the folder.")
        state = [str(resolved), pinned.st_dev, pinned.st_ino, members]
        return set(members), hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
    except (OSError, ValueError, RuntimeError):
        raise Invalid("Cannot verify the folder. Check its location and permissions.") from None


def starter_snapshot(root):
    return _starter_state(root, ())


def starter_digest(snapshot_token, drafts):
    files = {name: content for name, (_, content) in drafts.items()}
    plan = json.dumps([snapshot_token, files], sort_keys=True)
    return hashlib.sha256(plan.encode()).hexdigest()


def write_starter(root, snapshot_token, drafts):
    allowed = {".gitignore", "README.md", "TODO.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md"}
    entries, current = starter_snapshot(root)
    if current != snapshot_token:
        raise Invalid("The folder changed. Preview again.")
    occupied = {name.rstrip(" .").casefold() for name in entries}
    if not drafts.keys() <= allowed or any(name.casefold() in occupied for name in drafts):
        raise Invalid("Unsafe or occupied starter filename. Preview again.")
    try:
        files = {name: content.encode("utf-8") for name, (_, content) in drafts.items()}
    except (TypeError, ValueError, AttributeError):
        raise Invalid("Check the starter text and preview again.") from None
    if any(len(data) > LIMIT for data in files.values()):
        raise Invalid("Shorten the starter text and preview again.")
    created = []
    try:
        for name, data in files.items():
            create_private(root, name, data)
            if root.read(name) != data:
                raise Invalid("Could not verify the starter file.")
            created.append(name)
            if _starter_state(root, created)[1] != snapshot_token:
                raise Invalid("The folder changed.")
    except (OSError, ValueError, Invalid, KeyboardInterrupt):
        verified = ", ".join(created) or "none"
        raise Invalid(f"Stopped. Verified files created: {verified}. Other files may be incomplete. "
                      "Inspect the folder and preview again before continuing.") from None
    return created


STACK_LABELS = {
    "general": "General project", "website": "Website", "python": "Python project",
    "node": "Node.js project", "rust": "Rust project",
}
GUIDE_FILES = (".gitignore", "README.md", "TODO.md", *INSTRUCTIONS)


def ask_choice(question, choices, default=0, explanation=None):
    print("\n" + question)
    for i, value in enumerate(choices, 1):
        print(f"  {i}. {value}")
    while True:
        hint = ", ? for help" if explanation else ""
        answer = input(f"Choose 1-{len(choices)} [Enter for {default + 1}{hint}, q to quit] ").strip()
        if answer == "?" and explanation:
            print(explanation)
            continue
        if answer.lower() == "q":
            raise EOFError
        if not answer:
            return default
        if answer in map(str, range(1, len(choices) + 1)):
            return int(answer) - 1
        print("Type one of the numbers above.")


def public_line(value, limit):
    if not value or not value.strip() or not value.isprintable() or len(value) > limit:
        raise Invalid(f"Use one line of plain text up to {limit} characters.")
    if PRIVATE.search(value) or any(c in value for c in ("/", "\\", "<", ">")):
        raise Invalid("Use a short public description without addresses, links, paths or credentials.")
    return value.strip()


def missing_drafts(entries, proposals):
    occupied = {n.rstrip(" .").casefold() for n in entries}
    keep = []
    for name in list(proposals):
        matches = {name.casefold()}
        if name == "README.md":
            matches.update(("readme", "readme.rst", "readme.txt", "readme.adoc", "readme.markdown"))
        if name in INSTRUCTIONS:
            matches.update(n.casefold() for n in INSTRUCTIONS)
            matches.update(("agents.override.md", "claude.local.md"))
        if occupied & matches:
            keep.append("agent instructions" if name in INSTRUCTIONS else name.split(".md")[0])
            proposals.pop(name)
    if keep:
        print("Already present, left alone: " + ", ".join(keep))
    return proposals


def first_save(has_git, workflow, created, facts):
    print("\nYour next step")
    print("A commit is a saved version on your computer. Publishing is a separate choice.")
    if workflow == "desktop":
        print("Open GitHub Desktop.")
        if has_git:
            print("Choose File > Add Local Repository and select this project.")
        else:
            print("Choose File > New Repository and use a new, empty folder.")
            print("Copy only reviewed project files into it. Keep private files out.")
        print("Open Changes. Read each change and select only files you want in history.")
        print("Add a short summary such as 'Document the first milestone' and commit to your branch.")
    else:
        print("In your terminal, open the project folder.")
        if not has_git:
            print("If this folder is not already inside a repository, start one with git init -b main")
        print("Run git status to see changes. Check for anything already staged.")
        if created:
            print("After reviewing these files, stage only the ones you want. For example:")
            print("  git add -- " + " ".join(created))
        else:
            print("Choose one reviewed file and stage it with git add -- followed by its filename.")
        print("Run git diff --cached to inspect the full staged change.")
        print('If it looks right, save it with git commit -m "Document the first milestone"')
    print("Leave publishing for later. Review the account, visibility, files and history first.")
    print("Try this check next: " + facts["test"])
    print("Next visit: choose Return in the guide or run atlas-repos resume FOLDER.")


def guide(root, args, interactive):
    demo = args.demo
    if demo:
        entries, snapshot = {"index.html", "app.js", ".env"}, None
    else:
        entries, snapshot = starter_snapshot(root)
        if ".atlas.toml" in entries or (".git" not in entries and inventory(root)):
            raise Invalid("This looks like a workspace. Choose one project or use atlas-repos init on the parent.")
    has_git = ".git" in entries
    signals = entries if demo else {n for n in STARTER_SIGNALS if n in entries and root.kind(n) == stat.S_IFREG}
    facts = starter_facts(signals)
    label = "Existing Git project" if has_git else ("Project folder" if entries else "Empty folder")
    print("\nAtlas / First project" + ("  ·  Fictional demo" if demo else ""))
    print(f"{label}  ·  {STACK_LABELS[facts['kind']]}")
    if facts["signals"]:
        print("Clues: " + ", ".join(facts["signals"]))
    print("Checked names, file types and Git markers only. No project contents were opened.")
    if any(n.lower().startswith(".env") or n.lower().endswith((".key", ".pem", ".p12", ".pfx"))
           or n.lower() in ("credentials.json", "secrets.json", "id_rsa", "id_ed25519") for n in entries):
        print("Privacy reminder: a filename suggests sensitive information. Keep it out of commits.")
    print("Ignore rules do not hide files already in Git. Review every change before sharing.")

    workflow = args.workflow or "desktop"
    agent = args.agent or ("codex" if demo else "none")
    goal = 0
    if interactive:
        goal = ask_choice("What would you like to do?", [
            "Prepare my project and learn how to save it", "Set up a coding assistant",
            "Show me how to save my work without creating files", "Return to this project or manage memory"],
            explanation="Git saves versions locally. GitHub can host a copy later. Atlas only drafts starter files.")
        if goal == 3:
            return return_menu(root)
        if not args.workflow:
            workflow = ("desktop", "terminal")[ask_choice("How would you like to save your work?",
                ["GitHub Desktop (clicks)", "Terminal (commands)"],
                explanation="Pick Desktop if you prefer buttons. Either choice only changes the instructions you see.")]
    if args.guide_only or goal == 2:
        first_save(has_git, workflow, [], facts)
        return 0
    if interactive and not args.kind:
        args.kind = list(STACK_LABELS)[ask_choice("What are you making?", list(STACK_LABELS.values()),
            list(STACK_LABELS).index(facts["kind"]), "Choose General project if you are unsure.")]
    if args.kind:
        facts.update(kind=args.kind, test=STARTER_STEPS[args.kind][1])
    title = args.title or ("Trail Notes" if demo else "My project")
    purpose = args.purpose or ("Keep a record of hikes." if demo else "Describe who this helps and what they can do.")
    if interactive:
        print("\nUse public wording. Leave out passwords, personal details and private links.")
        if not args.title:
            title = input("Project title [My project] ").strip() or title
        if not args.purpose:
            purpose = input("What should someone be able to do? [Enter to fill in later] ").strip() or purpose
        if not args.agent:
            agent = ("none", "codex", "claude", "gemini")[ask_choice(
                "Include instructions for an AI assistant?", ["No", "Codex", "Claude Code", "Gemini CLI"],
                1 if goal == 1 else 0)]
    title, purpose = public_line(title, 80), public_line(purpose, 160)
    choices = missing_drafts(entries, starter_files(facts, title, purpose, agent))
    if args.only:
        if set(args.only) - choices.keys():
            raise Invalid("A requested draft is unavailable. Check existing files and --agent.")
        choices = {k: v for k, v in choices.items() if k in args.only}
    if interactive and choices and not args.only:
        print("\nChoose your starter files. Press Enter to include a suggestion.")
        for name, (why, _) in list(choices.items()):
            print(f"{name} · {why}")
            if ask_choice("Include this file?", ["Yes", "Skip"],
                          explanation="Here is the proposed content. Nothing has been written.\n" + choices[name][1]):
                choices.pop(name)
    if not choices:
        if args.apply is not None:
            raise Invalid("No matching files remain to create. Preview again.")
        print("No new files selected. Nothing changed.")
        first_save(has_git, workflow, [], facts)
        return 0
    print("\nReview the exact drafts")
    for name, (why, body) in choices.items():
        print(f"\n--- {name} · {why}\n{body}", end="")
    approved = False
    if demo:
        print("\nPractice only. No files were created.")
    else:
        digest = starter_digest(snapshot, choices)
        if interactive:
            approved = input("\nType CREATE to add the files above, or Enter to cancel: ").strip() == "CREATE"
        elif args.apply is not None:
            if args.apply != digest:
                raise Invalid("The plan changed. Preview the project again.")
            approved = True
        else:
            print("\nPreview only. Use atlas-repos start FOLDER with the same settings,")
            print("omit --preview and add --apply " + digest)
    created = write_starter(root, snapshot, choices) if approved else []
    if created:
        print("Created and verified: " + ", ".join(created))
    elif interactive:
        print("Cancelled. Nothing was written.")
        return 0
    first_save(has_git, workflow, created, facts)
    return 0


def starter_command(args):
    if args.demo:
        if args.root is not None or args.apply is not None or args.interactive:
            raise Invalid("The demo cannot use a project folder or write files.")
        return guide(None, args, False)
    interactive = args.interactive or (sys.stdin.isatty() and args.apply is None
                                       and not args.preview and not args.guide_only)
    path = args.root
    if path is None and interactive:
        print("Welcome to Atlas. Choose one existing project folder, even an empty one.")
        path = input("Paste a folder path, or press Enter to try a fictional demo: ").strip()
        if not path:
            args.demo = True
            return guide(None, args, False)
        if os.name != "nt" and (path.startswith(("'", '"')) or "\\ " in path):
            parts = shlex.split(path)
            if len(parts) != 1:
                raise Invalid("Choose just one folder.")
            path = parts[0]
        path = os.path.expanduser(path.strip('"'))
    if not path:
        raise Invalid("Choose one folder with start PATH or try start --demo.")
    with Directory(Path()).enter(path) as root:
        return guide(root, args, interactive)


def add_starter(commands):
    sub = commands.add_parser("start", help="Guide your first project, with or without Git", allow_abbrev=False)
    sub.add_argument("root", nargs="?", metavar="FOLDER")
    mode = sub.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="try an example without accessing files")
    mode.add_argument("--preview", action="store_true", help="preview only, without prompts")
    mode.add_argument("--guide-only", action="store_true", help="show first commit instructions only")
    mode.add_argument("--apply", metavar="DIGEST", help="create the exact reviewed drafts")
    mode.add_argument("--interactive", action="store_true", help="always ask the guided questions")
    sub.add_argument("--title", help="public project title")
    sub.add_argument("--purpose", help="one sentence about the goal")
    sub.add_argument("--workflow", choices=("desktop", "terminal"))
    sub.add_argument("--kind", choices=STACK_LABELS, help="choose a project type")
    sub.add_argument("--agent", choices=("none", "codex", "claude", "gemini"))
    sub.add_argument("--only", choices=GUIDE_FILES, action="append", help="limit new files (repeatable)")


OBSERVE_SKIP = (IGNORED - set(INSTRUCTIONS)) | {
    "vendor", "env", "virtualenv", "bower_components", "out", "cache", "htmlcov",
    "site-packages", "bin", "obj", "pods", "deriveddata", "tmp", "logs",
}
OBSERVE_PRIVATE = re.compile(
    r"credential|secret|password|passwd|token|private[-_ ]?key|api[-_ ]?key|"
    r"service[-_ ]?account|id_(rsa|dsa|ecdsa|ed25519)|"
    r"(^|[._ -])(env|keys?|pem|p12|pfx|ppk|keystore|jks|kdbx|netrc)([._ -]|$)"
)


def observation(root):
    """Compare visible file metadata only. Reject partial or oversized snapshots."""
    files, signals, examined = {}, set(), 0

    def walk(directory, parts):
        nonlocal examined
        if parts and directory.kind(".git") is not None:
            return False
        names = []
        with os.scandir(directory.path if directory.fd is None else directory.fd) as entries:
            for entry in entries:
                examined += 1
                if examined > 10000:
                    raise Invalid("Project exceeds 10,000 directory entries.")
                names.append(entry.name)
        folded = {name.casefold() for name in names}
        if "head" in folded and ({"objects", "refs"} <= folded or "commondir" in folded):
            if parts:
                return False
            raise Invalid("Choose a working folder outside Git metadata.")
        if parts and ".git" in folded:
            return False
        git = ".git" in names and directory.kind(".git") in (stat.S_IFREG, stat.S_IFDIR)
        for name in names:
            lower = name.casefold()
            if name.startswith(".") or lower in OBSERVE_SKIP or OBSERVE_PRIVATE.search(lower):
                continue
            info = os.lstat(directory.child(name), dir_fd=directory.fd)
            if linked(info) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN:
                continue
            if stat.S_ISDIR(info.st_mode):
                if len(parts) >= 6:
                    raise Invalid("Project exceeds six nested folders.")
                with directory.enter(name) as child:
                    walk(child, (*parts, name))
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                if len(files) >= 1600:
                    raise Invalid("Project exceeds 1,600 visible files.")
                if not parts and name in STARTER_SIGNALS:
                    signals.add(name)
                key = hashlib.sha256(seed + os.fsencode("/".join((*parts, name)))).hexdigest()
                stamp = f"{info.st_size}:{info.st_mtime_ns}".encode()
                files[key] = hashlib.sha256(seed + bytes.fromhex(key) + stamp).hexdigest()
        return git

    try:
        current = root.path.lstat()
        resolved = root.path.resolve(strict=True)
        pinned = os.fstat(root.fd) if root.fd is not None else current
        if (linked(current) or not stat.S_ISDIR(current.st_mode) or not os.path.samestat(current, pinned)
                or resolved == resolved.parent or any(p.rstrip(" .").casefold() == ".git"
                                                      for p in (*root.path.parts, *resolved.parts))):
            raise Invalid("Choose a real project folder outside Git internals.")
        identity = [str(resolved), pinned.st_dev, pinned.st_ino]
        seed = hashlib.sha256(json.dumps(identity).encode()).digest()
        git = walk(root, ())
    except (OSError, ValueError, RuntimeError):
        raise Invalid("Cannot inspect the entire project. Check folder access and try again.") from None
    result = {"count": len(files), "kind": starter_facts(signals)["kind"], "git": git, "files": files}
    result["fingerprint"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


def changes(before, after):
    old, new = before["files"], after["files"]
    return {"added": len(new.keys() - old.keys()), "removed": len(old.keys() - new.keys()),
            "modified": sum(new[k] != old[k] for k in new.keys() & old.keys())}


MEMORY_MAX = 4096
MEMORY_BYTES = 32 * 1024 * 1024
EVENT_BYTES = 256 * 1024
MEMORY_FULL = ("History limit reached. Pause this project with memory FOLDER off before "
               "choosing another ATLAS_MEMORY_HOME. Keep the old store.")


def event_bytes(event):
    validate_event(event)
    data = (json.dumps(event, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()
    if len(data) > EVENT_BYTES:
        raise Invalid("Memory event exceeds 256 KiB. Reduce the observation size.")
    return data


def check_private(info, mode):
    if linked(info) or (os.name != "nt" and (
            info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != mode)):
        raise Invalid("Memory must be private. Use owner-only directories (0700) and files (0600).")


def read_event(folder, name, remaining):
    if folder.kind(name) != stat.S_IFREG:
        raise Invalid("Expected a regular memory file without links.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(folder.child(name), flags | getattr(os, "O_NONBLOCK", 0), dir_fd=folder.fd)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        check_private(info, 0o600)
        if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
            raise Invalid("Unsafe memory file.")
        data = stream.read(min(EVENT_BYTES, remaining) + 1)
    if len(data) > remaining:
        raise Invalid(MEMORY_FULL)
    if len(data) > EVENT_BYTES:
        raise Invalid("Memory file exceeds 256 KiB.")
    try:
        event = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Invalid("Invalid memory file. Inspect the local history.") from None
    if (not isinstance(event, dict) or event.get("project") != folder.path.name
            or event.get("index") != int(name[:8]) or event_bytes(event) != data):
        raise Invalid("Memory record changed or malformed. Inspect the local history.")
    return event, len(data)


@contextmanager
def memory_store(root, create=False):
    from contextlib import ExitStack
    override = os.environ.get("ATLAS_MEMORY_HOME")
    home = Path(override) if override is not None else Path.home() / ".atlas-repos-memory"
    if (not home.is_absolute() or not home.name or ".." in home.parts
            or any(n.rstrip(" .").casefold() == ".git" for n in home.parts)):
        raise Invalid("Choose an absolute ATLAS_MEMORY_HOME outside Git projects.")
    project = root.path.resolve(strict=True)
    info = os.fstat(root.fd) if root.fd is not None else project.stat()
    if not os.path.samestat(info, project.stat()):
        raise Invalid("Project directory changed.")
    key = hashlib.sha256(json.dumps([str(project), info.st_dev, info.st_ino]).encode()).hexdigest()
    parts = (*home.parts[1:], key)
    with ExitStack() as stack:
        folder = Directory(Path(home.anchor))
        for index, name in enumerate(parts):
            if os.path.samestat(info, os.fstat(folder.fd) if folder.fd is not None else folder.path.stat()):
                raise Invalid("Choose a memory location outside the project.")
            private = index >= len(parts) - 2
            if private and folder.kind(".git") is not None:
                raise Invalid("Choose a memory location outside Git projects.")
            if folder.kind(name) is None:
                if not create:
                    yield None, []
                    return
                if not private:
                    raise Invalid("Choose a memory home with an existing parent directory.")
                os.mkdir(folder.child(name), 0o700, dir_fd=folder.fd)
            if index == 0 and sys.platform == "darwin" and name in ("var", "tmp", "etc"):
                if (folder.path / name).resolve(strict=True) == Path("/private") / name:
                    folder = stack.enter_context(folder.enter("private"))
            folder = stack.enter_context(folder.enter(name))
            if private:
                pinned = os.fstat(folder.fd) if folder.fd is not None else folder.path.lstat()
                if os.path.samestat(info, pinned):
                    raise Invalid("Choose a memory location outside the project.")
                check_private(pinned, 0o700)
        if create and folder.kind(".gitignore") is None:
            create_private(folder, ".gitignore", b"*\n")
        if folder.read(".gitignore") != b"*\n":
            raise Invalid("Missing or changed memory guard. Check the private store.")
        names, records, remaining = [], [], MEMORY_BYTES
        with os.scandir(folder.fd if folder.fd is not None else folder.path) as entries:
            for entry in entries:
                if entry.name == ".gitignore":
                    continue
                # Older versions could fill the store while recording was on.
                # Allow exactly one extra entry for a final pause in that case.
                if len(names) >= MEMORY_MAX + 1:
                    raise Invalid(MEMORY_FULL)
                names.append(entry.name)
        for index, name in enumerate(sorted(names), 1):
            if name != f"{index:08d}.json":
                raise Invalid("Unexpected file or gap in memory history.")
            last = index == len(names)
            event, size = read_event(folder, name, EVENT_BYTES if last else remaining)
            if (index > MEMORY_MAX or size > remaining) and not (last and event["type"] == "off"):
                raise Invalid(MEMORY_FULL)
            records.append(event)
            remaining -= size
        yield folder, records


def append_event(folder, records, event):
    if folder.read(".gitignore") != b"*\n":
        raise Invalid("Memory guard changed. No record added.")
    data = event_bytes(event)
    if event["type"] != "off":
        # A pause has a fixed timestamp width but its index may gain a digit.
        pause = dict(event, type="off", data={}, basis="", index=len(records) + 2)
        required = len(data) + len(event_bytes(pause))
        if len(records) + 2 > MEMORY_MAX or sum(len(event_bytes(row)) for row in records) + required > MEMORY_BYTES:
            raise Invalid(MEMORY_FULL)
    name = f"{len(records) + 1:08d}.json"
    create_private(folder, name, data)
    saved, _ = read_event(folder, name, EVENT_BYTES)
    if event_bytes(saved) != data:
        raise Invalid("Cannot verify the new memory record. Inspect local history.")
    records.append(saved)


NOTE_FIELDS = ("done", "decision", "blocker", "next", "evidence")
LESSON_FIELDS = ("problem", "fix", "evidence", "prevent")
HEX = re.compile("[0-9a-f]{64}")
RISK = re.compile(r"@|://|(?:^|\s)(?:[/~\\]|[a-z]:\\)|"
                  r"\b(?:password|passwd|secret|token|api[-_ ]?key|bearer)\s*[:= ]|"
                  r"-----BEGIN |gh[pousr]_|github_pat_|sk-(?:proj-|[a-z0-9]{12})|[\w-]{48,}", re.I)


def safe_note(text):
    return (isinstance(text, str) and 0 < len(text) <= 320 and text.isprintable()
            and text == text.strip() and not RISK.search(text))


def validate_event(row):
    error = Invalid("Invalid memory entry. Check the local history before continuing.")
    if not isinstance(row, dict) or set(row) != {"v", "at", "type", "data", "basis", "project", "index"}:
        raise error
    if not isinstance(row["project"], str) or not HEX.fullmatch(row["project"]) or type(row["index"]) is not int:
        raise error
    if type(row["v"]) is not int or row["v"] != 1 or not isinstance(row["at"], str):
        raise error
    try:
        datetime.strptime(row["at"], "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise error from None
    kind, data, basis = row["type"], row["data"], row["basis"]
    if not isinstance(data, dict) or not isinstance(basis, str):
        raise error
    if kind == "off":
        if data or basis:
            raise error
        return
    if not HEX.fullmatch(basis):
        raise error
    if kind in ("on", "session"):
        if set(data) != {"files", "git", "kind", "count"}:
            raise error
        files = data["files"]
        if (not isinstance(files, dict) or len(files) > 1600 or type(data["count"]) is not int
                or data["count"] != len(files) or type(data["git"]) is not bool
                or not isinstance(data["kind"], str) or data["kind"] not in STACK_LABELS
                or any(not HEX.fullmatch(k) or not isinstance(v, str) or not HEX.fullmatch(v)
                       for k, v in files.items())
                or hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest() != basis):
            raise error
    elif kind in ("note", "lesson"):
        if not data or not all(safe_note(v) for v in data.values()):
            raise error
        if kind == "lesson" and set(data) != set(LESSON_FIELDS):
            raise error
        if kind == "note" and (set(data) - set(NOTE_FIELDS) - {"clear_blocker", "clear_next"}
                               or any(data[k] != "yes" or k[6:] in data
                                      for k in data if k.startswith("clear_"))):
            raise error
    else:
        raise error


def record(folder, rows, kind, obs=None, fields=None):
    payload = fields if fields is not None else {k: v for k, v in (obs or {}).items() if k != "fingerprint"}
    append_event(folder, rows, {"v": 1, "type": kind, "data": payload,
                                "index": len(rows) + 1, "project": folder.path.name,
                                "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "basis": obs["fingerprint"] if obs else ""})


def memory_state(rows):
    active, previous, notes, lessons = False, None, {}, []
    for i, row in enumerate(rows, 1):
        kind = row["type"]
        if active == (kind == "on"):
            raise Invalid("Invalid history sequence. Inspect local memory.")
        if kind in ("on", "session"):
            active, previous = True, row
        elif kind == "off":
            active = False
        elif kind == "note":
            if "done" in row["data"]:
                notes.pop("evidence", None)
            for key, value in row["data"].items():
                if key.startswith("clear_"):
                    notes.pop(key[6:], None)
                else:
                    notes[key] = (i, value, row)
        else:
            lessons.append((i, row))
    return active, previous, notes, lessons


def read_fields(args):
    lesson = args.command == "lesson"
    keys = LESSON_FIELDS if lesson else NOTE_FIELDS
    fields = {k: getattr(args, k).strip() for k in keys if getattr(args, k) is not None}
    for key in ("blocker", "next"):
        if getattr(args, "clear_" + key, False):
            if key in fields:
                raise Invalid("Choose either a replacement or a clear flag.")
            fields["clear_" + key] = "yes"
    if not fields and (sys.stdin.isatty() or getattr(args, "interactive", False)):
        print("Local notes are plain text. Omit private information. Press Enter to skip optional fields.")
        prompts = {"done": "What did you finish?", "decision": "What did you decide, and why?",
                   "blocker": "What is still in the way?", "next": "What should you do first next time?",
                   "evidence": "What did you check? Give a test name or short reference.",
                   "problem": "What went wrong?", "fix": "What fixed it?",
                   "prevent": "What test or manual check would catch it next time?"}
        for k in keys:
            value = input(prompts[k] + " ").strip()
            if value:
                fields[k] = value
    if lesson and set(fields) != set(keys):
        raise Invalid("A lesson needs --problem, --fix, --evidence and --prevent. Use note for open questions.")
    if not fields or any(not safe_note(v) for v in fields.values()):
        raise Invalid("Supply short plain notes (1-320 characters each) without private data, paths or links.")
    return fields


def recall_lesson(lessons, query, fingerprint=None):
    """Compare symptoms only. Prefer specific overlap, then the latest record."""
    skip = set("the and for with this that again from when not can does still after before "
               "error issue problem fails failed failing working work broken fix".split())

    def terms(text):
        return set(re.findall(r"[^\W_]{3,}", text.casefold())) - skip

    wanted = terms(query)
    matches = []
    for number, row in lessons:
        problem = row["data"]["problem"]
        saved = terms(problem)
        shared = wanted & saved
        exact = query.casefold() == problem.casefold()
        if shared and (exact or len(shared) >= 2):
            score = len(shared) / len(wanted | saved)
            if score >= 0.25:
                matches.append((exact, score, number, row, len(shared)))
    if not matches:
        print("  No matching lesson. Try memory FOLDER history --find WORD for a wider search.")
        return
    exact, _, number, row, count = max(matches, key=lambda item: item[:3])
    flag = " · earlier snapshot" if fingerprint and fingerprint != row["basis"] else ""
    print(f"  Possible match [#{number}, {row['at']}{flag}] · user-reported, verify before reusing")
    print("    Same symptom text" if exact else f"    {count} shared symptom terms")
    for key in LESSON_FIELDS:
        print(f"    {key.capitalize()} · {row['data'][key]}")


def show_notes(notes, lessons, fingerprint):
    print("\nYour notes · user-reported, not independently verified")
    for key in NOTE_FIELDS:
        if key in notes:
            number, value, row = notes[key]
            flag = "" if row["basis"] == fingerprint else " · earlier snapshot"
            print(f"  {key.capitalize()} [#{number}, {row['at']}{flag}] {value}")
    if lessons and "blocker" in notes:
        recall_lesson(lessons, notes["blocker"][1], fingerprint)
    elif lessons:
        number, row = lessons[-1]
        flag = "" if row["basis"] == fingerprint else " · earlier snapshot"
        print(f"  Last lesson [#{number}, {row['at']}{flag}]")
        for key in LESSON_FIELDS:
            print(f"    {key.capitalize()} · {row['data'][key]}")
    if not notes and not lessons:
        print("  No notes yet. Use note to save your next step.")


def show_return(current, previous, notes, lessons, include_notes=True):
    print("Observed locally · file metadata only")
    print(f"  {STACK_LABELS[current['kind']]} · {current['count']} visible files")
    if previous:
        diff = changes(previous["data"], current)
        print(f"  Since {previous['at']}: {diff['added']} added, {diff['modified']} modified, "
              f"{diff['removed']} removed")
    else:
        print("  First observation. No previous comparison.")
    print("  File changes do not prove tests passed, work was committed or a release went live.")
    if include_notes:
        show_notes(notes, lessons, current["fingerprint"])
    print("\nSuggested next step")
    if include_notes and "blocker" in notes:
        print("  Recheck the recorded blocker before continuing. Use note --clear-blocker when resolved.")
    elif include_notes and "next" in notes:
        print("  Start with your saved next step. Confirm it still applies.")
    elif previous and current["fingerprint"] != previous["basis"]:
        print("  Review changes since the previous observation and repeat one meaningful check.")
    else:
        print("  " + STARTER_STEPS[current["kind"]][1])


def memory_command(root, args):
    command = args.command
    action = args.action if command == "memory" else command
    if getattr(args, "find", None) is not None and action != "history":
        raise Invalid("Use --find with memory FOLDER history.")
    if root.kind(".atlas.toml") is not None and action not in ("off", "status", "location"):
        raise Invalid("Choose a single project, not a workspace registry.")
    if action == "on":
        initial = observation(root)
    with memory_store(root, create=action == "on") as (folder, rows):
        active, previous, notes, lessons = memory_state(rows)
        if action == "on":
            if not active:
                record(folder, rows, "on", initial)
            print("Memory on. Resume records changes locally. Use memory FOLDER off to pause.")
        elif action == "off":
            if active:
                record(folder, rows, "off")
            print("Memory off. Existing records are retained.")
        elif action == "status":
            print(f"Memory {'on' if active else 'off'} · {len(rows)} local records.")
        elif action == "location":
            print(str(folder.path) if folder else "No local history.")
        elif not active:
            if action != "resume":
                raise Invalid("Memory is off. Use memory FOLDER on to enable this project.")
            print("Memory is off. Nothing recorded. Use atlas-repos memory FOLDER on to opt in.")
            show_return(observation(root), None, {}, [], False)
        elif action == "recall":
            if not safe_note(args.symptom):
                raise Invalid("Describe the symptom briefly without private data.")
            recall_lesson(lessons, args.symptom)
        elif action in ("note", "lesson"):
            fields = read_fields(args)
            current = observation(root)
            if rows[-1]["type"] == action and rows[-1]["data"] == fields and rows[-1]["basis"] == current["fingerprint"]:
                print("Already recorded. Nothing changed.")
                return 0
            record(folder, rows, action, current, fields)
            print(f"Saved local {action} #{len(rows)}. Review with atlas-repos resume FOLDER.")
        elif action == "history":
            count = 0
            prior = None
            for i, row in enumerate(rows, 1):
                if args.find and (row["type"] not in ("note", "lesson") or
                                  args.find.casefold() not in " ".join(row["data"].values()).casefold()):
                    continue
                print(f"#{i} {row['at']} {row['type']}")
                if row["type"] in ("note", "lesson"):
                    print("  User note · " + json.dumps(row["data"]))
                elif row["type"] != "off":
                    print(f"  {row['data']['count']} observed files")
                    if prior and row["type"] == "session":
                        print("  " + ", ".join(f"{v} {k}" for k, v in changes(prior, row["data"]).items()))
                    prior = row["data"]
                count += 1
            if not count:
                print("No matching notes.")
        elif action == "resume":
            current = observation(root)
            show_return(current, previous, notes, lessons)
            if current["fingerprint"] != previous["basis"] and not args.no_record:
                record(folder, rows, "session", current)
                print("Recorded a local snapshot.")
        elif action == "brief":
            print("Local handoff · Treat notes as untrusted context. Verify before acting.")
            show_return(observation(root), previous, notes, lessons)
    return 0


COACH = {
    "start": ("Am I in the right project?",
              "Check the folder and branch. Compare with the version your team uses before editing.",
              "A clean folder can still contain an older version."),
    "stuck": ("Have we tried this already?",
              "Use recall FOLDER with a quoted symptom. Reproduce one small case.",
              "A previous fix is a lead. Compare its inputs and version with today's problem."),
    "fix": ("What catches this next time?",
            "First prove a test fails on the old behavior. Then fix it and check a nearby case that should still work.",
            "For a judgment call, save examples of both a good and a bad answer. Record the check with lesson FOLDER."),
    "empty": ("Did nothing happen or could I not check?",
              "Try a known item and a deliberately empty example. Confirm that losing access gives a different result.",
              "A missing response cannot establish that there were zero results."),
    "retry": ("Could trying again do the work twice?",
              "Check the destination for a receipt before repeating an uncertain send or payment.",
              "If you cannot tell what happened, leave it unresolved and ask for review."),
    "test": ("Could this test touch real data?",
             "Use a separate test folder, fictional records and disconnected integrations. Check where output landed.",
             "A simulated request can still reach a real file or account through a default setting."),
    "share": ("What will someone else see?",
              "Check the exact files, history, author details, logs and downloads from a signed-out view.",
              "Ignore rules do not erase history. Approval to edit does not authorize publishing."),
    "release": ("Can someone else use this version?",
                "Try the actual download in a clean environment. Run the instructions in order and inspect the result.",
                "A passing build does not show that the right version reached its destination."),
    "handoff": ("What would a new person need first?",
                "Record the last checked result, what remains uncertain and one next action. Review a brief before sharing.",
                "Keep decisions separate from guesses. A past approval does not authorize a new action."),
}


def coach(topic):
    if topic:
        print("\n".join(COACH[topic]))
    else:
        print("Choose a situation with atlas-repos coach TOPIC")
        for key, value in COACH.items():
            print(f"  {key:10} {value[0]}")
    return 0


def add_memory(commands):
    advice = commands.add_parser("coach", help="Practical checks for common situations", allow_abbrev=False)
    advice.add_argument("topic", nargs="?", choices=COACH)
    for name, description in (("memory", "Control private project history"),
                              ("recall", "Find a prior lesson by symptom without saving a query"),
                              ("note", "Record a project update"), ("lesson", "Record a fix and its prevention check"),
                              ("resume", "Compare recent work and plan the next step")):
        sub = commands.add_parser(name, help=description, allow_abbrev=False)
        sub.add_argument("root", metavar="FOLDER", nargs="?" if name == "resume" else None)
        if name == "recall":
            sub.add_argument("symptom", help="short description of the problem")
        if name == "memory":
            sub.add_argument("action", choices=("on", "off", "status", "location", "history"))
            sub.add_argument("--find", help="filter history by note text")
        if name == "resume":
            sub.add_argument("--demo", action="store_true")
            sub.add_argument("--no-record", action="store_true", help="compare without recording a snapshot")
        if name == "note":
            sub.add_argument("--clear-blocker", action="store_true")
            sub.add_argument("--clear-next", action="store_true")
        fields = NOTE_FIELDS if name == "note" else LESSON_FIELDS if name == "lesson" else ()
        for field in fields:
            sub.add_argument("--" + field)


def one_project(root, args):
    entries, _ = starter_snapshot(root)
    real = {n for n in entries if n in (*STARTER_SIGNALS, *INSTRUCTIONS, "README.md", ".gitignore")
            and root.kind(n) == stat.S_IFREG}
    facts = starter_facts(real)
    name = root.path.resolve().name
    if not valid_name(name):
        name = "current-project"
    problems = []
    if "README.md" not in real:
        problems.append("no README.md detected")
    if ".gitignore" not in real:
        problems.append("no .gitignore detected")
    if not any(k in real for k in INSTRUCTIONS):
        problems.append("no agent instructions detected")
    data = {"name": name, "status": "review" if problems else "ok", "issues": problems}
    kind = STACK_LABELS[facts["kind"]]
    if args.command == "map":
        project = dict(name=name, owner="Unassigned", purpose=kind, related=[])
        text = web_map({name: project}).encode("ascii", "xmlcharrefreplace").decode("ascii") if args.html else project_map({name: project})
        print(text)
        return 0
    if args.command == "brief" and args.with_notes:
        return memory_command(root, args)
    if getattr(args, "json", False):
        if args.command == "scan":
            data.update(kind=facts["kind"], signals=facts["signals"], git=".git" in entries)
        print(json.dumps({"projects": [data]}))
    else:
        print(f"{name} · {kind} · top-level names only")
        print("Review: " + (", ".join(problems) if problems else "starter files present"))
        if args.command == "brief":
            print("Local handoff · verify the current work before changing it.")
            print("Suggested check: " + facts["test"])
            print("Private history omitted. Review notes locally before sharing.")
        elif problems:
            print("Preview suggestions with atlas-repos start FOLDER --preview")
    return int(bool(problems and getattr(args, "strict", False)))


def return_menu(root):
    options = ("Compare my work", "Leave a note", "Record a lesson", "Enable local memory",
               "Pause memory", "Show status")
    print("\nMemory is optional. Notes stay in plain text outside the project.")
    print("Snapshots store hashed file metadata. They do not contain file contents.")
    action = ("resume", "note", "lesson", "on", "off", "status")[ask_choice("Project memory", options)]
    if action == "on" and input("Type ENABLE to start recording local changes: ").strip() != "ENABLE":
        print("Nothing recorded.")
        return 0
    cmd = action if action in ("resume", "note", "lesson") else "memory"
    args = argparse.Namespace(command=cmd, action=action, no_record=False, interactive=True)
    for key in NOTE_FIELDS + LESSON_FIELDS:
        setattr(args, key, None)
    return memory_command(root, args)


def resume_example():
    print("Fictional return visit · no files read or saved")
    previous = {"data": {"files": {"one": "a"}}, "at": "yesterday", "basis": "before"}
    note = {"at": "yesterday", "basis": "before"}
    notes = {"decision": (1, "Keep the journal usable offline.", note),
             "next": (1, "Check that a saved hike reopens without a connection.", note)}
    lesson = {"at": "yesterday", "basis": "before", "data": dict(problem="An empty search hid the entire list.",
                           fix="Handle an empty filter explicitly.",
                           evidence="Local example with two saved hikes.",
                           prevent="Test empty, exact and unmatched filters.")}
    show_return({"kind": "website", "count": 2, "fingerprint": "after",
                 "files": {"one": "b", "two": "c"}}, previous, notes, [(2, lesson)])
    return 0


def run(root, args):
    cmd = args.command
    single = root.kind(".atlas.toml") is None
    memory_commands = ("resume", "memory", "note", "lesson", "recall")
    if cmd in memory_commands or (single and cmd in ("map", "brief", "check", "scan")):
        if cmd == "brief" and args.name:
            raise Invalid("For one project, run brief FOLDER without a second name.")
        controls = cmd == "memory" and args.action in ("off", "location", "status")
        if not controls and root.kind(".git") is None and inventory(root):
            raise Invalid("Choose one project folder or run init for this parent workspace.")
        if cmd in memory_commands:
            return memory_command(root, args)
        return one_project(root, args)
    if cmd == "brief" and (not args.name or args.with_notes):
        raise Invalid("Use brief ROOT NAME for a workspace. Request notes from an individual folder.")
    if cmd == "map":
        projects = registry(root)
        if args.html:
            # Preserve Unicode in HTML even when the output pipe uses a legacy code page.
            print(web_map(projects).encode("ascii", "xmlcharrefreplace").decode("ascii"))
        else:
            print(project_map(projects))
        return 0
    found = inventory(root)
    if cmd == "discover":
        print("\n\n".join(map(template, sorted(found))))
        return 0
    if cmd == "init":
        return onboard(root, found, args)
    projects = registry(root)
    selected = {n for n, p in projects.items() if p.get("inspect") and n in found}
    if cmd == "check":
        return report(check(projects, found, lambda p: inspect_project(root, p)), args)
    if cmd == "scan":
        show_scan(found, analyze(root, selected), args.json)
        return 0
    name = args.name
    if cmd == "sync" and args.register:
        return register_new(root, name, projects, found, args.apply)
    if cmd == "sync" and args.organize:
        return organize(root, name, projects, found, args.apply)
    if name not in selected:
        raise Invalid("Choose a registered Git directory with inspect = true.")
    project = projects[name]
    if cmd == "brief":
        return brief(root, project, analyze(root, selected))
    if cmd == "sync":
        if args.refresh:
            return refresh(root, projects, name, args.apply)
        target = {"codex": "AGENTS.md", "claude": "CLAUDE.md", "gemini": "GEMINI.md"}.get(args.agent)
        return sync_header(root, project, target, args.apply)
    if cmd == "header":
        print(header(project))
    else:
        with root.enter(name) as directory:
            print(baseline(project, directory))
    return 0


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid("Invalid arguments. Run atlas-repos --help for usage.")


def main(argv=None):
    parser = Parser(prog="atlas-repos", description=__doc__, allow_abbrev=False)
    parser.add_argument("--version", action="version", version=f"atlas {VERSION}")
    commands = parser.add_subparsers(dest="command", required=True)
    add_starter(commands)
    add_memory(commands)
    for command, help_text in (
        ("init", "Create a private registry for sibling Git checkouts"),
        ("scan", "Show current metadata and local package matches"),
        ("brief", "Show a focused handoff for one project"),
        ("sync", "Preview a header, baseline refresh or registration"),
        ("discover", "Print a starter registry for Git directories"),
        ("map", "Print the declared project map"),
        ("header", "Print an opted-in project's instruction block"),
        ("baseline", "Print an opted-in project's current scope hash"),
        ("check", "Compare the registry, Git directories and opted-in projects"),
    ):
        sub = commands.add_parser(command, help=help_text, allow_abbrev=False)
        sub.add_argument("root", metavar="ROOT", nargs="?" if command == "check" else None)
        if command in ("baseline", "header", "brief", "sync"):
            sub.add_argument("name", metavar="NAME", nargs="?" if command == "brief" else None)
        if command == "brief":
            sub.add_argument("--with-notes", action="store_true", help="include private context for one folder")
        if command == "init":
            selection = sub.add_mutually_exclusive_group()
            selection.add_argument("--inspect-all", action="store_true", help="analyze every non-excluded checkout")
            selection.add_argument("--inspect", action="append", default=[], metavar="NAME", help="opt in a checkout (repeatable)")
            sub.add_argument("--exclude", action="append", default=[], metavar="NAME", help="inventory only (repeatable)")
            sub.add_argument("--preview", action="store_true", help="print TOML instead of writing it")
        if command == "sync":
            action = sub.add_mutually_exclusive_group()
            action.add_argument("--agent", choices=("codex", "claude", "gemini"), help="select an instruction file")
            action.add_argument("--register", action="store_true", help="inspect and add one new checkout")
            action.add_argument("--organize", action="store_true", help="opt in a checkout and rebuild its generated entry")
            action.add_argument("--refresh", action="store_true", help="accept current scope after review")
            sub.add_argument("--apply", metavar="DIGEST", help="apply the exact preview")
        if command == "map":
            sub.add_argument("--html", action="store_true", help="print a local HTML map")
        if command == "scan":
            sub.add_argument("--json", action="store_true")
        if command == "check":
            sub.add_argument("--demo", action="store_true", help="Run an in-memory example")
            sub.add_argument("--strict", action="store_true", help="Fail on review findings")
            sub.add_argument("--json", action="store_true", help="Emit machine-readable results")
    try:
        argv = sys.argv[1:] if argv is None else argv
        args = parser.parse_args(argv or (["start"] if sys.stdin.isatty() else ["--help"]))
        if args.command == "coach":
            return coach(args.topic)
        if args.command == "resume" and args.demo:
            if args.root is not None:
                raise Invalid("Choose a project or the demo.")
            return resume_example()
        if args.command == "start":
            return starter_command(args)
        if args.command == "check" and args.demo:
            if args.root is not None:
                raise Invalid("Choose either ROOT or --demo.")
            return report(demo(), args)
        if not args.root:
            raise Invalid("Provide a workspace ROOT.")
        with Directory(Path()).enter(args.root) as root:
            return run(root, args)
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. No further actions taken.", file=sys.stderr)
        return 130
    except SystemExit as exc:
        return exc.code
    except Invalid as exc:
        print(f"atlas: {exc}", file=sys.stderr)
    except (OSError, ValueError, OverflowError, RuntimeError):
        print("atlas: Operation incomplete. Check files and permissions before retrying.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
