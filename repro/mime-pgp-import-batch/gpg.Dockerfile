# sf-php84 has no gpg: add gnupg (2.4.7 on Debian trixie) and a compiler for the shim
FROM sf-php84
USER root
RUN apt-get update && apt-get install -y --no-install-recommends gnupg gcc libc6-dev && rm -rf /var/lib/apt/lists/*
