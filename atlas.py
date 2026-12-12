#!/usr/bin/env python3
"""Map local projects and keep coding agent instructions current."""

import argparse
import hashlib
import html
import json
import os
import re
import stat
import sys
import tomllib
from contextlib import contextmanager
from pathlib import Path

VERSION = "0.2.0"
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
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", value)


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
            if not re.fullmatch(r"\n## [\w.-]+\n\nOwner: [^\n]+\n\nPurpose: [^\n]+\n", old):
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
        raise Invalid("No Git checkouts found. Choose their parent directory.")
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
            return " ".join(f'<a href="#p-{n}">{n}</a>' for n in names) or "—"
        mode = "inspection enabled" if p.get("inspect") else "inventory only"
        cards.append(f'<article id="p-{name}"><small>{mode}</small><h2>{name}</h2>'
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


def run(root, args):
    cmd = args.command
    if cmd == "map":
        projects = registry(root)
        print(web_map(projects) if args.html else project_map(projects))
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
            sub.add_argument("name", metavar="NAME")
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
        args = parser.parse_args(argv)
        if args.command == "check" and args.demo:
            if args.root is not None:
                raise Invalid("Choose either ROOT or --demo.")
            return report(demo(), args)
        if not args.root:
            raise Invalid("Provide a workspace ROOT.")
        with Directory(Path()).enter(args.root) as root:
            return run(root, args)
    except SystemExit as exc:
        return exc.code
    except Invalid as exc:
        print(f"atlas: {exc}", file=sys.stderr)
    except (OSError, ValueError, OverflowError, RecursionError):
        print("atlas: Operation incomplete. Check files and permissions before retrying.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
