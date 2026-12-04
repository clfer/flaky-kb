# Part 2 and extras of the guzzle-fork cloud environment. Its setup script = Part 1 (env/setup-common.sh, up to the
# first CLAUDEMD line) + the Part 2 below. Format and sync rule: KNOWLEDGE.md section 0 "Lazy sync". Public repo: no secrets.
# hosts (beyond env/allowed-hosts-common.txt): none
# vars (names only; values live in the environment): COMPOSER_ALLOW_SUPERUSER, GIT_AUTHOR_NAME/EMAIL, GIT_COMMITTER_NAME/EMAIL
# Part 2 below: as saved to the environment on 2026-12-04 (fixed: read composer.json; composer.lock is gitignored).
# ===== Part 2: guzzle-fork environment only =====
# guzzle/client-integration-tests is a dist-only "package" repository (codeload zip, no git source): GitHub's
# per-session repo gate refuses it (403; no allowlist entry helps) and --prefer-source can't help. Seed Composer's
# cache from an anonymous git fetch (user decision, 2026-12-04; flaky-kb KNOWLEDGE.md section 2).
# composer.lock is gitignored upstream, so the pinned dist URL is read from composer.json.
if [ -f guzzle-fork/composer.json ]; then
  CIT=$(python3 -I - guzzle-fork/composer.json <<'PY'
import json, sys
repos = json.load(open(sys.argv[1])).get('repositories', [])
pkg = next(r['package'] for r in repos
           if r.get('type') == 'package' and r['package']['name'] == 'guzzle/client-integration-tests')
url = pkg['dist']['url']
print(url, url.rsplit('/', 1)[1])
PY
  )
  read -r URL REF <<< "$CIT"
  C="$(COMPOSER_ALLOW_SUPERUSER=1 composer config --global cache-files-dir)/guzzle/client-integration-tests"
  Z="$C/$(printf %s "$URL" | sha1sum | cut -d' ' -f1).zip"
  if [ ! -s "$Z" ]; then
    D=$(mktemp -d)
    git -C "$D" init -q
    git -C "$D" fetch -q --depth 1 https://github.com/guzzle/client-integration-tests "$REF"
    mkdir -p "$C"
    git -C "$D" archive --format=zip --prefix="client-integration-tests-$REF/" -o "$Z" FETCH_HEAD
    rm -rf "$D"
  fi
  (cd guzzle-fork && COMPOSER_ALLOW_SUPERUSER=1 COMPOSER_ROOT_VERSION=8.6.x-dev composer install -n --no-progress --prefer-source)
fi
