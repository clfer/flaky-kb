#!/bin/bash
# CI-like repro: the "Install custom browsers" step (node ./bin/get_browsers.mjs with GITHUB_ENV, real network),
# then the test step with UX_BROWSERS from that file and a proxy that resets every HTTPS connection.
set -u
OUT=/repro/out
LABEL=$1
mkdir -p $OUT
GH=$OUT/github_env-$LABEL
rm -f $GH $OUT/proxy-$LABEL.log
touch $GH
cd "$W"
GITHUB_ENV=$GH node ./bin/get_browsers.mjs > $OUT/install-$LABEL.log 2>&1
echo "install exit $?" >> $OUT/install-$LABEL.log
# GitHub reads GITHUB_ENV lines as NAME=value, literally (no shell parsing).
export UX_BROWSERS="$(sed -n 's/^UX_BROWSERS=//p' $GH)"
PASS=0 PROXY_LOG=$OUT/proxy-$LABEL.log node /repro/reset-proxy.mjs &
PROXY=$!
sleep 1
cd "$W/src/Dropzone/assets"
HTTPS_PROXY=http://127.0.0.1:3128 https_proxy=http://127.0.0.1:3128 CI=1 \
  "$W/node_modules/.bin/playwright" test test/browser/zz-probe-a.test.ts test/browser/zz-probe-b.test.ts \
  --project chrome-lowest --workers 2 --reporter list --trace off > $OUT/run-$LABEL.log 2>&1
echo "exit $?" >> $OUT/run-$LABEL.log
touch $OUT/proxy-$LABEL.log
kill $PROXY
