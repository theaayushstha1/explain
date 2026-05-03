# TTS providers

The skill is a personalized explanation engine first and a voice
player second. TTS is pluggable behind a common adapter contract.

## Adapter contract

Every adapter is a script that:

1. Reads explanation text from `--text` or stdin.
2. Synthesizes audio.
3. Writes the audio file to disk and prints the absolute path on
   stdout.
4. Optionally auto-plays with `afplay` when `--play` is passed.
5. Receives ONLY the final explanation text. No memory entries, no
   project paths, no voice samples.

Exit codes:

- `0` success
- `2` missing input
- `3` missing config (env vars, repo path, registered voice)
- `4` provider error

## Adapters

| Provider | Status | Script |
|---|---|---|
| Qwen3-TTS via `darrenoakey/tts` (local, MLX, Apple Silicon) | v1, primary | `scripts/tts_qwen3.py` |
| GPT-SoVITS fine-tune on user-supplied samples (local) | Planned, fidelity upgrade | `scripts/tts_gptsovits.py` |
| Direct Qwen3-TTS in-process (no shell-out) | Planned, lower latency | `scripts/tts_qwen3_native.py` |

### Qwen3-TTS via darrenoakey/tts (v1)

Why this one: native Apple Silicon via MLX, fully offline, free, sub-100ms
latency in interactive mode, voice cloning from a 5-10 second reference
clip. The user's voice is registered once with `./run clone-voice` and
reused across every explanation.

Required env vars:

- `EXPLAIN_TTS_DIR`: absolute path to a clone of
  `https://github.com/darrenoakey/tts`. Clone it anywhere on disk and
  point this variable at it.
- `EXPLAIN_VOICE_NAME`: the name registered via `./run clone-voice`.

Setup steps:

    git clone https://github.com/darrenoakey/tts /your/preferred/path
    cd /your/preferred/path
    ./run install
    ./run clone-voice myvoice /path/to/clean_5s_or_more_recording.wav

In `~/.zshrc`:

    export EXPLAIN_TTS_DIR=/your/preferred/path
    export EXPLAIN_VOICE_NAME=myvoice

If either variable is unset, the adapter exits `3` with a clear message
and the skill continues silently in text-only mode.

### GPT-SoVITS fine-tune (planned)

For maximum fidelity to the user's voice, fine-tune GPT-SoVITS on a
larger collection of voice samples (1-30 minutes of clean audio). The
training run takes around 30 minutes on an M-series Mac. Output is a
checkpoint that drops into a sibling adapter (`tts_gptsovits.py`)
matching the same contract above.

Trigger to switch: when zero-shot Qwen3 cloning hits a fidelity ceiling
the user is unhappy with, swap adapters by changing the script path in
SKILL.md step 4. Nothing else in the skill changes.

### Direct Qwen3-TTS in-process (planned)

The current adapter shells out to the `./run` wrapper, which spins up a
Python subprocess for every call. A native adapter that imports the
Qwen3-TTS library directly removes that startup cost and matters more
once streaming is on. Same contract; replaces the subprocess with a
persistent inference handle.

## Streaming roadmap

Today: full text streams to chat, then audio synthesizes and plays.
Audio follows by a few seconds.

Goal: real-time narrated streaming so the user reads and hears at
roughly the same time.

Architecture:

    User asks explanation question
            |
            v
    Skill activates, retriever runs
            |
            v
    Assistant streams explanation text
            |
            v
    Chunker detects sentence/paragraph boundaries
            |
            v
    TTS queue worker synthesizes each chunk in parallel
            |
            v
    Audio player plays chunks in order, even if later chunks finish synthesis first
            |
            v
    Interrupt path: pkill on new turn, pause/resume on hotkey

Constraints:

- Do not wait for the full response before starting TTS.
- Do not synthesize at token granularity. Wait for stable boundaries
  (one sentence, or one short paragraph).
- Preserve order strictly. Chunk N plays only after chunks 0..N-1 have
  started.
- Allow interrupt. New turn or explicit "stop" kills the player and
  drops the queue.

Implementation notes:

- Qwen3-TTS supports streaming inference natively. The native in-process
  adapter is what unlocks chunk-level synthesis without subprocess
  overhead.
- A small Python coordinator runs alongside the explanation: consume
  text chunks from a fifo, push to a thread pool of TTS jobs, enqueue
  results into an ordered playback worker driven by a
  `threading.Condition`.
- For interrupt, write a pid file (e.g. `/tmp/explain-tts.pid`); a
  `stop` script sends SIGTERM and clears the queue.

The piece blocking this today is that Claude Code does not expose a
token-level stream hook to skill scripts. The streaming coordinator
will likely need to run as its own program that owns the LLM call (via
the Anthropic SDK directly) rather than as a sidecar to Claude Code's
own stream. That is the v2 work.
