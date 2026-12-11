#!/bin/sh
# Entry point for the weekly refresh (called by launchd, or run by hand).
# Logs to logs/weekly-YYYY-MM-DD.log; `caffeinate -i` stops idle sleep while it runs.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
cd "$(dirname "$0")" || exit 1
mkdir -p logs
find logs -name 'weekly-*.log' -mtime +90 -delete 2>/dev/null
LOG="logs/weekly-$(date +%Y-%m-%d).log"
PY=.venv/bin/python
[ -x "$PY" ] || { echo "missing .venv; run: uv sync" >>"$LOG"; exit 1; }
exec /usr/bin/caffeinate -i "$PY" -u weekly_sync.py "$@" >>"$LOG" 2>&1
