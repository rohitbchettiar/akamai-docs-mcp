#!/bin/sh
# Launcher for the MCP server. GUI apps/IDEs often lack ~/.local/bin on PATH, so set it here.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$(dirname "$0")" || exit 1
exec uv run python server.py
