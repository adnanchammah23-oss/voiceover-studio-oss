#!/bin/bash
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$(dirname "$0")"

echo "=== Voiceover Studio (Multi-Speaker Dubbing Prototype) ==="

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required. Install Python 3.12 from https://www.python.org/downloads/"
  read -r -p "Press Enter to close..."
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "Error: ffmpeg is required. Install with: brew install ffmpeg"
  read -r -p "Press Enter to close..."
  exit 1
fi

if [ ! -d "backend/.venv" ]; then
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else "Use Python 3.12")'
  echo "Creating Python virtual environment..."
  python3 -m venv backend/.venv
fi

echo "Installing backend dependencies from backend/requirements-core.txt..."
backend/.venv/bin/pip install -q --upgrade pip
backend/.venv/bin/pip install -q -r backend/requirements-core.txt

if [ ! -d "frontend/dist" ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "Building frontend..."
    (cd frontend && npm ci && npm run build)
  else
    echo "Install Node.js with npm to build the frontend."
    exit 1
  fi
fi

echo "Starting Voiceover Studio on http://localhost:8000 ..."
(sleep 2 && open "http://localhost:8000" >/dev/null 2>&1 || true) &
exec backend/.venv/bin/uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000
