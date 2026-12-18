FROM php:8.4-cli
# gnupg: the Mime/Mailer PGP tests (skipped without gpg). xsl: required by twig/inky-extra's lorenzo/pinky (symfony composer install).
ARG HTTPS_PROXY
# ccr.crt (copied next to this file) and the apt proxy exist only in cloud sessions; a laptop build has neither.
RUN --mount=type=bind,target=/ctx \
    if [ -f /ctx/ccr.crt ]; then cp /ctx/ccr.crt /usr/local/share/ca-certificates/ccr.crt && update-ca-certificates; fi \
 && if [ -n "$HTTPS_PROXY" ]; then printf 'Acquire::http::Proxy "%s";\nAcquire::https::Proxy "%s";\n' "$HTTPS_PROXY" "$HTTPS_PROXY" > /etc/apt/apt.conf.d/99proxy; fi \
 && sed -i 's|http://|https://|g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update -q && apt-get install -y -q git unzip gnupg libxslt1-dev \
 && docker-php-ext-install -j"$(nproc)" xsl \
 && rm -f /etc/apt/apt.conf.d/99proxy && git config --system --add safe.directory '*'
