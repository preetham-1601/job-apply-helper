#!/bin/sh
# One-time setup on a Mac or Linux. Safe to run again: it never overwrites your own files.
set -e
cd "$(dirname "$0")"
PY=""
for p in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then PY=$p; break; fi
done
[ -n "$PY" ] || { echo "Install Python 3.10 or newer first: https://www.python.org/downloads/"; exit 1; }

[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install --quiet -r requirements.txt
.venv/bin/python -m playwright install chromium

[ -f profile.yaml ] || cp profile.example.yaml profile.yaml
[ -f postings.csv ] || head -n 1 postings.example.csv > postings.csv  # column names only
mkdir -p resumes

if command -v ollama >/dev/null; then
  ollama pull llama3.2:3b || echo "Start Ollama, then run: ollama pull llama3.2:3b"
else
  echo "Optional: install Ollama (https://ollama.com/download) for help with unusual form fields."
fi

echo
echo "Done. Next:"
echo "  1. Put your details in profile.yaml"
echo "  2. Put your job links in postings.csv (or connect your Google Sheet, see README.md)"
echo "  3. Run ./apply.sh"
