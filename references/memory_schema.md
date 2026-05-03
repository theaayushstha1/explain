# Memory schema for explain

The skill reads memory files from `$EXPLAIN_MEMORY_DIR` (default:
`~/.claude/projects/-Users-<username>/memory/`, matching Claude Code's
auto-memory naming). Existing files use this YAML frontmatter:

    ---
    name: <short title>
    description: <one-line gist>
    type: user | feedback | reference | project
    ---
    <markdown body>

The retriever works on these fields today. To make retrieval smarter
without changing the storage location, add optional fields when they
help:

    ---
    name: Kairos build notes
    description: 3-layer follow-up architecture for support agent
    type: project
    concepts:
      - layered routing
      - intent classification
      - tool selection
    files:
      - apps/agent/router.py
      - apps/agent/specialists/*
    learned:
      - Outer layer should be cheap and deterministic
      - Specialists need their own retry budget
    analogy_hooks:
      - "When someone asks about routing in agent frameworks"
      - "Cascading classifier patterns"
    ---

Field meanings:

- `concepts`: the abstract ideas this project taught the user. Used as
  the primary index for analogy matching.
- `files`: concrete artifacts. Useful when the explanation references
  real code in another project.
- `learned`: surprising lessons. Often the highest-signal lines for
  explanations.
- `analogy_hooks`: natural-language phrases that should pull this
  project into an explanation when they appear.

The retriever today uses simple keyword matching across name,
description, and body. As the schema fills in, retrieval can graduate
to embedding similarity. The script entry point stays the same; only
the scoring function changes.

## Feedback loop

When the user reacts to an explanation, capture the signal:

- "That analogy worked": append the matched memory file's title or a
  reusable phrase to its `analogy_hooks`.
- "No, relate it more to project X": add an entry under project X's
  `analogy_hooks` tied to the original question's key terms.

For now this is a manual edit Claude performs on the memory file. A
future enhancement is a `feedback.jsonl` ledger the retriever reads at
runtime to bias scores. Schema sketch:

    {"ts": "2026-05-03T13:21:00Z", "query": "vector search", "matched_file": "project_repolyze.md", "outcome": "worked"}
    {"ts": "...", "query": "vector search", "matched_file": "project_kairos.md", "outcome": "redirected_to:project_apply_job.md"}

The retriever can up-weight files that won and down-weight files that
the user redirected away from.
