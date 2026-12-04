# Part 2 and extras of the guzzle-fork cloud environment. Its setup script = Part 1 (env/setup-common.sh, up to the
# first CLAUDEMD line) + the Part 2 below. Format and sync rule: KNOWLEDGE.md section 0 "Lazy sync". Public repo: no secrets.
# hosts (beyond env/allowed-hosts-common.txt): none
# vars (names only; values live in the environment): COMPOSER_ALLOW_SUPERUSER, GIT_AUTHOR_NAME/EMAIL, GIT_COMMITTER_NAME/EMAIL
# Part 2 below: copied from get_environment on 2026-12-04.
# ===== Part 2: guzzle-fork environment only =====
# guzzle/client-integration-tests is dist-only (codeload zip), which the session's GitHub repo gate refuses (403):
# build the same zip from an anonymous git clone and seed Composer's download cache (user decision, 2026-12-04).
if [ -d guzzle-fork ]; then
  (cd guzzle-fork && python3 - > /tmp/cit.env <<'PY'
import json
p = [x for x in json.load(open('composer.lock'))['packages-dev'] if x['name'] == 'guzzle/client-integration-tests'][0]
u = p['dist']['url']; print(u, u.rsplit('/', 1)[1])
PY
  )
  read -r URL REF < /tmp/cit.env
  D=$(mktemp -d); git -C "$D" init -q; git -C "$D" fetch -q --depth 1 https://github.com/guzzle/client-integration-tests "$REF"
  C="$(COMPOSER_ALLOW_SUPERUSER=1 composer config --global cache-files-dir)/guzzle/client-integration-tests"
  mkdir -p "$C"
  git -C "$D" archive --format=zip --prefix="client-integration-tests-$REF/" -o "$C/$(printf %s "$URL" | sha1sum | cut -d' ' -f1).zip" FETCH_HEAD
  rm -rf "$D" /tmp/cit.env
  (cd guzzle-fork && COMPOSER_ALLOW_SUPERUSER=1 COMPOSER_ROOT_VERSION=8.6.x-dev composer install -n --no-progress -q --prefer-source)
fi
