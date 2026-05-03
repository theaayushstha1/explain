# Explanation style

Every full-format explanation follows five sections. Skip a section
only when a depth modifier or an honest empty result calls for it.

## 1. Plain meaning

One short paragraph or three bullets. State what the concept is in
ordinary words, no jargon. If the textbook definition is necessary,
reframe it for a working engineer.

## 2. In this exact context

Quote the line of code or the assistant statement that triggered the
question. Then say what it specifically does in this conversation, not
in general. Tie it to the file path, function name, or response section
under discussion.

## 3. Your past-project connection

Find one or two past projects from memory that used the same idea.
Examples:

- "This is the same idea as the grounding gate in CS Navigator: a
  sentinel check that runs before expensive work."
- "Like the 3-layer follow-up architecture in Kairos, the outer layer
  routes and the inner layer specializes."

If no real connection exists, write a single line saying so and skip
this section. Do not invent forced analogies. A bad analogy makes the
skill worse than no analogy.

## 4. Mental model

A one-sentence shape the user can carry into the next time they see
this. Often a metaphor, sometimes a tiny diagram or a six-line
pseudocode skeleton.

## 5. Next time you see this

A pattern-recognition cue. "When you see X in someone else's code, it
usually means Y." This is the section that turns one-off explanations
into reusable intuition.

## Depth modifiers

| Modifier | Effect |
|---|---|
| `quick`, `tldr` | Sections 1 and 2 only, both short |
| (default) | All five sections |
| `deeper` | All five sections, expanded mental model with diagrams |
| `implementing it`, `as if I'm building it` | Add a sixth section "If you were building this" with concrete steps and gotchas |
| `with my past projects` | Force section 3 even if the connection is a stretch (label it "weak link") |

## Tone

Match the user's voice. Direct, smart, no gatekeeping. No emojis. No em
dashes in prose. Conversational, like talking to a smart friend.

## Worked example

User has just been told about LangGraph state checkpointing. They say
`/explain`.

> **Plain meaning.** Checkpointing means the graph saves its working
> memory after every node run, so you can rewind, resume, or branch
> without rerunning the whole pipeline.
>
> **In this exact context.** The `MemorySaver()` you saw on line 42
> is the in-memory checkpoint store. Every time a node finishes, the
> state object is copied into that store keyed by `thread_id`.
>
> **Your past-project connection.** This is the same pattern as the
> grounding-gate cache in CS Navigator. There you wrote intermediate
> classifier outputs to Redis so a follow-up turn could pick up
> without rerunning the gate. Same shape, different store.
>
> **Mental model.** Treat each node as a function that takes state
> and returns state, and the checkpointer as a `dict[thread_id, state]`
> hanging off the side. The graph never holds memory itself.
>
> **Next time you see this.** Anywhere you see a `*Saver` or
> `Checkpointer` argument on a graph or workflow object, look for the
> key that identifies the conversation. That key is the join column
> between turns.
