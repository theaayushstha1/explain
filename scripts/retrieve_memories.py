#!/usr/bin/env python3
"""Memory retriever for the explain skill.

Reads YAML-frontmatter memory files from the user's memory directory,
optionally ranks them by simple keyword relevance against a query,
and emits JSON on stdout.

Usage
-----
    python3 retrieve_memories.py --query "kafka consumer groups" --limit 5
    python3 retrieve_memories.py            # no query: returns all entries unranked

Output
------
JSON list, one entry per memory file:

    [
      {
        "file": "project_kairos.md",
        "name": "Kairos build notes",
        "type": "project",
        "description": "...",
        "body": "...",
        "score": 4.2
      },
      ...
    ]

Design notes
------------
- Pure stdlib so it just runs (`python3 retrieve_memories.py`).
- Frontmatter parser is intentionally tolerant; it handles the small
  shape these memory files actually use, not arbitrary YAML.
- Relevance is naive keyword overlap weighted by field. Good enough
  for ~30 files at ~80 KB total. Swap to embeddings later if the
  corpus grows.

Memory directory discovery (in order):
1. `--memory-dir` CLI flag.
2. `EXPLAIN_MEMORY_DIR` environment variable.
3. `~/.claude/projects/-Users-<username>/memory` (Claude Code convention).
4. `~/.claude/projects/<sanitized-cwd>/memory`.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
from pathlib import Path


def _default_memory_dir() -> Path:
    """Discover a sensible memory dir without hardcoding a username."""
    env = os.environ.get("EXPLAIN_MEMORY_DIR")
    if env:
        return Path(env).expanduser()
    home = Path.home()
    try:
        user = getpass.getuser()
    except Exception:
        user = home.name
    user_default = home / ".claude" / "projects" / f"-Users-{user}" / "memory"
    if user_default.is_dir():
        return user_default
    # Fallback: sanitized cwd (Claude Code's auto-memory naming convention).
    sanitized_cwd = str(Path.cwd()).replace("/", "-")
    return home / ".claude" / "projects" / sanitized_cwd / "memory"


DEFAULT_MEMORY_DIR = _default_memory_dir()

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)


def parse_simple_yaml(text: str) -> dict:
    """Tolerant key:value parser for the memory frontmatter shape.

    Handles `key: value` lines and `key: >` / `key: |` block scalars
    where indented continuation lines join into one value.
    """
    result: dict = {}
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if ":" not in stripped:
            i += 1
            continue
        key, _, value = stripped.partition(":")
        key = key.strip()
        value = value.strip()
        if value in (">", "|", ">-", "|-"):
            buf: list[str] = []
            i += 1
            while i < len(lines) and (
                lines[i].startswith(" ")
                or lines[i].startswith("\t")
                or lines[i].strip() == ""
            ):
                if lines[i].strip():
                    buf.append(lines[i].strip())
                i += 1
            result[key] = " ".join(buf)
            continue
        result[key] = value.strip().strip('"').strip("'")
        i += 1
    return result


def parse_memory_file(path: Path) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

    match = FRONTMATTER_RE.match(text)
    if match:
        meta = parse_simple_yaml(match.group(1))
        body = match.group(2).strip()
    else:
        meta = {}
        body = text.strip()

    return {
        "file": path.name,
        "name": meta.get("name", path.stem),
        "type": meta.get("type", "unknown"),
        "description": meta.get("description", ""),
        "body": body,
    }


def score_entry(entry: dict, query_terms: list[str]) -> float:
    """Naive relevance: weighted term-occurrence count."""
    if not query_terms:
        return 0.0
    name = entry["name"].lower()
    desc = entry["description"].lower()
    body = entry["body"].lower()
    s = 0.0
    for term in query_terms:
        t = term.lower()
        if not t:
            continue
        s += 3.0 * name.count(t)
        s += 2.0 * desc.count(t)
        s += 1.0 * body.count(t)
    return s


def main() -> int:
    parser = argparse.ArgumentParser(description="Retrieve relevant memory entries")
    parser.add_argument("--query", default="", help="Concept keywords (whitespace-separated)")
    parser.add_argument("--limit", type=int, default=8, help="Max entries to return")
    parser.add_argument(
        "--memory-dir",
        default=str(DEFAULT_MEMORY_DIR),
        help="Override memory directory",
    )
    args = parser.parse_args()

    mem_dir = Path(args.memory_dir).expanduser()
    if not mem_dir.is_dir():
        print(json.dumps({"error": f"memory dir not found: {mem_dir}"}), file=sys.stderr)
        return 1

    query_terms = [t for t in re.split(r"\s+", args.query.strip()) if t]

    entries: list[dict] = []
    for path in sorted(mem_dir.rglob("*.md")):
        if path.name in ("MEMORY.md", "connections.md"):
            continue
        parsed = parse_memory_file(path)
        if parsed is None:
            continue
        parsed["score"] = score_entry(parsed, query_terms)
        entries.append(parsed)

    if query_terms:
        entries.sort(key=lambda e: e["score"], reverse=True)
        entries = [e for e in entries if e["score"] > 0][: args.limit]
    else:
        entries = entries[: args.limit]

    print(json.dumps(entries, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
