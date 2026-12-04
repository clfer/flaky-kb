# Part 2 and extras of the Default cloud environment. Its setup script = Part 1 (env/setup-common.sh, up to the
# first CLAUDEMD line) + the Part 2 below. Format and sync rule: KNOWLEDGE.md section 0 "Lazy sync". Public repo: no secrets.
# hosts (beyond env/allowed-hosts-common.txt): not versioned: the user's personal hosts, outside the pipeline (user decision pending)
# vars (names only; values live in the environment): GIT_AUTHOR_NAME/EMAIL, GIT_COMMITTER_NAME/EMAIL
# Default is the environment of every repository without its own: keep stack needs out of it.
# Part 2: not versioned yet; the first session running in Default copies it here from get_environment (secret check first).
