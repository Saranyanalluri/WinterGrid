"""Scan in-scope working-tree text and local Git history for credential patterns."""

import argparse
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES = {
    "private-key": rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    "aws-access-key": rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "github-token": rb"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{45,})\b",
    "slack-token": rb"\bxox[baprs]-[A-Za-z0-9-]{20,}\b",
    "api-service-key": rb"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}\b",
    "signed-jwt": rb"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}\b",
    "url-userinfo": rb"https?://[^/\s:\x22'<>]+:[^/\s@\x22'<>]{4,}@[^\s\x22'<>]+",
    "credential-assignment": (
        rb"(?i)\b(?:aws_secret_access_key|client_secret|api_key|access_token)"
        rb"\s*[=:]\s*[\x22']?[A-Za-z0-9+/=_-]{24,}"
    ),
}
COMPILED = {name: re.compile(pattern) for name, pattern in RULES.items()}


def git(*args):
    return subprocess.run(("git", *args), cwd=ROOT, check=True, capture_output=True).stdout


def scan(payload):
    if b"\0" in payload:
        return ()
    return tuple(
        (line_number, name)
        for line_number, line in enumerate(payload.splitlines(), start=1)
        for name, pattern in COMPILED.items()
        if pattern.search(line)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="include reachable Git blobs")
    args = parser.parse_args()
    findings = []
    checked = 0
    for name in sorted(
        set(git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split(b"\0"))
    ):
        if not name:
            continue
        path = ROOT / name.decode("utf-8")
        if not path.is_file() or path.is_symlink():
            continue
        checked += 1
        findings.extend(
            (str(path.relative_to(ROOT)), line, rule) for line, rule in scan(path.read_bytes())
        )
    blobs = 0
    if args.history:
        for record in git("rev-list", "--objects", "--all").splitlines():
            oid, _, name = record.partition(b" ")
            if not name:
                continue
            object_id = oid.decode("ascii")
            if git("cat-file", "-t", object_id).strip() != b"blob":
                continue
            blobs += 1
            label = f"history {object_id[:12]} {name.decode('utf-8', errors='replace')}"
            findings.extend(
                (label, line, rule) for line, rule in scan(git("cat-file", "blob", object_id))
            )
    for label, line, rule in findings:
        print(f"{label}:{line}: {rule}")
    print(
        f"Credential-pattern scan: {checked} working files, {blobs} history blobs, "
        f"{len(findings)} matches."
    )
    raise SystemExit(bool(findings))


if __name__ == "__main__":
    main()
