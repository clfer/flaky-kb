# sf-php84 has gpg since 2026-12-18; this adds a compiler for the shim (and gnupg, for an older sf-php84)
FROM sf-php84
USER root
RUN apt-get update && apt-get install -y --no-install-recommends gnupg gcc libc6-dev && rm -rf /var/lib/apt/lists/*
