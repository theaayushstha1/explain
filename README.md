# explain

A Claude Code skill that re-explains concepts by grounding them in your own past projects, then speaks the explanation back in your cloned voice. 100% local, 0 API keys.

## Pitch

Most AI explanations are textbook generic. This one isn't. `/explain` pulls from a memory pool of every project you've ever built (curated notes, your Obsidian vault, local source trees, your GitHub), finds the ones that share a shape with whatever you just asked about, and explains the new concept by tying it back to code you already wrote. Then it speaks the same explanation back in your own cloned voice, running entirely on your Mac via Qwen3-TTS and mlx_audio. No cloud, no API keys, no telemetry. The voice clip never leaves disk and only the explanation text ever touches the local model.

## Why this exists

Claude Code ships strong general explanations. The problem is that "general" is the ceiling. When you've already built a 3-layer routing graph in one project, a sentinel-gate cache in another, and a streaming chunker in a third, the right way to learn LangGraph checkpointers is "this is the same shape as that thing you wrote." Generic LLM explanations cannot do that, because they do not know what you have built. This skill closes that gap by running an aggregator over your own history and feeding the matches into the model before it composes the explanation.

The voice layer is the second half. Reading a five-section explanation while also doing the thing you were trying to do is split-brain. Hearing it in your own voice while you keep typing is not. That is the whole pitch.

## Architecture

```mermaid
flowchart LR
    U[User types /explain or natural-language trigger] --> R[retrieve_memories.py]
    R --> S1[Curated memory: ~/.claude/projects/-Users-$USER/memory/*.md]
    R --> S2[Obsidian vault: auto/obsidian_*.md]
    R --> S3[Local project scan: auto/local_*.md]
    R --> S4[GitHub repos: auto/github_*.md]
    R --> S5[Captured snapshots: auto/captured_*.md]
    S1 --> P[Ranked memory pool]
    S2 --> P
    S3 --> P
    S4 --> P
    S5 --> P
    P --> C[connections.md neighbor lookup]
    C --> E[5-section explanation composer]
    E --> T[tts_qwen3.py]
    T --> D[tts_daemon over Unix socket]
    D --> A[afplay]
    A --> SP[Speakers]
    E --> CHAT[Text streamed to chat]
```

## TTS pipeline

```mermaid
flowchart LR
    TXT[Cleaned explanation text] --> CL[Strip markdown, code, links]
    CL --> SOCK[Unix socket /tmp/explain-tts.sock]
    SOCK --> DM[tts_daemon.py warm process]
    DM --> MLX[mlx_audio.tts.generate]
    MLX --> Q3[Qwen3-TTS 1.7B BF16 model]
    Q3 --> CV[Cloned voice ref_audio + ref_text]
    CV --> MP3[Single mp3 file]
    MP3 --> AF[afplay]
    AF --> OUT[Speakers]
```

## Memory expansion

```mermaid
flowchart TB
    CUR[Curated entries you write by hand] --> POOL[Memory pool]
    OBS[Obsidian vault auto-indexer] --> POOL
    LOC[Local filesystem project scanner] --> POOL
    GH[GitHub repo indexer via gh CLI] --> POOL
    CAP[capture-project skill: SessionEnd hook auto-snapshots] --> POOL
    POOL --> JAC[build_connections.py: Jaccard pairwise similarity]
    JAC --> CON[connections.md cross-link map]
    POOL --> RET[retrieve_memories.py keyword ranker]
    CON --> EXP[/explain skill consumer/]
    RET --> EXP
```

The four indexers feed the same pool. `build_connections.py` runs offline and writes a `connections.md` neighbor map so the skill can mention "you also built X and Y on the same idea" beyond the single best match. The `capture-project` sibling skill auto-grows the pool: drop into a project directory, fire it once, and the snapshot lands in `auto/captured_*.md` for the next explanation to find.

## Requirements

| Requirement | Why |
|---|---|
| macOS on Apple Silicon (M1/M2/M3/M4) | mlx_audio targets Apple's MLX runtime |
| Python 3.10+ | f-strings, walrus, modern stdlib |
| ~10 GB RAM free while daemon is warm | Qwen3-TTS 1.7B BF16 weights resident in MLX memory |
| `ffmpeg` | Voice sample recording and mp3 concat |
| `gh` CLI (optional) | GitHub repo indexer |
| Obsidian (optional) | Vault indexer |
| `~5 GB` disk for the model download | One-time HuggingFace pull on first run |

## Install

Clone this repo wherever you keep side projects.

```bash
git clone https://github.com/theaayushstha1/explain ~/code/explain-eg
cd ~/code/explain-eg
```

Pull and install the Qwen3-TTS Mac wrapper. This is the upstream that actually owns the model loader and the voice cloning command.

```bash
git clone https://github.com/darrenoakey/tts ~/code/qwen3-tts
cd ~/code/qwen3-tts
./run install
```

`./run install` creates a venv at `~/code/qwen3-tts/.venv`, installs `mlx_audio`, and downloads the Qwen3-TTS 1.7B BF16 model from HuggingFace (~5 GB).

Record a 5-10 second reference clip in a quiet room. Talk naturally, do not read robotically.

```bash
~/code/explain-eg/scripts/record_voice.sh 30 1
```

Register that clip as a named voice in the Qwen3-TTS wrapper.

```bash
cd ~/code/qwen3-tts
./run clone-voice myvoice ~/path/to/your_voice_sample.wav
```

Replace `myvoice` with whatever name you want. That is the value you will set in `EXPLAIN_VOICE_NAME` below.

Set the two env vars in your shell rc.

```bash
echo 'export EXPLAIN_TTS_DIR="$HOME/code/qwen3-tts"' >> ~/.zshrc
echo 'export EXPLAIN_VOICE_NAME="myvoice"' >> ~/.zshrc
source ~/.zshrc
```

Symlink the skill into Claude Code so `/explain` resolves.

```bash
ln -s ~/code/explain-eg ~/.claude/skills/explain
```

Open any Claude Code session and type `/explain`. The first call of a session will spawn the daemon and pay a one-time ~5-10 second model load. Every call after that hits the warm process.

### Env var reference

| Variable | Purpose | Default |
|---|---|---|
| `EXPLAIN_TTS_DIR` | Path to the cloned `darrenoakey/tts` repo | required |
| `EXPLAIN_VOICE_NAME` | Voice name registered via `./run clone-voice` | required |
| `EXPLAIN_TTS_MODEL` | HF model id for the daemon to load | `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` |
| `EXPLAIN_DAEMON_SOCK` | Daemon Unix socket path | `/tmp/explain-tts.sock` |
| `EXPLAIN_DAEMON_PID` | Daemon pid file | `/tmp/explain-tts.pid` |
| `EXPLAIN_DAEMON_LOG` | Daemon log file | `/tmp/explain-tts.log` |
| `EXPLAIN_DAEMON_IDLE_AC` | Idle timeout on AC power, seconds | `900` |
| `EXPLAIN_DAEMON_IDLE_BATT` | Idle timeout on battery, seconds | `300` |
| `EXPLAIN_DAEMON_BATT_MIN` | Auto-exit below this battery percent | `20` |
| `EXPLAIN_DAEMON_AUTOSPAWN` | Set `0` to disable client auto-spawn | `1` |

## Usage

Trigger by typing `/explain` (with or without an argument) or by saying one of the natural-language phrases.

| Input | Behavior |
|---|---|
| `/explain` | Re-explain the previous assistant turn in full five-section format |
| `/explain <term>` | Focus on `<term>` inside the recent context |
| `quick explain` or `tldr explain` | Sections 1 and 2 only, both short |
| `explain deeper` | Full format, expanded mental model with diagrams |
| `explain like I'm implementing it` | Adds a sixth "If you were building this" section with concrete steps |
| `explain with my past projects` | Forces the past-project section even on weak links (labels them weak) |
| `/explain --no-voice`, `silent explain`, `mute` | Skip TTS for this turn |

The skill never auto-triggers on vague signals. It only fires on explicit asks. See `SKILL.md` for the full procedure and `references/explanation_style.md` for the format spec.

Manage the TTS daemon directly if you want.

```bash
./scripts/daemon_ctl.sh start    # spawn, wait for model_ready
./scripts/daemon_ctl.sh status   # uptime, power, battery
./scripts/daemon_ctl.sh stop     # SIGTERM and clean up
./scripts/daemon_ctl.sh tail     # follow the log
```

## Honest tradeoffs

This is a personal-fit project. Some sharp edges on purpose, others because the underlying model is what it is.

- **Cold start is real.** First call of a session pays ~5-10 seconds of model load. The daemon stays warm after that until idle timeout (15 min on AC, 5 min on battery, auto-exit below 20% battery).
- **Synthesis is slower than playback.** Qwen3-TTS 1.7B has RTF ~0.5x on M-series silicon. A 30 second explanation takes ~10-20 seconds to synth on a warm daemon. Single-call full-synth-then-play is the chosen architecture for that reason. Streaming was tried; the player chews through chunks faster than the synth can produce them, so audible gaps open up between sentences. If you swap to a faster RTF model (a 0.6B variant, for example), set `EXPLAIN_TTS_MODEL` and try `--stream`.
- **RAM cost.** ~10 GB resident while the daemon is alive. Fine on 16 GB+ machines, tight on 8 GB.
- **Apple Silicon only.** mlx_audio is the underlying lib and it targets MLX. No CUDA path, no Linux path. This is a Mac toy.
- **Memory pool aggregator is opinionated.** The four indexers (curated + Obsidian + local + GitHub + captured) currently hardcode source paths and exclusion rules tuned for one filesystem. You will want to fork and edit the path constants in `retrieve_memories.py` and the capture-project skill if your layout differs. Treat the aggregator as a starting point, not a library.
- **Single-user voice clone.** Qwen3-TTS does zero-shot cloning from one reference clip. Quality is good, not studio. If the fidelity bothers you, the GPT-SoVITS fine-tune adapter is sketched in `references/tts_providers.md` (planned, not built).

## Privacy

Everything runs on your machine.

- The HuggingFace model download is the only network call this skill ever makes, and it happens exactly once during install.
- The voice reference clip stays on disk under `~/code/qwen3-tts/voice_samples/` (or wherever you put it). Only the registered voice name is referenced at synthesis time.
- Memory files stay in `~/.claude/projects/-Users-$USER/memory/`. Nothing leaves that directory.
- Only the final explanation text is passed to the local synth process. No memory snippets, no project paths, no metadata.

If you want to verify, the daemon binds a Unix socket under `/tmp` and never opens a network port. `lsof -p $(cat /tmp/explain-tts.pid) | grep -i tcp` returns nothing.

## Roadmap

- **Real-time streaming.** Today text streams to chat first, then audio plays. The next iteration is sentence-chunked synth with ordered playback. Currently blocked on Qwen3 RTF; a 0.6B variant or a faster decoder unblocks it.
- **GPT-SoVITS fine-tune.** Train on 1-30 minutes of voice samples for higher fidelity. Drops in as a sibling adapter behind the same contract.
- **Speaker embedding cache.** Today the ref_audio is re-encoded per-call inside `generate_audio`. Caching the speaker embedding once at daemon load shaves seconds off every synth.
- **Embedding-based retrieval.** The retriever is keyword overlap with field weighting today. Good enough for ~30 files at ~80 KB. Once the corpus grows past that, swap the scoring function for sentence-transformers cosine similarity. Storage and CLI stay identical.
- **Feedback ledger.** `feedback.jsonl` that biases retrieval scores toward analogies that landed and away from ones the user redirected from. Schema sketched in `references/memory_schema.md`.

## Prior art and credits

This skill is a remix. Crediting honestly:

- [`tcmartin24/claude-tts`](https://github.com/tcmartin24/claude-tts) reaches the same persistent-subprocess + full-synth-then-play conclusion. The daemon design here is informed by that one.
- [`eris-ths/eris-voice`](https://github.com/eris-ths/eris-voice) hits RTF ~1.0+ in fast mode and is the proof point that streaming becomes viable once synth keeps up with playback.
- [`Blaizzy/mlx-audio`](https://github.com/Blaizzy/mlx-audio) is the underlying library doing all the actual model work. None of this exists without that project.
- [`kapi2800/qwen3-tts-apple-silicon`](https://github.com/kapi2800/qwen3-tts-apple-silicon) is the voice-cloning baseline; the `./run clone-voice` flow is borrowed wholesale.

If any of those projects feel like the right fit for your use case, use them directly. This skill exists because I wanted the memory-grounding layer welded onto the front of the TTS pipeline, and that piece is specific enough to my filesystem that a personal repo made more sense than a PR upstream.

## License

MIT. See the `LICENSE` file at the repo root.

---

_GitHub topics: `claude-code` · `tts` · `voice-cloning` · `qwen3` · `mlx` · `apple-silicon` · `personal-knowledge-management` · `macos` · `local-first` · `explain-engine`_
