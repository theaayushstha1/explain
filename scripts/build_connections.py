#!/usr/bin/env python3
"""Build a cross-project connections map for the explain skill.

Reads every memory file (curated + auto-indexed), extracts a concept
token set per file, computes pairwise Jaccard similarity, and writes
a single connections.md describing each file's top neighbors and the
concepts they share.

The explain skill uses this to surface "you also built X and Y on the
same idea" links beyond the single-best memory match.

Usage
-----
    python3 build_connections.py
    python3 build_connections.py --memory-dir <path> --out <path>
    python3 build_connections.py --top-k 5 --min-score 0.05

Output
------
By default writes `auto/connections.md` inside the discovered memory
directory. The memory dir resolves from `--memory-dir`, then
`$EXPLAIN_MEMORY_DIR`, then `~/.claude/projects/-Users-<username>/memory`.

Pure stdlib. No external dependencies.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
from pathlib import Path


def _default_memory_dir() -> Path:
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
    sanitized_cwd = str(Path.cwd()).replace("/", "-")
    return home / ".claude" / "projects" / sanitized_cwd / "memory"


DEFAULT_MEMORY_DIR = _default_memory_dir()
DEFAULT_OUT = DEFAULT_MEMORY_DIR / "auto" / "connections.md"

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)
TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+\-]{2,29}")

STOPWORDS = {
    "a", "able", "about", "above", "across", "after", "again", "against", "all", "also",
    "am", "an", "and", "any", "are", "as", "at", "be", "because", "been", "before",
    "being", "below", "between", "both", "but", "by", "can", "could", "did", "do",
    "does", "doing", "don", "down", "during", "each", "few", "for", "from", "further",
    "had", "has", "have", "having", "he", "her", "here", "hers", "herself", "him",
    "himself", "his", "how", "i", "if", "in", "into", "is", "isn", "it", "its",
    "itself", "just", "let", "lets", "may", "me", "might", "more", "most", "my",
    "myself", "no", "nor", "not", "now", "of", "off", "on", "once", "only", "or",
    "other", "ought", "our", "ours", "ourselves", "out", "over", "own", "same", "she",
    "should", "so", "some", "such", "than", "that", "the", "their", "theirs", "them",
    "themselves", "then", "there", "these", "they", "this", "those", "through", "to",
    "too", "under", "until", "up", "very", "was", "way", "we", "well", "were", "what",
    "when", "where", "which", "while", "who", "whom", "why", "will", "with", "would",
    "you", "your", "yours", "yourself", "yourselves",
    # high-frequency low-signal tokens in this corpus
    "use", "uses", "used", "using", "user", "users", "make", "made", "get", "got",
    "set", "see", "way", "one", "two", "three", "first", "last", "next", "still",
    "really", "much", "many", "lot", "lots", "thing", "things", "stuff", "kind",
    "sort", "type", "name", "names", "list", "lists", "file", "files", "data",
    "test", "tests", "code", "line", "lines", "yes", "yeah", "ok", "okay", "fine",
    "good", "bad", "best", "better", "worse", "right", "wrong", "true", "false",
    "new", "old", "high", "low", "big", "small", "large", "long", "short", "back",
    "top", "bottom", "main", "core", "full", "empty", "open", "close", "called",
    "call", "calls", "case", "cases", "want", "need", "needs", "needed", "give",
    "gives", "gave", "given", "say", "says", "said", "tell", "told", "ask", "asks",
    "asked", "look", "looks", "looked", "find", "found", "show", "shown", "showing",
    "run", "runs", "ran", "running", "go", "goes", "gone", "going", "come", "comes",
    "came", "coming", "made", "make", "makes", "making", "let", "lets", "letting",
    "do", "does", "did", "done", "doing", "work", "works", "worked", "working",
    "via", "etc", "eg", "ie",
}


def parse_simple_yaml(text: str) -> dict:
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


def parse_file(path: Path) -> dict | None:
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

    blob = " ".join([
        meta.get("name", path.stem),
        meta.get("description", ""),
        meta.get("tech_stack", ""),
        body,
    ]).lower()

    tokens = {t for t in TOKEN_RE.findall(blob) if t not in STOPWORDS and len(t) >= 3}

    return {
        "file": str(path.relative_to(path.parents[1] if path.parent.name == "auto" else path.parent)),
        "name": meta.get("name", path.stem),
        "description": meta.get("description", ""),
        "type": meta.get("type", "unknown"),
        "source": meta.get("source", "curated"),
        "tokens": tokens,
    }


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--memory-dir", default=str(DEFAULT_MEMORY_DIR))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--min-score", type=float, default=0.05)
    parser.add_argument(
        "--max-shared",
        type=int,
        default=8,
        help="Max shared concepts to print per pair",
    )
    args = parser.parse_args()

    mem_dir = Path(args.memory_dir).expanduser()
    if not mem_dir.is_dir():
        print(f"memory dir not found: {mem_dir}", file=sys.stderr)
        return 1

    out_path = Path(args.out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    entries: list[dict] = []
    for path in sorted(mem_dir.rglob("*.md")):
        if path.name in ("MEMORY.md", "connections.md"):
            continue
        # Skip the connections file we are generating
        if path.resolve() == out_path.resolve():
            continue
        parsed = parse_file(path)
        if parsed is None:
            continue
        if len(parsed["tokens"]) < 5:
            continue
        entries.append(parsed)

    n = len(entries)
    if n < 2:
        print(f"only {n} usable entries; nothing to connect", file=sys.stderr)
        return 1

    # rank concepts by inverse document frequency so we can highlight rare ones
    df: dict[str, int] = {}
    for e in entries:
        for tok in e["tokens"]:
            df[tok] = df.get(tok, 0) + 1

    def shared_concepts(a: dict, b: dict, limit: int) -> list[str]:
        common = a["tokens"] & b["tokens"]
        # rarer (lower df) first
        ranked = sorted(common, key=lambda t: (df.get(t, n), t))
        return ranked[:limit]

    neighbors: dict[str, list[tuple[float, dict, list[str]]]] = {}
    for i in range(n):
        a = entries[i]
        scored: list[tuple[float, dict, list[str]]] = []
        for j in range(n):
            if i == j:
                continue
            b = entries[j]
            score = jaccard(a["tokens"], b["tokens"])
            if score < args.min_score:
                continue
            shared = shared_concepts(a, b, args.max_shared)
            scored.append((score, b, shared))
        scored.sort(key=lambda t: t[0], reverse=True)
        neighbors[a["file"]] = scored[: args.top_k]

    # Concept index: for each rare-but-shared term, which projects mention it
    concept_index: dict[str, list[str]] = {}
    for e in entries:
        for tok in e["tokens"]:
            d = df.get(tok, 0)
            if 2 <= d <= 8:  # meaningful but not generic
                concept_index.setdefault(tok, []).append(e["name"])
    # Top concepts by usefulness: appear in 3-6 projects
    ranked_concepts = sorted(
        ((c, sorted(set(ps))) for c, ps in concept_index.items() if 3 <= len(set(ps)) <= 6),
        key=lambda t: (len(t[1]), t[0]),
    )

    # Compose markdown
    lines: list[str] = []
    lines.append("---")
    lines.append("name: Cross-project connections")
    lines.append("description: For each memory entry, the top related projects and shared concepts. Auto-generated.")
    lines.append("type: reference")
    lines.append("source: connections")
    lines.append("---")
    lines.append("")
    lines.append(f"# Cross-project connections")
    lines.append("")
    lines.append(
        f"_Auto-generated from {n} memory entries. "
        "For each entry, the top related projects (Jaccard similarity on concept tokens) "
        "and the rarest shared concepts._"
    )
    lines.append("")
    lines.append("## How the explain skill uses this")
    lines.append("")
    lines.append(
        "When `retrieve_memories.py` returns a strong match, look up that match's "
        "neighbor list below to mention secondary parallels. "
        "Example: if the primary match is `project_kairos.md`, this map will tell you "
        "which other projects in the user's body of work share its core concepts."
    )
    lines.append("")
    lines.append("## Top recurring concepts")
    lines.append("")
    if ranked_concepts:
        for concept, projects in ranked_concepts[-30:][::-1]:
            joined = ", ".join(projects)
            lines.append(f"- **{concept}** ({len(projects)} projects): {joined}")
    else:
        lines.append("_No recurring concepts above the rarity threshold._")
    lines.append("")
    lines.append("## Per-project neighbors")
    lines.append("")
    for e in sorted(entries, key=lambda e: (e["source"], e["name"])):
        nbrs = neighbors.get(e["file"], [])
        if not nbrs:
            continue
        lines.append(f"### {e['name']}")
        lines.append(f"_{e['source']} · {e['file']}_")
        if e["description"]:
            desc = e["description"][:200]
            lines.append(f"{desc}")
        lines.append("")
        for score, b, shared in nbrs:
            shared_str = ", ".join(shared) if shared else "(too generic)"
            lines.append(
                f"- **{b['name']}** _{b['source']}_ — sim {score:.2f}; shared: {shared_str}"
            )
        lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out_path}")
    print(f"entries={n}  neighbor-pairs={sum(len(v) for v in neighbors.values())}  recurring-concepts={len(ranked_concepts)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
