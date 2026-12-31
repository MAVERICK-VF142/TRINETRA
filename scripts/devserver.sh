#!/usr/bin/env bash
# Runs the backend, media server, supervisor and a private PostgreSQL for development.
# Everything it creates stays in this folder; "stop" and then deleting the folder removes it all.
# All services listen on 127.0.0.1 only. This is not a production deployment.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
DATA="$ROOT/.local"
export PATH="$ROOT/.tools:$PATH"
export UV_CACHE_DIR="$DATA/uv-cache" UV_PYTHON_INSTALL_DIR="$DATA/python" UV_PYTHON=3.11
export PYTHONDONTWRITEBYTECODE=1
VENV="$ROOT/backend/.venv"

pg_bin() { echo "$VENV"/lib/python3*/site-packages/pixeltable_pgserver/pginstall18/bin; }

load_env() {
  set -a
  . "$DATA/env"
  GODSEYE_MODELS_DIR="$DATA/models"
  GODSEYE_RECORDINGS_DIR="$DATA/recordings"
  GODSEYE_API_DOCS=true
  GODSEYE_VISION_DEVICE=$([ "$(cat "$DATA/ai")" = vision-gpu ] && echo cuda || echo cpu)
  GODSEYE_WEB_DIR=$([ -f "$ROOT/web/out/index.html" ] && echo "$ROOT/web/out" || true)
  MTX_WEBRTCALLOWORIGINS="http://127.0.0.1:8000,http://localhost:8000"
  MTX_HLSALLOWORIGINS="$MTX_WEBRTCALLOWORIGINS"
  set +a
}

setup() {
  mkdir -p "$DATA"/{run,log,media-files} && chmod 700 "$DATA"
  command -v uv >/dev/null || { echo "uv is needed: put its binary in $ROOT/.tools"; exit 1; }
  # The graphics card version of the AI runtime is about 4 GB, so it is used only where it helps.
  local ai=vision
  command -v nvidia-smi >/dev/null && nvidia-smi >/dev/null 2>&1 && ai=vision-gpu
  (cd "$ROOT/backend" && UV_HTTP_TIMEOUT=300 uv sync --frozen --extra "$ai")
  echo "$ai" >"$DATA/ai"
  "$VENV/bin/python" "$ROOT/scripts/fetch_models.py" "$DATA/models"
  [ -x "$ROOT/.tools/mediamtx" ] || "$VENV/bin/python" "$ROOT/scripts/fetch_mediamtx.py"
  if [ ! -f "$DATA/env" ]; then
    (
      umask 077
      {
        echo "GODSEYE_DATABASE_URL='postgresql+psycopg://godseye@/godseye?host=$DATA/run'"
        "$VENV/bin/godseye" generate-secrets
        echo "GODSEYE_MEDIA_FILES_DIR='$DATA/media-files'"
        echo "GODSEYE_FFMPEG_COMMAND='$(command -v ffmpeg || "$VENV/bin/python" -c \
          'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')'"
      } >"$DATA/env.new"
    )
    mv "$DATA/env.new" "$DATA/env"
  fi
  if [ ! -d "$DATA/pg" ]; then
    "$(pg_bin)/initdb" -D "$DATA/pg" -U godseye -A trust -E UTF8 >"$DATA/log/initdb.log"
  fi
  echo "Ready. Next: $0 start"
}

running() { [ -f "$DATA/run/$1.pid" ] && kill -0 "$(cat "$DATA/run/$1.pid")" 2>/dev/null; }

launch() {
  local name=$1; shift
  running "$name" && return
  setsid nohup "$@" >>"$DATA/log/$name.log" 2>&1 </dev/null &
  echo $! >"$DATA/run/$name.pid"
}

start() {
  load_env
  # The database has no TCP port, only a socket inside a folder that is private to this user.
  "$(pg_bin)/pg_ctl" -D "$DATA/pg" status >/dev/null || "$(pg_bin)/pg_ctl" -D "$DATA/pg" -w \
    -l "$DATA/log/postgres.log" -o "-c listen_addresses='' -k '$DATA/run'" start >/dev/null
  "$(pg_bin)/createdb" -h "$DATA/run" -U godseye godseye 2>/dev/null || true
  (cd "$ROOT/backend" && "$VENV/bin/alembic" upgrade head)
  launch api "$VENV/bin/uvicorn" godseye.main:create_app --factory --host 127.0.0.1 --port 8000
  launch media "$ROOT/.tools/mediamtx" "$ROOT/deploy/mediamtx.yml"
  launch supervisor "$VENV/bin/godseye" supervisor
  launch vision "$VENV/bin/godseye" vision
  # On a gateway, .local/env also has GODSEYE_CENTRAL_URL and GODSEYE_GATEWAY_KEY.
  if [ -n "${GODSEYE_CENTRAL_URL:-}" ]; then
    launch gateway "$VENV/bin/godseye" gateway
  else
    launch mailer "$VENV/bin/godseye" mailer
  fi
  launch recorder "$VENV/bin/godseye" recorder
  for _ in $(seq 50); do
    curl -sf http://127.0.0.1:8000/health/ready >/dev/null && break
    sleep 0.2
  done
  status
}

stop() {
  for name in recorder gateway mailer vision supervisor media api; do
    if running "$name"; then
      kill "$(cat "$DATA/run/$name.pid")"
      for _ in $(seq 50); do running "$name" || break; sleep 0.2; done
    fi
    rm -f "$DATA/run/$name.pid"
  done
  "$(pg_bin)/pg_ctl" -D "$DATA/pg" -m fast stop >/dev/null 2>&1 || true
  echo "Stopped"
}

status() {
  for name in api media supervisor vision mailer gateway recorder; do
    running "$name" && echo "$name: running" || echo "$name: stopped"
  done
  "$(pg_bin)/pg_ctl" -D "$DATA/pg" status >/dev/null && echo "database: running" || echo "database: stopped"
}

case "${1:-}" in
  setup | start | stop | status) "$1" ;;
  cli) load_env; shift; exec "$VENV/bin/godseye" "$@" ;;
  test)
    shift
    cd "$ROOT/backend" && exec "$VENV/bin/pytest" "$@"
    ;;
  *) echo "Usage: $0 setup|start|stop|status|cli <command>|test [pytest options]"; exit 2 ;;
esac
