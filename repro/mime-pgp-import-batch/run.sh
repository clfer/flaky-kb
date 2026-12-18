#!/bin/bash
# Usage, from a symfony worktree with vendor/ installed: <kb>/repro/mime-pgp-import-batch/run.sh [salt]
# Runs the Mime Pgp tests with gpg-agent forced to use the given salt ("_" = space). Default: the corrupting "ab(_cdef".
# Control salt: abXYcdef (also a quoted string, no space to collapse: must pass on any branch).
set -e
R=$(cd "$(dirname "$0")" && pwd); KB=$(cd "$R/../.." && pwd); SALT=${1:-ab(_cdef}
docker image inspect sf-php84-gpg >/dev/null 2>&1 || docker build -q -t sf-php84-gpg -f "$R/gpg.Dockerfile" "$R" >/dev/null
sed 's/ sf-php84 / sf-php84-gpg /' "$KB/php84.sh" > /tmp/php84gpg.sh && chmod +x /tmp/php84gpg.sh
mkdir -p /tmp/fix34-shim && cp "$R/shim.c" /tmp/fix34-shim/
DOCKER_OPTS="-v /tmp/fix34-shim:/shim" WD=$PWD /tmp/php84gpg.sh gcc -shared -fPIC -o /shim/shim.so /shim/shim.c
DOCKER_OPTS="-v /tmp/fix34-shim:/shim -e FIX34_SALT=$SALT -e LD_PRELOAD=/shim/shim.so" WD=$PWD /tmp/php84gpg.sh \
  php ./phpunit src/Symfony/Component/Mime/Tests/Crypto --filter Pgp
