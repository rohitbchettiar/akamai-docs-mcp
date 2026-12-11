#!/bin/zsh
# Re-crawl only the (paginated) release notes for every version. Never prunes.
export PATH="$HOME/.local/bin:$PATH"
cd "$(dirname "$0")"
for n in 54 53 52 51 50; do
  echo "=== v$n $(date)"
  uv run python -u sync.py --project "segmentation-v$n" --seed "/segmentation-v$n/changelog" --no-follow || { echo "STOPPED v$n"; exit 1; }
done
echo "CHANGELOGS DONE $(date)"
