#!/bin/bash
# phpMyAdmin Selenium tests in Docker, on the worktree $WD (default: $PWD), as .github/workflows/test-selenium.yml does:
# MySQL 5.7, PHP server and Chromium share one network namespace, so stacks never compete for host ports.
#   selenium.sh install            Composer and yarn dependencies (js/dist, css), config.inc.php (all git-ignored)
#   selenium.sh up [name]          start the stack (default name: pma); again with other settings: replaces its web server
#   selenium.sh test [name] <file> [filter]
#   selenium.sh down [name]
# Settings of `up`: SLOW_MS=400 delays the answer to a submitted query; WEB_OPTS="-v <file>:<path>:ro" replaces a served file.
# Two stacks at once fit in 5 GB of free memory; never run two tests on one stack (they share @@GLOBAL.sql_mode).
set -e
WD=${WD:-$PWD}; cmd=$1; n=${2:-pma}; u="$(id -u):$(id -g)"
image() { docker image inspect pma-php84 >/dev/null 2>&1 || printf 'FROM sf-php84\nUSER root\nRUN docker-php-ext-install mysqli\n' | docker build -q -t pma-php84 - >/dev/null; }
case $cmd in
install)
  docker run --rm --user "$u" -e HOME=/tmp -v "$WD:$WD" -w "$WD" composer:2 install --no-progress --ignore-platform-reqs
  docker run --rm --user "$u" -e HOME=/tmp -v "$WD:$WD" -w "$WD" node:22 corepack yarn install --non-interactive --production
  cp "$WD/test/config.e2e.inc.php" "$WD/config.inc.php" ;;
up)
  image
  if ! docker inspect "$n-sel" >/dev/null 2>&1; then
    docker run -d --name "$n-sel" --shm-size=1g -e SE_SCREEN_WIDTH=1920 -e SE_SCREEN_HEIGHT=1080 selenium/standalone-chromium >/dev/null
    docker run -d --name "$n-db" --network "container:$n-sel" -e MYSQL_ROOT_PASSWORD=testbench mysql:5.7 >/dev/null
  fi
  docker rm -f "$n-web" >/dev/null 2>&1 || true
  # shellcheck disable=SC2016,SC2086
  docker run -d --name "$n-web" --network "container:$n-sel" --user "$u" -e PHP_CLI_SERVER_WORKERS=5 -e SLOW_MS="${SLOW_MS:-0}" \
    -v "$WD:$WD:ro" -w "$WD" $WEB_OPTS pma-php84 sh -c 'echo "<?php if ((\$_SERVER[\"REQUEST_METHOD\"] ?? \"\") === \"POST\" && strpos(\$_SERVER[\"REQUEST_URI\"] ?? \"\", \"import\") !== false) { usleep(1000 * (int) getenv(\"SLOW_MS\")); }" > /tmp/slow.php; exec php -d auto_prepend_file=/tmp/slow.php -S 0.0.0.0:8000' >/dev/null
  for _ in $(seq 60); do
    docker exec "$n-db" mysqladmin -h127.0.0.1 -uroot -ptestbench ping >/dev/null 2>&1 \
      && docker exec "$n-sel" curl -sf localhost:4444/status | grep -q '"ready": true' && { echo "$n is up"; exit 0; }
    sleep 1
  done
  echo "$n did not start" >&2; exit 1 ;;
test)
  docker run --rm --network "container:$n-sel" --user "$u" -e HOME=/tmp -v "$WD:$WD" -w "$WD" -e CI_MODE=selenium \
    -e TESTSUITE_SELENIUM_BROWSER=chrome -e TESTSUITE_USER=root -e TESTSUITE_PASSWORD=testbench -e TESTSUITE_URL=http://127.0.0.1:8000 \
    -e TESTSUITE_DATABASE_PREFIX=selenium -e TESTSUITE_SELENIUM_HOST=127.0.0.1 -e TESTSUITE_SELENIUM_PORT=4444 \
    pma-php84 php -d error_reporting=8191 vendor/bin/phpunit --testsuite selenium --no-logging --no-coverage --testdox "$3" --filter "${4:-.}" ;;
down) docker rm -f "$n-web" "$n-db" "$n-sel" >/dev/null ;;
*) sed -n '2,10p' "$0"; exit 2 ;;
esac
