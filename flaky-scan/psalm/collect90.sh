#!/bin/bash
# psalm first collect: windows kept under the runs API's 1000-result cap
cd /home/clem/DEV/clfer/flaky-kb/flaky-scan || exit 1
S="python3 flaky_scan.py --dir psalm collect --jobs 4"
fail=0
for w in 2026-09-13:2026-09-26 2026-09-27:2026-10-10 2026-10-11:2026-10-24 2026-10-25:2026-11-07 2026-11-08:2026-11-21 2026-11-22:2026-12-05 2026-12-06:2026-12-12; do
  echo "### failed runs $w"; $S --since ${w%:*} --until ${w#*:} || fail=1
done
echo "### reruns"; $S --since 2026-09-13 --until 2026-12-12 --reruns || fail=1
d=2026-09-13
while [[ "$d" < "2026-12-13" ]]; do
  e=$(date -d "$d +1 day" +%F); [[ "$e" > "2026-12-12" ]] && e=2026-12-12
  echo "### all-runs $d..$e"; $S --since $d --until $e --all-runs || fail=1
  d=$(date -d "$e +1 day" +%F)
done
echo "### DONE fail=$fail"
