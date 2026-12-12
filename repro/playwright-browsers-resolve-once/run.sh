#!/bin/bash
# Repro: run the Dropzone probe tests (2 files, 2 workers) with HTTPS through a proxy
# that tunnels the first $PASS CONNECTs and resets the next ones.
# Usage (inside node:22): run.sh <pass> <label>
set -u
PASS=$1
LABEL=$2
OUT=/repro/out
mkdir -p $OUT
rm -f $OUT/proxy-$LABEL.log
PASS=$PASS PROXY_LOG=$OUT/proxy-$LABEL.log node /repro/reset-proxy.mjs &
PROXY=$!
sleep 1
cd "$W/src/Dropzone/assets"
HTTPS_PROXY=http://127.0.0.1:3128 https_proxy=http://127.0.0.1:3128 CI=1 \
  "$W/node_modules/.bin/playwright" test test/browser/zz-probe-a.test.ts test/browser/zz-probe-b.test.ts \
  --project chrome-lowest --workers 2 --reporter list --trace off > $OUT/run-$LABEL.log 2>&1
echo "exit $?" >> $OUT/run-$LABEL.log
kill $PROXY
