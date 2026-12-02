#!/usr/bin/env python3
"""license_ngram_check.py — detect verbatim n-gram overlap between new code and an upstream reference.

Standalone, standard library only. Designed for the license-hygiene checklist:
copy it into the target project (or run it from the glue-engineer skill directory)
and point it at the files you wrote plus a local clone of the upstream project.

Usage:
    python scripts/license_ngram_check.py --new src/camera --upstream /path/to/upstream/src --n 8
    python scripts/license_ngram_check.py --new src --upstream ref --json > report.json

Exit codes:
    0  no n-gram overlap found
    1  at least one overlap found
    2  usage or IO error, or no scannable files

The checker is a signal, not a verdict: renaming variables and rearranging
functions can evade it. Pair it with the structural checks in
docs/skill/license-hygiene.md.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass

SCHEMA_VERSION = 1
DEFAULT_N = 8
DEFAULT_MAX_BYTES = 2_000_000

#: Language-agnostic tokenizer: ASCII identifiers, numbers, and every
#: non-whitespace character (CJK text, punctuation, operators, string contents).
#: Comments stay in the token stream on purpose — copied comment sentences are
#: exactly the kind of fingerprint this checker is meant to catch.
TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|[^\s]")

#: 64-bit polynomial rolling hash over token hashes. Exact token comparison
#: happens on every hit, so a hash collision cannot produce a false match.
MASK64 = (1 << 64) - 1
HASH_BASE = 0x9E3779B185EBCA87

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "target", "build", "dist",
    ".venv", "venv", "__pycache__", ".glue", ".pytest_cache", ".mypy_cache",
    ".gradle", ".idea", ".vscode",
}

SKIP_NAMES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "cargo.lock",
    "poetry.lock", "pipfile.lock", "go.sum",
}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".svgz",
    ".pdf", ".zip", ".gz", ".bz2", ".xz", ".7z", ".rar", ".tar",
    ".exe", ".dll", ".so", ".dylib", ".a", ".o", ".obj", ".class", ".jar",
    ".wasm", ".pyc", ".pyo", ".mp3", ".mp4", ".mov", ".avi", ".mkv",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".sqlite", ".db",
}


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int


@dataclass
class Match:
    new_file: str
    upstream_file: str
    longest_run: int
    matched_tokens: int
    coverage: float
    new_start_line: int
    sample: str

    def as_dict(self) -> dict:
        return {
            "new_file": self.new_file,
            "upstream_file": self.upstream_file,
            "longest_run": self.longest_run,
            "matched_tokens": self.matched_tokens,
            "coverage": round(self.coverage, 4),
            "new_start_line": self.new_start_line,
            "sample": self.sample,
        }


class InputError(Exception):
    """Raised for unusable paths or empty scan sets."""


def _display_path(path: str) -> str:
    try:
        rel = os.path.relpath(path)
    except ValueError:
        rel = path
    return rel.replace(os.sep, "/")


def _iter_candidate_files(paths):
    for raw in paths:
        path = os.path.abspath(raw)
        if not os.path.exists(path):
            raise InputError(f"path does not exist: {raw}")
        if os.path.isdir(path):
            for root, dirs, files in os.walk(path, followlinks=False):
                dirs[:] = sorted(d for d in dirs if d.lower() not in SKIP_DIRS)
                for name in sorted(files):
                    yield os.path.join(root, name)
        elif os.path.isfile(path):
            yield path
        else:
            raise InputError(f"not a file or directory: {raw}")


def _is_candidate(path: str, max_bytes: int, extensions) -> bool:
    name = os.path.basename(path)
    if name.lower() in SKIP_NAMES:
        return False
    ext = os.path.splitext(name)[1].lower()
    if ext in BINARY_EXTENSIONS:
        return False
    if extensions and ext not in extensions:
        return False
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    return 0 < size <= max_bytes


def _read_text(path: str) -> str:
    with open(path, "rb") as handle:
        head = handle.read(4096)
    if b"\x00" in head:
        raise ValueError("binary file")
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _collect(paths, max_bytes: int, extensions):
    files = []
    skipped = 0
    for path in _iter_candidate_files(paths):
        if not _is_candidate(path, max_bytes, extensions):
            skipped += 1
            continue
        try:
            text = _read_text(path)
        except (OSError, ValueError):
            skipped += 1
            continue
        files.append((_display_path(path), text))
    return files, skipped


def tokenize(text: str) -> list[Token]:
    return [Token(m.group(0), m.start(), m.end()) for m in TOKEN_RE.finditer(text)]


def _token_hash(token: str) -> int:
    return hash(token) & MASK64


def _window_hashes(tokens, n: int):
    """Yield one 64-bit polynomial hash per n-token window."""
    if len(tokens) < n:
        return
    power = pow(HASH_BASE, n - 1, 1 << 64)
    current = 0
    for index in range(n):
        current = (current * HASH_BASE + _token_hash(tokens[index])) & MASK64
    yield current
    for index in range(n, len(tokens)):
        current = ((current - _token_hash(tokens[index - n]) * power) * HASH_BASE
                   + _token_hash(tokens[index])) & MASK64
        yield current


def _build_upstream_index(files, n: int):
    index = {}
    tokens_by_file = []
    for file_id, (_path, text) in enumerate(files):
        tokens = tokenize(text)
        tokens_by_file.append(tokens)
        for start, window_hash in enumerate(_window_hashes(tokens, n)):
            index.setdefault(window_hash, (file_id, start))
    return index, tokens_by_file


def _same_window(left, left_start: int, right, right_start: int, n: int) -> bool:
    return all(left[left_start + offset].text == right[right_start + offset].text
               for offset in range(n))


def _find_runs(new_tokens, index, upstream_tokens, n: int):
    """Yield (file_id, new_start, upstream_start, length), longest-extension greedy."""
    runs = []
    hashes = list(_window_hashes(new_tokens, n))
    cursor = 0
    while cursor < len(hashes):
        hit = index.get(hashes[cursor])
        if hit is None:
            cursor += 1
            continue
        file_id, upstream_start = hit
        upstream = upstream_tokens[file_id]
        if not _same_window(new_tokens, cursor, upstream, upstream_start, n):
            cursor += 1
            continue
        length = n
        while (cursor + length < len(new_tokens)
               and upstream_start + length < len(upstream)
               and new_tokens[cursor + length].text == upstream[upstream_start + length].text):
            length += 1
        runs.append((file_id, cursor, upstream_start, length))
        cursor += length
    return runs


def _sample(text: str, tokens, start: int, length: int, limit: int = 240) -> str:
    raw = text[tokens[start].start:tokens[start + length - 1].end]
    sample = " ".join(raw.split())
    if len(sample) > limit:
        sample = sample[:limit - 3] + "..."
    return sample


def _line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def find_matches(new_files, upstream_files, n: int):
    index, upstream_tokens = _build_upstream_index(upstream_files, n)
    upstream_paths = [path for path, _text in upstream_files]
    matches = []
    for path, text in new_files:
        tokens = tokenize(text)
        if len(tokens) < n:
            continue
        grouped = {}
        for file_id, start, _upstream_start, length in _find_runs(
                tokens, index, upstream_tokens, n):
            upstream_path = upstream_paths[file_id]
            entry = grouped.setdefault(upstream_path, {
                "matched_tokens": 0,
                "best": (start, length),
            })
            entry["matched_tokens"] += length
            if length > entry["best"][1]:
                entry["best"] = (start, length)
        for upstream_path, entry in grouped.items():
            start, length = entry["best"]
            coverage = entry["matched_tokens"] / len(tokens)
            matches.append(Match(
                new_file=path,
                upstream_file=upstream_path,
                longest_run=length,
                matched_tokens=entry["matched_tokens"],
                coverage=coverage,
                new_start_line=_line_number(text, tokens[start].start),
                sample=_sample(text, tokens, start, length),
            ))
    matches.sort(key=lambda m: (-m.longest_run, m.new_file, m.upstream_file))
    return matches


def _format_text(result: dict) -> str:
    lines = [
        f"license-ngram-check (n={result['n']})",
        f"new files: {result['new']['files']} ({result['new']['tokens']} tokens)",
        f"upstream files: {result['upstream']['files']} ({result['upstream']['tokens']} tokens)",
    ]
    if not result["matches"]:
        lines.append(f"CLEAN: no {result['n']}-gram overlap found")
        return "\n".join(lines)
    lines.append(f"HIT: {len(result['matches'])} file pair(s) share {result['n']}-grams")
    for match in result["matches"]:
        lines.extend([
            f"- {match['new_file']}  <-  {match['upstream_file']}",
            f"  longest run: {match['longest_run']} tokens; "
            f"matched {match['matched_tokens']} tokens "
            f"({match['coverage'] * 100:.1f}% of new file); "
            f"new file line {match['new_start_line']}",
            f"  sample: {match['sample']}",
        ])
    lines.append("Hits are signals, not verdicts. Explain or rewrite each one per the checklist.")
    return "\n".join(lines)


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _n_value(value: str) -> int:
    number = int(value)
    if number < 2:
        raise argparse.ArgumentTypeError("n must be >= 2")
    return number


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Detect verbatim n-gram overlap between new code and an upstream reference.",
        epilog="Exit codes: 0 clean, 1 overlap found, 2 usage/IO error.",
    )
    parser.add_argument("--new", nargs="+", required=True, metavar="PATH",
                        help="new files or directories to check")
    parser.add_argument("--upstream", nargs="+", required=True, metavar="PATH",
                        help="upstream reference files or directories")
    parser.add_argument("--n", type=_n_value, default=DEFAULT_N,
                        help=f"token n-gram size (default {DEFAULT_N})")
    parser.add_argument("--max-bytes", type=_positive_int, default=DEFAULT_MAX_BYTES,
                        help=f"skip files larger than this (default {DEFAULT_MAX_BYTES})")
    parser.add_argument("--ext", nargs="+", default=None, metavar="EXT",
                        help="only scan these extensions, e.g. --ext .py .rs")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args(argv)
    if args.ext:
        args.ext = {ext if ext.startswith(".") else "." + ext for ext in args.ext}
        args.ext = {ext.lower() for ext in args.ext}
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        new_files, new_skipped = _collect(args.new, args.max_bytes, args.ext)
        upstream_files, upstream_skipped = _collect(args.upstream, args.max_bytes, args.ext)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not new_files:
        print("error: no scannable files in --new paths", file=sys.stderr)
        return 2
    if not upstream_files:
        print("error: no scannable files in --upstream paths", file=sys.stderr)
        return 2

    new_tokens = sum(len(tokenize(text)) for _path, text in new_files)
    upstream_tokens = sum(len(tokenize(text)) for _path, text in upstream_files)
    matches = find_matches(new_files, upstream_files, args.n)

    result = {
        "schema_version": SCHEMA_VERSION,
        "n": args.n,
        "status": "hit" if matches else "clean",
        "new": {"files": len(new_files), "tokens": new_tokens, "skipped": new_skipped},
        "upstream": {"files": len(upstream_files), "tokens": upstream_tokens,
                     "skipped": upstream_skipped},
        "matches": [match.as_dict() for match in matches],
        "note": "n-gram overlap is a review signal, not a legal verdict.",
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_text(result))
    return 1 if matches else 0


if __name__ == "__main__":
    sys.exit(main())
