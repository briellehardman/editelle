#!/bin/sh
set -eu
cd "$(dirname "$0")"

if [ -x .tools/ffmpeg ] && [ -x .tools/ffprobe ]; then
  PATH="$PWD/.tools:$PATH"
  export PATH
fi
if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "Editelle needs ffmpeg and ffprobe on your PATH. See README.md for installation." >&2
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
requirements_hash=$(.venv/bin/python -c 'import hashlib; print(hashlib.sha256(open("requirements.txt", "rb").read()).hexdigest())')
if [ ! -f .venv/.requirements.sha256 ] || [ "$(cat .venv/.requirements.sha256)" != "$requirements_hash" ] || ! .venv/bin/python -c 'import fastapi, uvicorn, multipart, faster_whisper' >/dev/null 2>&1; then
  .venv/bin/python -m pip install -r requirements.txt
  printf '%s\n' "$requirements_hash" > .venv/.requirements.sha256
fi

if [ -z "${EDITELLE_TAILSCALE_HOST:-}" ] && command -v tailscale >/dev/null 2>&1; then
  EDITELLE_TAILSCALE_HOST=$(tailscale status --json 2>/dev/null | .venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)
  export EDITELLE_TAILSCALE_HOST
fi

ollama=""
ollama_pid=""
pull_pid=""
server_pid=""
if [ -x .tools/Ollama.app/Contents/Resources/ollama ]; then
  ollama="$PWD/.tools/Ollama.app/Contents/Resources/ollama"
elif command -v ollama >/dev/null 2>&1; then
  ollama=$(command -v ollama)
elif [ -x /Applications/Ollama.app/Contents/Resources/ollama ]; then
  ollama=/Applications/Ollama.app/Contents/Resources/ollama
fi

cleanup() {
  for pid in "$pull_pid" "$server_pid" "$ollama_pid"; do
    if [ -n "$pid" ]; then
      kill "$pid" 2>/dev/null || true
    fi
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

ollama_ready() {
  command -v curl >/dev/null 2>&1 && curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1
}

if ! ollama_ready && [ -n "$ollama" ]; then
  mkdir -p .tools
  if [ "$ollama" = "$PWD/.tools/Ollama.app/Contents/Resources/ollama" ]; then
    OLLAMA_MODELS="$PWD/.tools/ollama-models"
    export OLLAMA_MODELS
  fi
  OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 "$ollama" serve >.tools/ollama.log 2>&1 &
  ollama_pid=$!
  attempts=0
  while ! ollama_ready && kill -0 "$ollama_pid" 2>/dev/null && [ "$attempts" -lt 15 ]; do
    sleep 1
    attempts=$((attempts + 1))
  done
fi

if ollama_ready && [ -n "$ollama" ]; then
  missing_models=""
  for model in qwen2.5:7b qwen2.5vl:3b; do
    if ! OLLAMA_HOST=127.0.0.1:11434 "$ollama" show "$model" >/dev/null 2>&1; then
      missing_models="$missing_models $model"
    fi
  done
  if [ -n "$missing_models" ]; then
    mkdir -p .tools
    echo "Downloading missing free local AI models:$missing_models. Basic editing is available while they download."
    echo "Download progress and errors: .tools/ollama-pull.log"
    (
      for model in $missing_models; do
        OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 "$ollama" pull "$model" &
        model_pid=$!
        trap 'kill "$model_pid" 2>/dev/null || true; exit 143' TERM INT
        wait "$model_pid" || exit 1
      done
    ) >.tools/ollama-pull.log 2>&1 &
    pull_pid=$!
  fi
elif ollama_ready; then
  echo "Ollama is running, but its command was not found. Install the local models with Ollama if needed." >&2
elif ! ollama_ready; then
  echo "Ollama is unavailable. Basic video editing still works; install Ollama for custom instructions." >&2
fi

echo "Open http://127.0.0.1:8000 in your browser."
if [ -n "${EDITELLE_TAILSCALE_HOST:-}" ]; then
  echo "If Tailscale Serve is configured, open https://$EDITELLE_TAILSCALE_HOST on your devices."
fi
.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 &
server_pid=$!
wait "$server_pid"
