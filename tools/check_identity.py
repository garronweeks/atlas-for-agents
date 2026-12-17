"""Check raw Git identities before publication. Never echo an address."""
import argparse
import re
import subprocess
import sys


NOREPLY = re.compile(rb"(?:[a-zA-Z0-9+._\[\]-]+@users\.noreply\.github\.com|noreply@github\.com)")
TRAILER = re.compile(rb"^(?:co-authored-by|signed-off-by):[^\n]*$", re.I | re.M)
OID = re.compile(rb"(?:[a-f0-9]{40}|[a-f0-9]{64})")


def git(*args):
    return subprocess.check_output(
        ["git", "--no-replace-objects", *args], stderr=subprocess.DEVNULL
    )


def identity(line):
    fields = re.findall(rb"<([^<>]*)>", line)
    return len(fields) == 1 and NOREPLY.fullmatch(fields[0]) and line.count(b"@") == 1


def check_history(tips):
    if not tips:
        return True
    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("incomplete history")
    for tip in tips:
        obj = tip
        while git("cat-file", "-t", obj).strip() == b"tag":
            header = git("cat-file", "tag", obj).split(b"\n\n", 1)[0].splitlines()
            taggers = [line for line in header if line.startswith(b"tagger ")]
            if len(taggers) != 1 or not identity(taggers[0]):
                return False
            obj = header[0].removeprefix(b"object ")
            if not OID.fullmatch(obj):
                raise ValueError("invalid tag")
        if git("cat-file", "-t", obj).strip() != b"commit":
            raise ValueError("expected commit")
    # Raw identities, without mailmap substitutions. Include every merge parent.
    data = git("log", "--no-show-signature", "--format=%ae%x00%ce%x00%B", "-z", *tips, "--")
    records = data.split(b"\0")
    if not data or records.pop() or len(records) % 3:
        raise ValueError("incomplete records")
    for author, committer, message in zip(*[iter(records)] * 3):
        if not NOREPLY.fullmatch(author) or not NOREPLY.fullmatch(committer):
            return False
        if not all(identity(line) for line in TRAILER.findall(message)):
            return False
    return True


def pushed_tips(lines):
    for line in lines:
        _, oid, _, _ = line.split()
        if not OID.fullmatch(oid):
            raise ValueError("invalid object id")
        if oid.strip(b"0"):
            yield oid.decode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--identity", action="store_true")
    mode.add_argument("--push", action="store_true")
    args = parser.parse_args()
    try:
        if args.identity:
            good = all(identity(git("var", key)) for key in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"))
        else:
            tips = list(pushed_tips(sys.stdin.buffer)) if args.push else ["HEAD"]
            good = check_history(tips)
    except (OSError, subprocess.CalledProcessError, ValueError, IndexError):
        print("Cannot verify Git identity. Check your Git configuration and full history.", file=sys.stderr)
        return 2
    if not good:
        print("Use GitHub no-reply addresses for all Git identities. See CONTRIBUTING.md.", file=sys.stderr)
        return 1
    print("Git identity check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
