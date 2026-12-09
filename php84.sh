#!/bin/bash
# Run a command with PHP 8.4 (image sf-php84, see php84.Dockerfile) in the current worktree.
# Cloud sessions pass their proxy and CA bundle; a laptop has neither, so each is added only when present.
WD=${WD:-$PWD}
opts=(--rm -i --network host -v "$WD":"$WD" -w "$WD"
  -e COMPOSER_ROOT_VERSION="${COMPOSER_ROOT_VERSION:-8.2.x-dev}" -e COMPOSER_HOME=/tmp/composer -e COMPOSER_ALLOW_SUPERUSER=1)
# A worktree's .git is a pointer file: mount the main repository's git dir too.
common=$(git -C "$WD" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) && opts+=(-v "$common":"$common")
for v in HTTPS_PROXY HTTP_PROXY NO_PROXY; do
  [ -n "${!v}" ] && opts+=(-e "$v=${!v}" -e "${v,,}=${!v}")
done
[ -f /root/.ccr/ca-bundle.crt ] && opts+=(-v /root/.ccr/ca-bundle.crt:/ca.crt:ro
  -e SSL_CERT_FILE=/ca.crt -e CURL_CA_BUNDLE=/ca.crt -e COMPOSER_CAFILE=/ca.crt)
composer=$(command -v composer) && opts+=(-v "$composer":/usr/local/bin/composer:ro)
# Not root (a laptop): write files as the calling user, not as root.
[ "$(id -u)" != 0 ] && opts+=(--user "$(id -u):$(id -g)" -e HOME=/tmp)
# shellcheck disable=SC2086 # DOCKER_OPTS holds several options
exec docker run "${opts[@]}" ${DOCKER_OPTS} sf-php84 "$@"
