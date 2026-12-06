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
if ! .venv/bin/python -c 'import fastapi, uvicorn, multipart' >/dev/null 2>&1; then
  .venv/bin/python -m pip install -r requirements.txt
fi
echo "Open http://127.0.0.1:8000 in your browser."
exec .venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
