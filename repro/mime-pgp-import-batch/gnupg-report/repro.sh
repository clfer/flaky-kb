#!/bin/sh
# Usage: ./repro.sh <salt>   e.g. ./repro.sh 'ab(_cdef'  (bad)   ./repro.sh abXYcdef  (control)
set -u
cc -shared -fPIC -o shim.so shim.c || exit 1
W=$(mktemp -d); export LC_ALL=C
printf 'secret' > $W/pass
# 1. a passphrase-protected test key, exported
export GNUPGHOME=$W/gen; mkdir -m 700 $GNUPGHOME
gpg -q --batch --pinentry-mode loopback --passphrase-file $W/pass --quick-gen-key 'Test <test@example.org>' rsa2048 sign never 2>/dev/null
gpg -q --batch --pinentry-mode loopback --passphrase-file $W/pass --armor --export-secret-keys > $W/sec.asc
gpgconf --kill gpg-agent
# 2. import WITHOUT --batch into a fresh home (agent re-protects the key), with the salt forced
export GNUPGHOME=$W/home; mkdir -m 700 $GNUPGHOME
FORCE_SALT="$1" LD_PRELOAD=$PWD/shim.so gpg -q --pinentry-mode loopback --passphrase-file $W/pass --import $W/sec.asc </dev/null 2>/dev/null
sed -e ':a' -e 'N' -e '$!ba' -e 's/\n //g' $(ls $GNUPGHOME/private-keys-v1.d/*.key | head -1) | grep -o '(protected openpgp-s2k3-ocb-aes ((sha1 [^)]*)'
# 3. first use of the key
echo hello | gpg --pinentry-mode loopback --passphrase-file $W/pass --detach-sign >/dev/null
echo "sign exit code: $?"
gpgconf --kill gpg-agent; rm -rf $W
