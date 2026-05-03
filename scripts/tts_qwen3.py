#!/usr/bin/env python3
"""Qwen3-TTS streaming client for the explain skill.

Pipeline:
  1. Strip markdown / code blocks from input text.
  2. Chunk into sentence-sized pieces with abbreviation/decimal awareness.
  3. Send each chunk to the long-lived daemon over a Unix socket.
     If no daemon is running, auto-spawn `tts_daemon.py` and wait for it.
     If --no-daemon is passed, fall back to subprocess synthesis.
  4. As soon as a chunk's audio file lands, queue it for ordered playback.
  5. A background worker plays chunks via afplay in submission order.

Sub-300ms TTFA target on a warm daemon: each chunk is short, the model is
already loaded, and playback starts the moment the first chunk's mp3
exists. The daemon process keeps the model in MLX memory between calls.

Privacy: still 100% local. Daemon synthesis happens in-process with
mlx_audio. No network calls beyond the one-time HF model download.

Environment
-----------
EXPLAIN_TTS_DIR             required. Path to the qwen3-tts repo.
EXPLAIN_VOICE_NAME          required. Cloned-voice name registered in voices.json.
EXPLAIN_DAEMON_SOCK         optional. Default /tmp/explain-tts.sock.
EXPLAIN_DAEMON_AUTOSPAWN    optional. "0" disables auto-spawn. Default on.

Exit codes
----------
0  success
2  no input text
3  missing config
4  synthesis error
5  playback error
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

DEFAULT_SOCK = "/tmp/explain-tts.sock"
SCRIPT_DIR = Path(__file__).resolve().parent

# ------------ markdown stripper ----------------------------------------------

# strip code blocks (``` ... ```)
CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
# strip inline code `...`
INLINE_CODE_RE = re.compile(r"`[^`]+`")
# strip headings (#, ##, etc) at line start
HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)
# strip bold/italic markers
EMPHASIS_RE = re.compile(r"\*{1,3}([^*]+)\*{1,3}")
UNDERSCORE_RE = re.compile(r"_{1,3}([^_]+)_{1,3}")
# strip links [text](url) -> text
LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
# normalize em-dashes and weird whitespace
EM_DASH_RE = re.compile(r"\s*[—–]+\s*")


def clean_for_tts(text: str) -> str:
    text = CODE_BLOCK_RE.sub(" ", text)
    text = INLINE_CODE_RE.sub(" ", text)
    text = HEADING_RE.sub("", text)
    text = LINK_RE.sub(r"\1", text)
    text = EMPHASIS_RE.sub(r"\1", text)
    text = UNDERSCORE_RE.sub(r"\1", text)
    text = EM_DASH_RE.sub(", ", text)
    # collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()
    return text


# ------------ sentence chunker -----------------------------------------------

# Common abbreviations that should NOT trigger a sentence break
ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st",
    "etc", "vs", "vol", "no", "fig", "eg", "ie", "approx",
    "inc", "ltd", "co", "corp",
    "u.s", "u.k", "e.g", "i.e",
    "a.m", "p.m", "ph.d", "m.d", "b.a", "m.a",
}

# match a sentence-ending punctuation followed by whitespace + capital
SENTENCE_BOUNDARY_RE = re.compile(r"([.!?])\s+(?=[A-Z\"'(])")


def chunk_text(text: str, max_chars: int = 80, min_chars: int = 25) -> list[str]:
    """Split text into TTS-friendly chunks at sentence boundaries.

    Heuristics:
    - Avoid breaks inside common abbreviations (Dr., U.S., etc.).
    - Avoid breaks inside decimals (3.14).
    - If a "sentence" is shorter than min_chars, merge with the next.
    - If a sentence is longer than max_chars, hard-split at the nearest
      comma or whitespace under the limit.
    """
    text = text.strip()
    if not text:
        return []

    # candidate boundaries
    candidates: list[int] = []
    for m in SENTENCE_BOUNDARY_RE.finditer(text):
        end = m.end(1)  # position right after the punctuation
        # check what's right before the punctuation - is it an abbreviation or decimal?
        before = text[: m.start(1)]
        last_word = re.search(r"(\S+)$", before)
        if last_word:
            tok = last_word.group(1).lower().rstrip(".")
            if tok in ABBREVIATIONS:
                continue
            # decimal: digit before, digit after
            if before and before[-1].isdigit() and m.end() < len(text) and text[m.end()].isdigit():
                continue
        candidates.append(end)

    if not candidates:
        # no boundaries; hard-split if too long
        return _hard_split(text, max_chars)

    chunks: list[str] = []
    prev = 0
    for cut in candidates:
        seg = text[prev:cut].strip()
        if not seg:
            continue
        # if the running buffer is too short, defer
        if len(seg) < min_chars and chunks:
            chunks[-1] = (chunks[-1] + " " + seg).strip()
        else:
            chunks.append(seg)
        prev = cut
    tail = text[prev:].strip()
    if tail:
        if chunks and len(tail) < min_chars:
            chunks[-1] = (chunks[-1] + " " + tail).strip()
        else:
            chunks.append(tail)

    # enforce max_chars by splitting overly long chunks
    out: list[str] = []
    for c in chunks:
        if len(c) <= max_chars:
            out.append(c)
        else:
            out.extend(_hard_split(c, max_chars))
    return out


def _hard_split(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    cur = text.strip()
    while len(cur) > max_chars:
        # prefer comma boundary
        cut = cur.rfind(",", 0, max_chars)
        if cut < max_chars // 2:
            cut = cur.rfind(" ", 0, max_chars)
        if cut <= 0:
            cut = max_chars
        parts.append(cur[: cut + 1].strip())
        cur = cur[cut + 1 :].strip()
    if cur:
        parts.append(cur)
    return parts


# ------------ daemon client --------------------------------------------------


def daemon_alive(sock_path: str) -> bool:
    if not Path(sock_path).exists():
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1.5)
            s.connect(sock_path)
            s.sendall(b'{"action":"ping"}\n')
            data = b""
            while b"\n" not in data:
                buf = s.recv(4096)
                if not buf:
                    break
                data += buf
            resp = json.loads(data.decode().strip() or "{}")
            return bool(resp.get("ok"))
    except (OSError, json.JSONDecodeError, socket.timeout):
        return False


def spawn_daemon(sock_path: str, timeout_s: float = 30.0) -> bool:
    """Start the daemon in the background and wait for the socket to come up."""
    daemon_py = SCRIPT_DIR / "tts_daemon.py"
    if not daemon_py.exists():
        return False
    venv_py = Path(os.environ["EXPLAIN_TTS_DIR"]) / ".venv" / "bin" / "python"
    if not venv_py.exists():
        return False
    log_path = os.environ.get("EXPLAIN_DAEMON_LOG", "/tmp/explain-tts.log")
    with open(log_path, "ab", buffering=0) as logf:
        subprocess.Popen(
            [str(venv_py), str(daemon_py)],
            stdout=logf,
            stderr=logf,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if daemon_alive(sock_path):
            return True
        time.sleep(0.5)
    return False


def synth_via_daemon(sock_path: str, text: str, voice: str, out_path: str) -> dict:
    payload = json.dumps(
        {"action": "synth", "text": text, "voice": voice, "out_path": out_path}
    ).encode("utf-8") + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(300)
        s.connect(sock_path)
        s.sendall(payload)
        data = b""
        while b"\n" not in data:
            buf = s.recv(8192)
            if not buf:
                break
            data += buf
    line, _, _ = data.partition(b"\n")
    return json.loads(line.decode("utf-8"))


def synth_stream_via_daemon(sock_path: str, text: str, voice: str) -> dict:
    """Send a synth_stream request and read newline-delimited events.

    The daemon plays audio through the system default device in real time
    via mlx_audio's built-in player. We just track timing and surface the
    final result.
    """
    payload = json.dumps(
        {"action": "synth_stream", "text": text, "voice": voice}
    ).encode("utf-8") + b"\n"
    t_send = time.time()
    time_to_first_event_ms: int | None = None
    total_ms: int | None = None
    chars: int | None = None
    err: str | None = None
    ok = False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(600)
            s.connect(sock_path)
            s.sendall(payload)
            f = s.makefile("rb")
            first = True
            while True:
                line = f.readline()
                if not line:
                    if err is None and not ok:
                        err = "connection closed before done/error"
                    break
                if first:
                    time_to_first_event_ms = int((time.time() - t_send) * 1000)
                    first = False
                try:
                    evt = json.loads(line.decode("utf-8").strip())
                except json.JSONDecodeError as e:
                    err = f"bad event json: {e}"
                    break
                ev = evt.get("event")
                if ev == "done":
                    ok = True
                    total_ms = evt.get("total_ms")
                    chars = evt.get("chars")
                    break
                if ev == "error":
                    err = evt.get("message") or "unknown daemon error"
                    break
                # other events (started, audio_starting, etc.) - ignore
    except (OSError, socket.timeout) as e:
        err = f"socket error: {e}"

    elapsed_ms = int((time.time() - t_send) * 1000)
    result: dict = {
        "ok": ok,
        "total_ms": total_ms if total_ms is not None else elapsed_ms,
        "time_to_first_event_ms": time_to_first_event_ms,
    }
    if chars is not None:
        result["chars"] = chars
    if err is not None:
        result["error"] = err
    return result


# ------------ subprocess fallback --------------------------------------------


def synth_via_subprocess(text: str, voice: str, out_path: str) -> dict:
    venv_py = Path(os.environ["EXPLAIN_TTS_DIR"]) / ".venv" / "bin" / "python"
    voices_json = Path(os.environ["EXPLAIN_TTS_DIR"]) / "src" / "voices.json"
    if not venv_py.exists() or not voices_json.exists():
        return {"ok": False, "error": "subprocess fallback misconfigured"}
    voices = json.loads(voices_json.read_text())
    v = voices.get(voice)
    if not v:
        return {"ok": False, "error": f"unknown voice {voice}"}
    out_dir = os.path.dirname(out_path) or "."
    prefix = os.path.splitext(os.path.basename(out_path))[0]
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    cmd = [
        str(venv_py),
        "-m",
        "mlx_audio.tts.generate",
        "--model",
        os.environ.get(
            "EXPLAIN_TTS_MODEL",
            "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16",
        ),
        "--text",
        text,
        "--ref_audio",
        v["ref_audio"],
        "--ref_text",
        v.get("ref_text", ""),
        "--output_path",
        out_dir,
        "--file_prefix",
        prefix,
        "--audio_format",
        "mp3",
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=600, check=False
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "subprocess timeout"}
    if proc.returncode != 0:
        return {"ok": False, "error": proc.stderr or "subprocess failed"}
    actual = Path(out_dir) / f"{prefix}_000.mp3"
    if not actual.exists():
        return {"ok": False, "error": f"no output at {actual}"}
    return {"ok": True, "out_path": str(actual)}


# ------------ ordered playback worker ----------------------------------------


def play_worker(q: "queue.Queue[str | None]", stop_evt: threading.Event) -> None:
    afplay = "/usr/bin/afplay"
    while not stop_evt.is_set():
        try:
            item = q.get(timeout=0.5)
        except queue.Empty:
            continue
        if item is None:
            return
        if not Path(afplay).exists():
            print("afplay missing, skipping playback", file=sys.stderr)
            continue
        try:
            subprocess.run([afplay, item], check=False)
        except OSError as e:
            print(f"playback error: {e}", file=sys.stderr)


# ------------ main -----------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", default=None, help="Text to synthesize. Reads stdin if omitted.")
    parser.add_argument("--out", default=None, help="Concatenated output mp3 path. Default: temp.")
    parser.add_argument("--play", action="store_true", help="Auto-play chunks in order.")
    parser.add_argument(
        "--no-daemon",
        action="store_true",
        help="Skip the daemon entirely, use one subprocess per chunk.",
    )
    parser.add_argument(
        "--stream",
        action="store_true",
        help="Use the daemon's synth_stream action; daemon plays audio in real time.",
    )
    parser.add_argument(
        "--max-chunk-chars",
        type=int,
        default=80,
        help="Hard upper bound on chunk size before splitting. Smaller = faster TTFA.",
    )
    parser.add_argument(
        "--no-chunk",
        action="store_true",
        default=True,
        help="Synthesize the whole text in one call. Smooth playback, no inter-sentence gaps. Default on.",
    )
    parser.add_argument(
        "--chunked",
        action="store_false",
        dest="no_chunk",
        help="Force chunked + pipelined playback. Faster TTFA but inserts gaps when synth RTF < 1.",
    )
    args = parser.parse_args()

    text = args.text if args.text is not None else sys.stdin.read()
    text = clean_for_tts(text)
    if not text:
        print("no text provided", file=sys.stderr)
        return 2

    if "EXPLAIN_TTS_DIR" not in os.environ:
        print("EXPLAIN_TTS_DIR not set", file=sys.stderr)
        return 3
    voice = os.environ.get("EXPLAIN_VOICE_NAME")
    if not voice:
        print("EXPLAIN_VOICE_NAME not set", file=sys.stderr)
        return 3

    sock_path = os.environ.get("EXPLAIN_DAEMON_SOCK", DEFAULT_SOCK)
    autospawn = os.environ.get("EXPLAIN_DAEMON_AUTOSPAWN", "1") not in ("0", "false", "no")

    # ---- streaming path: daemon plays audio in real time ----
    if args.stream:
        stream_ready = daemon_alive(sock_path)
        if not stream_ready and autospawn:
            print("daemon not running, spawning (one-time ~10s warmup)...", file=sys.stderr)
            stream_ready = spawn_daemon(sock_path)
        if stream_ready:
            result = synth_stream_via_daemon(sock_path, text, voice)
            tff = result.get("time_to_first_event_ms")
            tot = result.get("total_ms")
            print(
                f"first event ms: {tff if tff is not None else 'n/a'}, "
                f"total ms: {tot if tot is not None else 'n/a'}",
                file=sys.stderr,
            )
            if result.get("ok"):
                return 0
            print(f"stream synth error: {result.get('error')}", file=sys.stderr)
            return 4
        print(
            "daemon unavailable for --stream, falling back to chunked subprocess path",
            file=sys.stderr,
        )
        # fall through to legacy path with daemon disabled
        args.no_daemon = True

    use_daemon = not args.no_daemon
    if use_daemon:
        if not daemon_alive(sock_path):
            if autospawn:
                print("daemon not running, spawning (one-time ~10s warmup)...", file=sys.stderr)
                if not spawn_daemon(sock_path):
                    print("daemon failed to start, falling back to subprocess", file=sys.stderr)
                    use_daemon = False
            else:
                print("daemon not running and autospawn disabled, using subprocess", file=sys.stderr)
                use_daemon = False

    if args.no_chunk:
        # Single-call synth: smooth playback (one mp3, one afplay), higher TTFA.
        chunks = [text]
    else:
        chunks = chunk_text(text, max_chars=args.max_chunk_chars)
    if not chunks:
        print("nothing to synthesize after chunking", file=sys.stderr)
        return 2

    tmpdir = Path(tempfile.mkdtemp(prefix="explain-tts-"))
    play_q: "queue.Queue[str | None]" = queue.Queue()
    stop_evt = threading.Event()
    play_thread: threading.Thread | None = None
    if args.play:
        play_thread = threading.Thread(
            target=play_worker, args=(play_q, stop_evt), daemon=True
        )
        play_thread.start()

    chunk_paths: list[str] = []
    first_chunk_t0 = time.time()
    for i, chunk in enumerate(chunks):
        out_path = str(tmpdir / f"chunk_{i:03d}.mp3")
        if use_daemon:
            resp = synth_via_daemon(sock_path, chunk, voice, out_path)
        else:
            resp = synth_via_subprocess(chunk, voice, out_path)
        if not resp.get("ok"):
            print(f"chunk {i} failed: {resp.get('error')}", file=sys.stderr)
            continue
        path = resp["out_path"]
        chunk_paths.append(path)
        if i == 0:
            print(
                f"first audio ready in {(time.time() - first_chunk_t0) * 1000:.0f}ms",
                file=sys.stderr,
            )
        if args.play:
            play_q.put(path)

    if args.play:
        play_q.put(None)
        if play_thread:
            play_thread.join()

    # Write final concatenated mp3 if --out was given
    if args.out and chunk_paths:
        final = Path(args.out).expanduser()
        final.parent.mkdir(parents=True, exist_ok=True)
        # mp3 concat by raw copy works for same-encoding files; ffmpeg is more robust
        ffmpeg = "/opt/homebrew/bin/ffmpeg"
        if Path(ffmpeg).exists() and len(chunk_paths) > 1:
            list_file = tmpdir / "list.txt"
            list_file.write_text(
                "".join(f"file '{p}'\n" for p in chunk_paths)
            )
            subprocess.run(
                [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
                 "-c", "copy", str(final)],
                capture_output=True, check=False,
            )
        else:
            with open(final, "wb") as out:
                for p in chunk_paths:
                    out.write(Path(p).read_bytes())
        print(str(final))
    else:
        for p in chunk_paths:
            print(p)

    return 0 if chunk_paths else 4


if __name__ == "__main__":
    sys.exit(main())
