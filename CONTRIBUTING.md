# Contributing

This is a personal-use skill, scratch-built to fit one workflow. That said,
PRs are welcome where they keep the project useful for others without bending
it into something it isn't.

## What's in scope

- Bug fixes (anything that crashes, hangs, or produces wrong output).
- Additional memory sources. Right now the explanation engine pulls from a
  fixed set; adapters for Notion, Linear, Obsidian, Apple Notes, etc. are all
  fair game.
- Other TTS adapters as opt-in providers. Qwen3-TTS is the default because
  it's local and fast on Apple Silicon, but F5-TTS, GPT-SoVITS, and
  ElevenLabs (cloud) make sense as alternatives for users with different
  hardware or quality targets.
- Linux / CUDA support. The current code paths assume macOS + MPS; cleaning
  up those assumptions so a Linux box with an NVIDIA GPU works out of the
  box would be great.

## Design philosophy

Three rules to keep in mind when proposing changes:

1. **Local-first.** No required cloud calls in the default path. Cloud
   providers are opt-in and clearly marked.
2. **Adapters stay thin.** A new TTS adapter should be a small file that
   speaks the existing interface. Don't leak provider-specific config into
   the rest of the codebase.
3. **The explanation engine is independent of the TTS layer.** You should be
   able to swap TTS for a text printer without touching the explanation
   logic, and vice versa.

## Process

Open an issue first if you're proposing a non-trivial change. For small
fixes, send a PR directly with a short description of what broke and how
you reproduced it.
