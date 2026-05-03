#!/usr/bin/env python3
"""Persistent Qwen3-TTS daemon for the explain skill.

Loads the MLX model once into Apple Silicon memory and serves synthesis
requests over a Unix socket. Eliminates the ~5-10s subprocess cold start
that subprocess-mode TTS pays per call.

Battery-aware lifecycle:
- Idle timeout 15 min on AC power, 5 min on battery (configurable).
- Auto-exits when battery drops below 20% to avoid eating power in cafes.
- pid + socket files cleaned up on shutdown.

Protocol (newline-delimited JSON over Unix socket):

    -> {"action":"ping"}
    <- {"ok":true,"uptime_s":42,"power":"ac","battery_pct":78}

    -> {"action":"synth","text":"...","voice":"default","out_path":"/tmp/x.mp3"}
    <- {"ok":true,"out_path":"/tmp/x_000.mp3","duration_ms":1234}

    -> {"action":"shutdown"}
    <- {"ok":true}

Environment
-----------
EXPLAIN_TTS_DIR              required. Path to the qwen3-tts repo (for voices.json).
EXPLAIN_TTS_MODEL            optional. Default mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16.
EXPLAIN_DAEMON_SOCK          optional. Default /tmp/explain-tts.sock.
EXPLAIN_DAEMON_PID           optional. Default /tmp/explain-tts.pid.
EXPLAIN_DAEMON_LOG           optional. Default /tmp/explain-tts.log.
EXPLAIN_DAEMON_IDLE_AC       optional seconds. Default 900 (15 min).
EXPLAIN_DAEMON_IDLE_BATT     optional seconds. Default 300 (5 min).
EXPLAIN_DAEMON_BATT_MIN      optional pct. Default 20 (auto-exit below this).

Usage
-----
    python3 tts_daemon.py
    EXPLAIN_DAEMON_IDLE_AC=3600 python3 tts_daemon.py    # keep warm 1h on AC
"""

from __future__ import annotations

import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

# ----- config from env --------------------------------------------------------

TTS_DIR_ENV = os.environ.get("EXPLAIN_TTS_DIR")
if not TTS_DIR_ENV:
    print("EXPLAIN_TTS_DIR not set", file=sys.stderr)
    sys.exit(2)
TTS_DIR = Path(TTS_DIR_ENV).expanduser()

MODEL_ID = os.environ.get(
    "EXPLAIN_TTS_MODEL", "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16"
)
SOCK_PATH = os.environ.get("EXPLAIN_DAEMON_SOCK", "/tmp/explain-tts.sock")
PID_PATH = os.environ.get("EXPLAIN_DAEMON_PID", "/tmp/explain-tts.pid")
LOG_PATH = os.environ.get("EXPLAIN_DAEMON_LOG", "/tmp/explain-tts.log")
IDLE_AC = int(os.environ.get("EXPLAIN_DAEMON_IDLE_AC", "900"))
IDLE_BATT = int(os.environ.get("EXPLAIN_DAEMON_IDLE_BATT", "300"))
BATT_MIN = int(os.environ.get("EXPLAIN_DAEMON_BATT_MIN", "20"))

VOICES_JSON = TTS_DIR / "src" / "voices.json"

# ----- bootstrap --------------------------------------------------------------

start_ts = time.time()
last_request_ts = start_ts
shutdown_evt = threading.Event()
synth_in_flight = threading.Event()

# All MLX work must run on a single thread (the GPU stream is thread-local).
# Connection handlers push synth requests onto this queue and wait for a result.
# Each item is a dict with a "kind" tag so the worker can dispatch:
#   {"kind":"synth", "req":..., "evt":..., "holder":...}
#   {"kind":"stream","req":..., "events": queue.Queue}
synth_queue: "queue.Queue[dict | None]" = queue.Queue()


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}\n"
    sys.stdout.write(line)
    sys.stdout.flush()
    try:
        with open(LOG_PATH, "a") as f:
            f.write(line)
    except OSError:
        pass


def power_state() -> tuple[str, int]:
    """Return (ac|battery|unknown, percentage)."""
    try:
        out = subprocess.check_output(
            ["pmset", "-g", "batt"], text=True, timeout=2
        )
    except (subprocess.SubprocessError, OSError):
        return ("unknown", 100)
    on_ac = "AC Power" in out
    pct = 100
    for line in out.splitlines():
        if "%" not in line:
            continue
        for tok in line.split():
            stripped = tok.rstrip(";").rstrip("%")
            if stripped.isdigit():
                pct = int(stripped)
                break
        break
    return ("ac" if on_ac else "battery", pct)


def idle_watcher() -> None:
    while not shutdown_evt.is_set():
        time.sleep(15)
        if shutdown_evt.is_set():
            return
        state, pct = power_state()
        if state == "battery" and pct < BATT_MIN:
            log(f"battery {pct}% < {BATT_MIN}%; auto-shutdown")
            shutdown(reason="low battery")
            return
        # Don't count idle while a synth is in flight (streaming generation can
        # exceed IDLE_BATT silently between audio_starting and done events).
        if synth_in_flight.is_set() or not synth_queue.empty():
            continue
        idle = time.time() - last_request_ts
        timeout = IDLE_BATT if state == "battery" else IDLE_AC
        if idle > timeout:
            log(f"idle {int(idle)}s on {state} (limit {timeout}s); auto-shutdown")
            shutdown(reason="idle timeout")
            return


def shutdown(reason: str = "request") -> None:
    if shutdown_evt.is_set():
        return
    log(f"shutting down: {reason}")
    shutdown_evt.set()
    try:
        os.kill(os.getpid(), signal.SIGTERM)
    except ProcessLookupError:
        pass


def cleanup(*_args) -> None:
    shutdown_evt.set()
    try:
        sock.close()
    except (OSError, NameError):
        pass
    for p in (SOCK_PATH, PID_PATH):
        try:
            os.unlink(p)
        except OSError:
            pass
    sys.exit(0)


# ----- voice metadata ---------------------------------------------------------

if not VOICES_JSON.exists():
    log(f"missing {VOICES_JSON}; cannot resolve voices")
    sys.exit(3)

try:
    voices = json.loads(VOICES_JSON.read_text())
except (OSError, json.JSONDecodeError) as e:
    log(f"failed reading voices.json: {e}")
    sys.exit(3)

# Model is loaded by the main thread (which is also the synth thread) below.
# This is critical: MLX's GPU stream is thread-local, so the thread that loads
# the model must also be the one that calls generate_audio.
model = None
model_ready = threading.Event()

# The generate_audio symbol is imported up here so it's resolvable from
# _synth_inline (which runs on the main thread after model_ready is set).
from mlx_audio.tts.generate import generate_audio  # noqa: E402

# ----- request handlers -------------------------------------------------------


def _synth_inline(req: dict) -> dict:
    """Runs only on the dedicated synth thread (model owner of MLX GPU stream)."""
    text = (req.get("text") or "").strip()
    voice_name = req.get("voice") or os.environ.get("EXPLAIN_VOICE_NAME") or "default"
    out_path = req.get("out_path")
    if not text:
        return {"ok": False, "error": "empty text"}

    voice = voices.get(voice_name)
    if not voice:
        return {"ok": False, "error": f"unknown voice {voice_name!r}"}

    ref_audio = voice.get("ref_audio")
    ref_text = voice.get("ref_text")

    if not out_path:
        out_path = f"/tmp/explain-tts-{int(time.time() * 1000)}.mp3"
    out_dir = os.path.dirname(out_path) or "."
    prefix = os.path.splitext(os.path.basename(out_path))[0]
    Path(out_dir).mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    try:
        generate_audio(
            text=text,
            model=model,
            ref_audio=ref_audio,
            ref_text=ref_text,
            output_path=out_dir,
            file_prefix=prefix,
            audio_format="mp3",
            verbose=False,
        )
    except Exception as e:
        import traceback
        log(f"synth exception: {e}\n{traceback.format_exc()}")
        return {"ok": False, "error": f"synth failed: {e}"}

    actual = Path(out_dir) / f"{prefix}_000.mp3"
    if not actual.exists() or actual.stat().st_size == 0:
        return {"ok": False, "error": f"no audio produced at {actual}"}

    return {
        "ok": True,
        "out_path": str(actual),
        "duration_ms": int((time.time() - t0) * 1000),
    }


def _synth_stream_inline(req: dict, events: "queue.Queue[dict]") -> None:
    """Streaming synth on the dedicated synth thread.

    Emits events into `events` queue:
      {"event":"audio_starting"}
      {"event":"done","total_ms":...,"chars":...}
      {"event":"error","message":"..."}
    The "started" event is emitted by the connection handler; this function
    only emits audio_starting/done/error so timing reflects the MLX handoff.
    """
    text = (req.get("text") or "").strip()
    voice_name = req.get("voice") or os.environ.get("EXPLAIN_VOICE_NAME") or "default"
    started_ts = req.get("_started_ts") or time.time()

    if not text:
        events.put({"event": "error", "message": "empty text"})
        return

    voice = voices.get(voice_name)
    if not voice:
        events.put({"event": "error", "message": f"unknown voice {voice_name!r}"})
        return

    ref_audio = voice.get("ref_audio")
    ref_text = voice.get("ref_text")

    # mlx_audio's RTF on this hardware is ~0.5x: synth is slower than playback,
    # so a small streaming_interval underruns the buffer and stutters. Default
    # 2.0s gives the synth thread room to stay ahead of the player. Override
    # via env var if a different model has higher RTF.
    streaming_interval = float(os.environ.get("EXPLAIN_STREAM_INTERVAL", "2.0"))

    events.put({"event": "audio_starting"})
    try:
        generate_audio(
            text=text,
            model=model,
            ref_audio=ref_audio,
            ref_text=ref_text,
            stream=True,
            play=True,
            save=False,
            streaming_interval=streaming_interval,
            verbose=False,
        )
    except Exception as e:
        import traceback
        log(f"synth_stream exception: {e}\n{traceback.format_exc()}")
        events.put({"event": "error", "message": f"synth_stream failed: {e}"})
        return

    events.put({
        "event": "done",
        "total_ms": int((time.time() - started_ts) * 1000),
        "chars": len(text),
    })


def synth_main_loop() -> None:
    """Runs on the MAIN thread. Loads the model, then services the synth queue.

    MLX's GPU stream is thread-local; the model must be loaded and used in the
    same thread. The socket accept loop runs on a separate thread.
    """
    global model
    log(f"loading model {MODEL_ID} ...")
    t0 = time.time()
    from mlx_audio.tts.utils import load_model  # noqa: WPS433 (deferred import)
    model = load_model(model_path=MODEL_ID)
    log(f"model ready in {time.time() - t0:.1f}s")
    model_ready.set()

    while not shutdown_evt.is_set():
        try:
            item = synth_queue.get(timeout=1)
        except queue.Empty:
            continue
        if item is None:
            return
        kind = item.get("kind")
        if kind == "synth":
            req = item["req"]
            evt = item["evt"]
            holder = item["holder"]
            synth_in_flight.set()
            try:
                holder["resp"] = _synth_inline(req)
            except Exception as e:
                holder["resp"] = {"ok": False, "error": str(e)}
            finally:
                synth_in_flight.clear()
                evt.set()
        elif kind == "stream":
            req = item["req"]
            events = item["events"]
            synth_in_flight.set()
            try:
                _synth_stream_inline(req, events)
            except Exception as e:
                events.put({"event": "error", "message": str(e)})
            finally:
                synth_in_flight.clear()
        else:
            log(f"unknown queue item kind {kind!r}")


def handle_synth(req: dict) -> dict:
    """Connection-thread side: enqueue a synth request and wait for the worker."""
    evt = threading.Event()
    holder: dict = {}
    synth_queue.put({"kind": "synth", "req": req, "evt": evt, "holder": holder})
    if not evt.wait(timeout=600):
        return {"ok": False, "error": "synth timeout"}
    return holder.get("resp", {"ok": False, "error": "no response"})


def handle_request(req: dict) -> dict:
    global last_request_ts
    last_request_ts = time.time()
    action = req.get("action", "synth")
    if action == "ping":
        state, pct = power_state()
        return {
            "ok": True,
            "uptime_s": int(time.time() - start_ts),
            "power": state,
            "battery_pct": pct,
            "model": MODEL_ID,
            "model_ready": model_ready.is_set(),
        }
    if action == "shutdown":
        threading.Thread(
            target=lambda: (time.sleep(0.1), shutdown(reason="client request")),
            daemon=True,
        ).start()
        return {"ok": True}
    if action == "synth":
        return handle_synth(req)
    if action == "synth_stream":
        # Streaming is handled inline in handle_client; should not reach here.
        return {"ok": False, "error": "synth_stream must be handled by streaming path"}
    return {"ok": False, "error": f"unknown action {action!r}"}


def handle_synth_stream(client: socket.socket, req: dict) -> None:
    """Connection-thread side: enqueue a streaming synth and pipe events back.

    Writes newline-delimited JSON events to the socket as the worker produces
    them. Returns when 'done' or 'error' has been forwarded.
    """
    global last_request_ts
    last_request_ts = time.time()
    started_ts = time.time()

    def send(obj: dict) -> bool:
        try:
            client.sendall((json.dumps(obj) + "\n").encode("utf-8"))
            return True
        except OSError:
            return False

    if not send({"event": "started", "ts_ms": int(started_ts * 1000)}):
        return

    if not model_ready.is_set():
        send({"event": "error", "message": "model not ready"})
        return

    req["_started_ts"] = started_ts
    events: "queue.Queue[dict]" = queue.Queue()
    synth_queue.put({"kind": "stream", "req": req, "events": events})

    while True:
        try:
            ev = events.get(timeout=600)
        except queue.Empty:
            send({"event": "error", "message": "stream timeout"})
            return
        if not send(ev):
            return
        # bump last_request_ts as events flow so idle watcher can't fire mid-stream
        last_request_ts = time.time()
        if ev.get("event") in ("done", "error"):
            return


# ----- socket server ----------------------------------------------------------


def handle_client(client: socket.socket) -> None:
    try:
        client.settimeout(600)
        data = b""
        while True:
            chunk = client.recv(8192)
            if not chunk:
                break
            data += chunk
            if b"\n" in data:
                break
        if not data:
            return
        line, _, _ = data.partition(b"\n")
        try:
            req = json.loads(line.decode("utf-8"))
        except json.JSONDecodeError as e:
            client.sendall(
                (json.dumps({"ok": False, "error": f"bad json: {e}"}) + "\n").encode()
            )
            return
        if req.get("action") == "synth_stream":
            handle_synth_stream(client, req)
            return
        resp = handle_request(req)
        client.sendall((json.dumps(resp) + "\n").encode("utf-8"))
    except (OSError, socket.timeout) as e:
        try:
            client.sendall(
                (json.dumps({"ok": False, "error": str(e)}) + "\n").encode("utf-8")
            )
        except OSError:
            pass
    finally:
        try:
            client.close()
        except OSError:
            pass


def serve() -> None:
    while not shutdown_evt.is_set():
        try:
            client, _ = sock.accept()
        except OSError:
            return
        threading.Thread(target=handle_client, args=(client,), daemon=True).start()


# ----- run --------------------------------------------------------------------

if os.path.exists(SOCK_PATH):
    try:
        os.unlink(SOCK_PATH)
    except OSError:
        pass

sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
sock.bind(SOCK_PATH)
sock.listen(8)
os.chmod(SOCK_PATH, 0o600)
Path(PID_PATH).write_text(str(os.getpid()))

signal.signal(signal.SIGTERM, cleanup)
signal.signal(signal.SIGINT, cleanup)

threading.Thread(target=idle_watcher, daemon=True).start()
threading.Thread(target=serve, daemon=True).start()

state, pct = power_state()
log(
    f"daemon listening: socket={SOCK_PATH} pid={os.getpid()} "
    f"power={state} battery={pct}% idle_ac={IDLE_AC}s idle_batt={IDLE_BATT}s "
    f"(model loading on main thread)"
)

try:
    synth_main_loop()
finally:
    cleanup()
