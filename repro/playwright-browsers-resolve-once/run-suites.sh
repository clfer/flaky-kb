#!/bin/bash
# Real package suites against the e2e app (same network namespace), CI-like:
# install step with GITHUB_ENV, then the test step with every HTTPS connection to the proxy reset.
# Usage: run-suites.sh <label> <project> <package dir>...
set -u
OUT=/repro/out
LABEL=$1; PROJECT=$2; shift 2
GH=$OUT/ghenv-$LABEL
rm -f $GH $OUT/proxy-$LABEL.log
touch $GH $OUT/proxy-$LABEL.log
cd "$W"
GITHUB_ENV=$GH node ./bin/get_browsers.mjs > $OUT/install-$LABEL.log 2>&1
export UX_BROWSERS="$(sed -n 's/^UX_BROWSERS=//p' $GH)"
PASS=0 PROXY_LOG=$OUT/proxy-$LABEL.log node /repro/reset-proxy.mjs &
PROXY=$!
sleep 1
for d in "$@"; do
  cd "$W/$d"
  HTTPS_PROXY=http://127.0.0.1:3128 https_proxy=http://127.0.0.1:3128 NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1 CI=1 \
    "$W/node_modules/.bin/playwright" test --project $PROJECT --reporter list --trace off --output /tmp/pw-out >> $OUT/run-$LABEL.log 2>&1
  echo "$d exit $?" >> $OUT/run-$LABEL.log
done
kill $PROXY
