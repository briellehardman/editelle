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
echo "Open http://127.0.0.1:8000 in your browser."
exec .venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
