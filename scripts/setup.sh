#!/usr/bin/env bash
#
# setup.sh - Bootstrap the explain skill on a new machine.
#
# Walks through:
#   1. Apple Silicon check
#   2. ffmpeg check
#   3. Cloning Qwen3-TTS to ~/code/qwen3-tts
#   4. Installing the model (~5GB download)
#   5. Recording a voice sample
#   6. Cloning the voice into Qwen3-TTS
#   7. Printing env vars and the recommended symlink
#
# Idempotent: safe to re-run. Steps that are already done are skipped.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TTS_DIR="${EXPLAIN_TTS_DIR:-$HOME/code/qwen3-tts}"
TTS_REPO_URL="https://github.com/darrenoakey/tts"

bold()   { printf '\033[1m%s\033[0m\n' "$*"; }
info()   { printf '  %s\n' "$*"; }
warn()   { printf '\033[33m  ! %s\033[0m\n' "$*"; }
ok()     { printf '\033[32m  ok %s\033[0m\n' "$*"; }
err()    { printf '\033[31m  x %s\033[0m\n' "$*" >&2; }

prompt() {
    # prompt "Question" [default]
    local question="$1"
    local default="${2:-}"
    local answer
    if [ -n "$default" ]; then
        read -r -p "  $question [$default]: " answer
        printf '%s' "${answer:-$default}"
    else
        read -r -p "  $question: " answer
        printf '%s' "$answer"
    fi
}

# ---------------------------------------------------------------------------
# Step 1. Architecture check
# ---------------------------------------------------------------------------
bold "Step 1/7: checking architecture"
ARCH="$(uname -m)"
if [ "$ARCH" = "arm64" ]; then
    ok "Apple Silicon detected ($ARCH)"
else
    warn "Architecture is $ARCH, not arm64."
    warn "Qwen3-TTS is tuned for Apple Silicon (MPS). Performance on other"
    warn "architectures has not been tested here. You may want to use a"
    warn "different TTS adapter."
    answer="$(prompt "Continue anyway? (y/N)" "N")"
    case "$answer" in
        y|Y|yes|YES) : ;;
        *) err "Aborting."; exit 1 ;;
    esac
fi
echo

# ---------------------------------------------------------------------------
# Step 2. ffmpeg check
# ---------------------------------------------------------------------------
bold "Step 2/7: checking ffmpeg"
if command -v ffmpeg >/dev/null 2>&1; then
    ok "ffmpeg found at $(command -v ffmpeg)"
else
    err "ffmpeg not found."
    info "Install with:"
    info "    brew install ffmpeg"
    info "Then re-run this script."
    exit 1
fi
echo

# ---------------------------------------------------------------------------
# Step 3. Clone Qwen3-TTS
# ---------------------------------------------------------------------------
bold "Step 3/7: cloning Qwen3-TTS to $TTS_DIR"
if [ -d "$TTS_DIR/.git" ]; then
    ok "Repo already exists at $TTS_DIR (skipping clone)"
else
    mkdir -p "$(dirname "$TTS_DIR")"
    git clone "$TTS_REPO_URL" "$TTS_DIR"
    ok "Cloned $TTS_REPO_URL -> $TTS_DIR"
fi
echo

# ---------------------------------------------------------------------------
# Step 4. Install model
# ---------------------------------------------------------------------------
bold "Step 4/7: installing the Qwen3-TTS model (this downloads ~5GB)"
if [ -f "$TTS_DIR/.install_marker" ]; then
    ok "Install marker found, skipping. Delete $TTS_DIR/.install_marker to force reinstall."
else
    info "Running ./run install in $TTS_DIR"
    (cd "$TTS_DIR" && ./run install)
    touch "$TTS_DIR/.install_marker"
    ok "Install complete"
fi
echo

# ---------------------------------------------------------------------------
# Step 5. Record voice sample
# ---------------------------------------------------------------------------
bold "Step 5/7: recording a voice sample"
info "We'll use the bundled scripts/record_voice.sh helper."
info "It records 30s from your default Mac mic and saves a .wav."
echo
answer="$(prompt "Record a new sample now? (Y/n)" "Y")"
SAMPLE_PATH=""
case "$answer" in
    n|N|no|NO)
        info "Skipping recording."
        SAMPLE_PATH="$(prompt "Path to an existing .wav sample (leave blank to skip cloning)" "")"
        ;;
    *)
        bash "$SCRIPT_DIR/record_voice.sh"
        # record_voice.sh writes into voice_samples/ with timestamped name.
        # Pick the most recent sample.
        SAMPLE_DIR="${EXPLAIN_VOICE_SAMPLES_DIR:-$REPO_DIR/voice_samples}"
        SAMPLE_PATH="$(ls -t "$SAMPLE_DIR"/sample_*.wav 2>/dev/null | head -n 1 || true)"
        if [ -n "$SAMPLE_PATH" ]; then
            ok "Recorded $SAMPLE_PATH"
        else
            warn "Could not find a recorded sample under $SAMPLE_DIR."
        fi
        ;;
esac
echo

# ---------------------------------------------------------------------------
# Step 6. Clone voice
# ---------------------------------------------------------------------------
bold "Step 6/7: registering the voice with Qwen3-TTS"
VOICE_NAME=""
if [ -n "$SAMPLE_PATH" ] && [ -f "$SAMPLE_PATH" ]; then
    VOICE_NAME="$(prompt "Pick a name for this voice" "myvoice")"
    info "Running ./run clone-voice $VOICE_NAME $SAMPLE_PATH"
    (cd "$TTS_DIR" && ./run clone-voice "$VOICE_NAME" "$SAMPLE_PATH")
    ok "Voice '$VOICE_NAME' registered"
else
    warn "No sample available; skipping voice clone."
    warn "Run ./run clone-voice <name> <path-to-wav> in $TTS_DIR when ready."
fi
echo

# ---------------------------------------------------------------------------
# Step 7. Final instructions
# ---------------------------------------------------------------------------
bold "Step 7/7: finishing touches"
echo
info "Add these lines to your ~/.zshrc (or shell rc file):"
echo
printf '    export EXPLAIN_TTS_DIR=%s\n' "\$HOME/code/qwen3-tts"
if [ -n "$VOICE_NAME" ]; then
    printf '    export EXPLAIN_VOICE_NAME=%s\n' "$VOICE_NAME"
else
    printf '    export EXPLAIN_VOICE_NAME=<your-voice-name>\n'
fi
echo
info "Then reload your shell:  source ~/.zshrc"
echo
info "To make this skill discoverable to Claude Code, symlink it into your"
info "skills directory:"
echo
printf '    ln -s "%s" ~/.claude/skills/explain\n' "$REPO_DIR"
echo
ok "Setup complete."
