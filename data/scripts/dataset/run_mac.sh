#!/usr/bin/env bash
# Build the AI segment dataset and forecasts on Rahul's Mac.
#   bash data/scripts/dataset/run_mac.sh test   # ~5 min: 1 subreddit, 2 months, all steps
#   bash data/scripts/dataset/run_mac.sh full   # overnight: collection, then dataset, then forecast
# Data goes to ~/thesis-data/reddit_ai_monthly (raw) and ~/thesis-data/ai_dataset (dataset), outside the repo.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BASE="${THESIS_DATA:-$HOME/thesis-data}"
VENV="$BASE/.venv-dataset"
MODE="${1:-test}"

if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -q -r "$HERE/requirements.txt"
fi
PY="$VENV/bin/python"
KEEP_AWAKE=""; command -v caffeinate >/dev/null && KEEP_AWAKE="caffeinate -i"

if [ "$MODE" = "test" ]; then
  OUT="$BASE/test_run"; rm -rf "$OUT"
  $PY "$HERE/collect_reddit_ai.py" --out "$OUT/raw" --subreddits artificial --start 2016-02 --end 2016-04
  $PY "$HERE/build_segments.py" --in "$OUT/raw" --out "$OUT/dataset"
  head -5 "$OUT/dataset/dataset.csv"; cat "$OUT/dataset/filter_log.csv"
  echo "test ok: $OUT"
  exit 0
fi

$KEEP_AWAKE $PY "$HERE/collect_reddit_ai.py" --out "$BASE/reddit_ai_monthly"
$KEEP_AWAKE $PY "$HERE/collect_reddit_ai.py" --out "$BASE/reddit_ai_monthly" --retry-errors
$KEEP_AWAKE $PY "$HERE/build_segments.py" --in "$BASE/reddit_ai_monthly" --out "$BASE/ai_dataset"
$PY "$HERE/forecast_sentiment.py" --dataset "$BASE/ai_dataset/dataset.parquet" --end 2026-11
echo "done: $BASE/ai_dataset"
