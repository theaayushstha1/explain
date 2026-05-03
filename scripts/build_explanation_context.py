#!/usr/bin/env python3
"""Build a markdown explanation-context block.

Wraps `retrieve_memories.py` and formats its JSON output into a clean
markdown block that the model (or a human) can read directly. This is
optional; Claude can also consume the raw JSON if preferred.

Usage
-----
    python3 build_explanation_context.py \
        --query "vector embeddings retrieval" \
        --target "the chunk that uses cosine similarity in chat.py" \
        --limit 5
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
RETRIEVER = SCRIPT_DIR / "retrieve_memories.py"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", default="", help="Concept keywords")
    parser.add_argument(
        "--target",
        default="",
        help="One-line restatement of what is being explained",
    )
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument(
        "--snippet-chars",
        type=int,
        default=600,
        help="Truncate each memory body to this many chars",
    )
    args = parser.parse_args()

    if not RETRIEVER.exists():
        print(f"missing retriever: {RETRIEVER}", file=sys.stderr)
        return 1

    proc = subprocess.run(
        [
            "python3",
            str(RETRIEVER),
            "--query",
            args.query,
            "--limit",
            str(args.limit),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr or "retriever failed\n")
        return proc.returncode

    try:
        entries = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        print(f"bad retriever output: {e}", file=sys.stderr)
        return 1

    out: list[str] = []
    out.append("# Explanation context\n")
    if args.target:
        out.append(f"**Target:** {args.target}\n")
    out.append(f"**Query:** {args.query or '(none)'}\n")

    if not entries:
        out.append(
            "**No relevant past-project memories matched.** Explain plainly "
            "without forcing an analogy.\n"
        )
        sys.stdout.write("\n".join(out))
        return 0

    out.append("## Candidate past projects\n")
    for e in entries:
        score = e.get("score", 0.0)
        out.append(f"### {e['name']} (`{e['file']}`, score {score:.1f})")
        out.append(f"_Type: {e['type']}_  ")
        if e["description"]:
            out.append(f"{e['description']}\n")
        body = e["body"] or ""
        snippet = body[: args.snippet_chars]
        if len(body) > args.snippet_chars:
            snippet += "..."
        out.append("```")
        out.append(snippet)
        out.append("```\n")

    sys.stdout.write("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
