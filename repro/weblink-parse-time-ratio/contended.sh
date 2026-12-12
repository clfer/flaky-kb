#!/bin/sh
# usage (inside sf-php84, pinned to one CPU): contended.sh <busy loops> <runs> <phpunit args...>
# Runs the test <runs> times while <busy loops> CPU-bound PHP processes share the CPU (an oversubscribed runner).
n=$1; runs=$2; shift 2
i=0; while [ $i -lt $n ]; do php -r 'while (true) {}' & i=$((i+1)); done
pass=0; fail=0; r=0
while [ $r -lt $runs ]; do
  if ./phpunit "$@" > /tmp/run.log 2>&1; then pass=$((pass+1)); else fail=$((fail+1)); grep -oE "testParseTimeGrowsLinearly@[a-z]+|Failed asserting that [0-9]+ is less than [0-9]+" /tmp/run.log | tr "\n" " "; echo; fi
  r=$((r+1))
done
kill $(jobs -p) 2>/dev/null
echo "busy=$n pass=$pass fail=$fail"
