#!/usr/bin/env python3
"""Read-only workspace inventory and project instruction checks for Python 3.11+."""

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

VERSION = "0.1.0"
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
        raise Invalid("Missing .atlas.toml. Run discover to generate a template.")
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
    return scope(project["purpose"], directory.entries(), directory.read("README.md"))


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


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid("Invalid arguments. Run atlas --help for usage.")


def main(argv=None):
    parser = Parser(prog="atlas", description=__doc__, allow_abbrev=False)
    parser.add_argument("--version", action="version", version=f"atlas {VERSION}")
    commands = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (
        ("discover", "Print a starter registry for Git directories"),
        ("map", "Print the declared project map"),
        ("header", "Print an opted-in project's instruction block"),
        ("baseline", "Print an opted-in project's current scope hash"),
        ("check", "Compare the registry, Git directories and opted-in projects"),
    ):
        sub = commands.add_parser(command, help=help_text, allow_abbrev=False)
        sub.add_argument("root", metavar="ROOT", nargs="?" if command == "check" else None)
        if command in ("baseline", "header"):
            sub.add_argument("name", metavar="NAME")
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
            if args.command == "discover":
                print("\n\n".join(map(template, sorted(inventory(root)))))
                return 0
            projects = registry(root)
            if args.command == "map":
                print(project_map(projects))
                return 0
            found = inventory(root)
            if args.command == "check":
                return report(check(projects, found, lambda p: inspect_project(root, p)), args)
            project = projects.get(args.name)
            if not project or not project.get("inspect") or args.name not in found:
                raise Invalid("Choose a registered Git directory with inspect = true.")
            if args.command == "header":
                print(header(project))
            else:
                with root.enter(args.name) as directory:
                    print(baseline(project, directory))
            return 0
    except SystemExit as exc:
        return exc.code
    except Invalid as exc:
        print(f"atlas: {exc}", file=sys.stderr)
    except (OSError, ValueError, OverflowError, RecursionError):
        print("atlas: Read incomplete. Check permissions, paths and UTF-8 text.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
