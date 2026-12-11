#!/bin/bash
# usage: runN.sh N filter
n=$1; f=$2; p=0; fl=0
for i in $(seq 1 $n); do
  if ./phpunit src/Symfony/Bundle/SecurityBundle/Tests/Functional/AccessTokenTest.php --filter "$f" > /tmp/r.log 2>&1; then p=$((p+1)); else fl=$((fl+1)); grep -m1 -o 'Environment variable not found: "[A-Z_]*"' /tmp/r.log; grep -m1 -o 'AccessTokenTest.php:[0-9]*' /tmp/r.log; fi
done
echo "pass=$p fail=$fl"
