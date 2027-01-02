# Runtime for app previews: Node 22 and Python 3.12 side by side, so a generated app with a
# JavaScript front end and a Python (or Node) server runs in one capped container.
FROM ubuntu:24.04
ARG NODE_VERSION=22.12.0
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-pip python3-venv python3-dev build-essential \
      postgresql-client curl ca-certificates git xz-utils netcat-openbsd \
 && rm -rf /var/lib/apt/lists/* \
 && arch="$(dpkg --print-architecture)"; case "$arch" in amd64) n=x64;; arm64) n=arm64;; *) echo "unsupported $arch"; exit 1;; esac \
 && curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${n}.tar.xz" | tar -xJ -C /usr/local --strip-components=1 \
 && corepack enable \
 && ln -sf /usr/bin/python3 /usr/local/bin/python \
 && userdel -r ubuntu 2>/dev/null; useradd -m -u 1000 -s /bin/bash node
COPY serve.js /opt/asf/serve.js
RUN mkdir -p /app && chown node:node /app
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PIP_BREAK_SYSTEM_PACKAGES=1 NPM_CONFIG_UPDATE_NOTIFIER=false \
    NPM_CONFIG_FUND=false NPM_CONFIG_AUDIT=false NEXT_TELEMETRY_DISABLED=1 PATH=/home/node/.local/bin:$PATH
WORKDIR /app
USER node
