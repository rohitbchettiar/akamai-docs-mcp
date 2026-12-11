#!/bin/zsh
# Sync every Guardicore version (sequentially). Usage: ./run_all.sh
export PATH="$HOME/.local/bin:$PATH"
cd "$(dirname "$0")"
for p in segmentation-v54 segmentation-v53 segmentation-v52 segmentation-v51 segmentation-v50 segmentation-cloudapp segmentation-home; do
  echo "=== $p $(date)"
  uv run python -u sync.py --project "$p" || { echo "STOPPED at $p (exit $?)"; exit 1; }
done
echo "ALL DONE $(date)"
