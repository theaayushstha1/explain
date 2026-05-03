#!/usr/bin/env bash
# Control script for the explain TTS daemon.
#
# Usage:
#   daemon_ctl.sh start    # spawn daemon in background, return after socket is live
#   daemon_ctl.sh stop     # SIGTERM the daemon, clean up socket/pid
#   daemon_ctl.sh status   # report uptime, model, power state via ping
#   daemon_ctl.sh restart  # stop then start
#   daemon_ctl.sh tail     # tail the log

set -euo pipefail

SOCK="${EXPLAIN_DAEMON_SOCK:-/tmp/explain-tts.sock}"
PID="${EXPLAIN_DAEMON_PID:-/tmp/explain-tts.pid}"
LOG="${EXPLAIN_DAEMON_LOG:-/tmp/explain-tts.log}"

# EXPLAIN_TTS_DIR only required for `start`. Other commands can run without it.
DAEMON_PY="$(cd "$(dirname "$0")" && pwd)/tts_daemon.py"

is_running() {
  [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null
}

ping_socket() {
  python3 - <<EOF 2>/dev/null
import json, socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(2)
try:
    s.connect("$SOCK")
    s.sendall(b'{"action":"ping"}\n')
    data = b""
    while b"\n" not in data:
        chunk = s.recv(4096)
        if not chunk: break
        data += chunk
    print(data.decode().strip())
except Exception as e:
    sys.exit(1)
EOF
}

cmd_start() {
  if is_running; then
    echo "already running (pid $(cat "$PID"))"
    return 0
  fi
  if [ -z "${EXPLAIN_TTS_DIR:-}" ]; then
    echo "EXPLAIN_TTS_DIR not set" >&2
    return 3
  fi
  VENV_PY="$EXPLAIN_TTS_DIR/.venv/bin/python"
  if [ ! -x "$VENV_PY" ]; then
    echo "venv python not found at $VENV_PY" >&2
    return 3
  fi
  echo "starting daemon (model load takes ~5-10s)..."
  : > "$LOG"
  nohup "$VENV_PY" "$DAEMON_PY" >> "$LOG" 2>&1 &
  disown
  # wait for socket + model_ready=true
  for _ in $(seq 1 120); do
    if [ -S "$SOCK" ]; then
      RESP="$(ping_socket || true)"
      if [ -n "$RESP" ] && echo "$RESP" | grep -q '"model_ready": true'; then
        echo "$RESP"
        return 0
      fi
    fi
    sleep 0.5
  done
  echo "daemon model not ready within 60s; tail of log:" >&2
  tail -20 "$LOG" >&2 || true
  return 4
}

cmd_stop() {
  if ! is_running; then
    echo "not running"
    rm -f "$SOCK" "$PID"
    return 0
  fi
  PID_VAL="$(cat "$PID")"
  kill -TERM "$PID_VAL" 2>/dev/null || true
  for _ in $(seq 1 20); do
    if ! kill -0 "$PID_VAL" 2>/dev/null; then
      break
    fi
    sleep 0.1
  done
  if kill -0 "$PID_VAL" 2>/dev/null; then
    kill -KILL "$PID_VAL" 2>/dev/null || true
  fi
  rm -f "$SOCK" "$PID"
  echo "stopped"
}

cmd_status() {
  if is_running; then
    echo "running (pid $(cat "$PID"))"
    ping_socket || echo "  socket unreachable"
  else
    echo "not running"
  fi
}

cmd_restart() {
  cmd_stop
  cmd_start
}

cmd_tail() {
  tail -f "$LOG"
}

case "${1:-status}" in
  start)   cmd_start ;;
  stop)    cmd_stop ;;
  status)  cmd_status ;;
  restart) cmd_restart ;;
  tail)    cmd_tail ;;
  *) echo "usage: $0 {start|stop|status|restart|tail}" >&2; exit 1 ;;
esac
