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
  if ! OLLAMA_HOST=127.0.0.1:11434 "$ollama" show qwen2.5:7b >/dev/null 2>&1; then
    mkdir -p .tools
    echo "Downloading the free local AI model (about 4.7 GB). Basic editing is available while it downloads."
    echo "Download progress and errors: .tools/ollama-pull.log"
    OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 "$ollama" pull qwen2.5:7b >.tools/ollama-pull.log 2>&1 &
    pull_pid=$!
  fi
elif ! ollama_ready; then
  echo "Ollama is unavailable. Basic video editing still works; install Ollama for custom instructions." >&2
fi

echo "Open http://127.0.0.1:8000 in your browser."
.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 &
server_pid=$!
wait "$server_pid"
