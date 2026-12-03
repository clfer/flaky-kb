#!/usr/bin/env bash
# Collect the full logs of every failed push job over a window, 7 days at a time (newest first),
# then re-classify. No model involved: run it in the background and read only cache/collect-progress.log.
#   ./collect90.sh 2026-08-31 2026-11-29 /home/user/symfony [--reruns]
# Resumable: runs in runs.jsonl or already fetched (cache/runs) are skipped.
# Branches in scan.json out_of_scope_branches (5.4, 6.4) are skipped.
set -u
cd "$(dirname "$0")"  # the symfony state dir (flaky-scan/symfony)
SINCE=${1:?since YYYY-MM-DD}; UNTIL=${2:?until YYYY-MM-DD}; REPO=${3:?upstream clone}; EXTRA=${4:-}  # e.g. --reruns
OUT=cache/collect90.out
mkdir -p cache
export GH_TOKEN=${GH_TOKEN:-ghp_000000000000000000000000000000000000}  # dummy: the proxy injects the real token

end=$UNTIL
while [[ "$end" > "$SINCE" || "$end" == "$SINCE" ]]; do
  start=$(date -d "$end -6 days" +%F)
  [[ "$start" < "$SINCE" ]] && start=$SINCE
  echo "== window $start..$end" | tee -a cache/collect-progress.log >>"$OUT"
  python3 ../flaky_scan.py --dir . collect --since "$start" --until "$end" $EXTRA >>"$OUT" 2>&1 \
    || echo "!! collect failed for $start..$end (see $OUT)" >>cache/collect-progress.log
  python3 ../flaky_scan.py --dir . all --repo "$REPO" >>"$OUT" 2>&1
  end=$(date -d "$start -1 day" +%F)
done
python3 ../flaky_scan.py --dir . resolve >>"$OUT" 2>&1   # November UNATTRIBUTED jobs: full log via gh
python3 ../flaky_scan.py --dir . all --repo "$REPO" >>"$OUT" 2>&1
python3 ../flaky_scan.py --dir . extract >>"$OUT" 2>&1
echo "== done $(tail -1 "$OUT")" >>cache/collect-progress.log
