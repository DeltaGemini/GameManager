"""Refuse to commit anything that looks personal.

Scans the files git would commit for things that must never reach GitHub:
Steam account numbers, IP addresses, email addresses and API-key-shaped
strings. Add your own words (names, server hostnames, usernames) to a file
called .personal-denylist in the repo root, one per line. That file is
gitignored, so the words themselves are never committed.

Usage: python scripts/check_personal_data.py [files...]
With no arguments, checks every file tracked or staged in git.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DENYLIST = ROOT / ".personal-denylist"

# IPv4 literals that are fine: loopback, "any", and the documentation ranges.
ALLOWED_IPS = re.compile(r"^(127\.0\.0\.1|0\.0\.0\.0|192\.0\.2\.\d+|198\.51\.100\.\d+|203\.0\.113\.\d+)$")
IPV4 = re.compile(r"(?<![\d.])((?:\d{1,3}\.){3}\d{1,3})(?![\d.]|/\d)")
CHECKS = {
    "Steam account number": re.compile(r"\b7656119\d{10}\b"),
    "email address": re.compile(r"\b[A-Za-z0-9._%+-]+@(?!example\.)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "Steam-style API key": re.compile(r"\b[A-F0-9]{32}\b"),
    "Twitch/IGDB-style secret": re.compile(r"\b[a-z0-9]{30}\b"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2"}
SELF = Path(__file__).resolve()
# Third-party font licences (SIL OFL) must be kept word for word, and their
# copyright line can carry the font author's published contact address.
# Only the email check is relaxed for them; every other check still runs.
LICENCE_FILES = re.compile(r"(^|/)gamemanager/static/themes/[a-z-]+/[A-Za-z-]*OFL\.txt$")


def files_to_check(args: list[str]) -> list[Path]:
    if args:
        return [Path(a) for a in args]
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [ROOT / line for line in out.splitlines() if line]


def denylist() -> list[str]:
    if not DENYLIST.exists():
        return []
    return [
        w.strip().lower() for w in DENYLIST.read_text().splitlines() if w.strip() and not w.startswith("#")
    ]


def scan(path: Path, words: list[str]) -> list[str]:
    if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file() or path.resolve() == SELF:
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []
    problems = []
    for n, line in enumerate(text.splitlines(), 1):
        if "personal-data: allow" in line:
            continue
        for ip in IPV4.findall(line):
            if all(0 <= int(p) <= 255 for p in ip.split(".")) and not ALLOWED_IPS.match(ip):
                problems.append(f"{path}:{n}: IP address")
        for name, rx in CHECKS.items():
            if name == "email address" and LICENCE_FILES.search(path.as_posix()):
                continue
            if rx.search(line):
                problems.append(f"{path}:{n}: {name}")
        low = line.lower()
        for w in words:
            if w in low:
                problems.append(f"{path}:{n}: word from .personal-denylist")
    return problems


def main(argv: list[str]) -> int:
    words = denylist()
    problems = [p for f in files_to_check(argv) for p in scan(f, words)]
    if problems:
        print(
            "Possible personal data found. Remove it, or mark a false positive with 'personal-data: allow':"
        )
        print("\n".join(problems))
        return 1
    print("No personal data found.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
