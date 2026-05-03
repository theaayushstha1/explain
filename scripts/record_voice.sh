#!/usr/bin/env bash
# Records a voice sample for cloning into Qwen3-TTS.
#
# Usage:
#   ./record_voice.sh                       # 30s from MacBook Pro Mic (device 1)
#   ./record_voice.sh 45                    # 45 second clip
#   ./record_voice.sh 30 2                  # 30s from device 2 (AirPods)
#
# List input devices with:
#   ffmpeg -f avfoundation -list_devices true -i "" 2>&1 | grep "audio devices" -A 20

set -euo pipefail

DURATION=${1:-30}
DEVICE_INDEX=${2:-1}
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT_DIR="${EXPLAIN_VOICE_SAMPLES_DIR:-$PROJECT_ROOT/voice_samples}"
mkdir -p "$OUT_DIR"
TS=$(date +%Y%m%d_%H%M%S)
OUT="$OUT_DIR/sample_$TS.wav"

cat <<EOF
================================================================
Voice sample recording

Length:  $DURATION seconds
Device:  index $DEVICE_INDEX (MacBook Pro Mic by default)
Output:  $OUT

Read this aloud (naturally, not robotically). If you finish before the
timer, keep going on whatever comes to mind:

----------------------------------------------------------------
Hey, I'm recording a voice sample so the explain skill can play
things back in my own voice. I want it to pick up my pacing, my
tone, and how I actually sound when I'm thinking out loud. So
I'll read a couple of sentences, then just keep talking about
whatever's on my mind, like I'm explaining a project to a friend.
The first time I built a multi agent system, I thought routing
was going to be the hardest part. Turns out the hardest part was
making the agents shut up at the right moment.
----------------------------------------------------------------

Recording starts in 3 seconds. Stay quiet for the first half second,
then talk.
EOF

say -r 220 "Recording starts in three"
sleep 0.7
say -r 220 "two"
sleep 0.6
say -r 220 "one"
sleep 0.4
say -r 220 "Talk now"
sleep 0.3

ffmpeg -hide_banner -loglevel warning \
  -f avfoundation -i ":$DEVICE_INDEX" \
  -t "$DURATION" \
  -ac 1 -ar 24000 -sample_fmt s16 \
  -y "$OUT"

say -r 220 "Stopped. Playing back."
echo
echo "Saved: $OUT"
SIZE=$(stat -f%z "$OUT")
echo "Size:  ${SIZE} bytes"
if [ "$SIZE" -lt 10000 ]; then
  echo "WARNING: file is tiny. Mic permission may be denied. Check"
  echo "  System Settings -> Privacy & Security -> Microphone"
  echo "and confirm Claude Code (or your terminal) is allowed."
  exit 2
fi

echo "Playing back so you can verify..."
afplay "$OUT"
echo
echo "Done. Use this path:"
echo "$OUT"
