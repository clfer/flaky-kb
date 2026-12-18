# livewire/livewire

Fork, ids and scan directory: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Setup
- Target `4.x`. Board ids are `lw-NN` (`lv-NN` is laravel's).

## Test runs
- **Livewire Dusk tests, local session (lw-02, 2026-12-10):** keep the browser in Docker too, so parallel sessions never share host ports (Dusk's app server is `127.0.0.1:8001` and Livewire's `tests/TestCase.php` hardcodes chromedriver at `localhost:9515`). One `selenium/standalone-chromium` container per session (`docker run -d --rm --name <s>-chrome --shm-size=2g selenium/standalone-chromium`, then `docker exec -d <s>-chrome chromedriver --port=9515`), PHP in `sf-php84` inside that container's network namespace: `docker run --rm --name <s>-php --network container:<s>-chrome -v <wt>:<wt> -w <wt> --user $(id -u):$(id -g) -e HOME=/tmp -e DUSK_DRIVER_URL=http://localhost:9515 sf-php84 php vendor/bin/phpunit --configuration phpunit.xml.dist <file> --filter '<tests>'` (`DUSK_DRIVER_URL` set = testbench-dusk starts no driver of its own). Install: `composer install --ignore-platform-req=ext-zip` in sf-php84 with a standalone `composer.phar` (the host's `/usr/bin/composer` is a Debian wrapper script that the image can't run), `npm ci && npm run build` in `node:22-slim` (`dist/` is what the tests load: rebuild after any JS change, injections and mutations included). CPU load: `docker update --cpus 1 <s>-chrome` plus `--cpus=1` on the PHP container. A killed `docker run` client leaves its container running and holding port 8001: `docker rm -f <s>-php` before each run. On this laptop the session may lack the `docker` group: `sg docker -c '…'`.
