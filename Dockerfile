# WoW run reports on a server: the watcher, the Discord bot and the weekly digest, without the tray icon.
# docs/server.md says how to use it.
FROM python:3.13-slim-bookworm

# Chromium prints the PDF. Claude Code writes the reviews; it comes from Anthropic's signed apt repository, and the
# fingerprint of the key is checked before it is trusted (code.claude.com/docs/en/setup).
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates chromium curl fonts-inter fonts-liberation2 gnupg tini tzdata \
 && install -d -m 0755 /etc/apt/keyrings \
 && curl -fsSL https://downloads.claude.ai/keys/claude-code.asc -o /etc/apt/keyrings/claude-code.asc \
 && gpg --show-keys --with-colons /etc/apt/keyrings/claude-code.asc | grep -q '^fpr:.*:31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE:$' \
 && echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" \
    > /etc/apt/sources.list.d/claude-code.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends claude-code \
 && apt-get purge -y gnupg && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
# pystray and pillow only draw the tray icon.
RUN grep -v -i -E '^(pystray|pillow)==' requirements.txt > /tmp/server.txt \
 && pip install --no-cache-dir -r /tmp/server.txt && rm /tmp/server.txt
COPY wrr.py ./
COPY wow_run_reports ./wow_run_reports
COPY rules ./rules
RUN printf '#!/bin/sh\nexec python /app/wrr.py "$@"\n' > /usr/local/bin/wrr && chmod +x /usr/local/bin/wrr \
 && useradd --create-home --uid 1000 wrr && mkdir /config /logs && chown wrr:wrr /config /logs

USER wrr
# /config: config.json if you want one, the data and your own rules. /logs: the combat logs, copied here from the gaming PC.
ENV WRR_HOME=/config \
    WRR_LOG_DIR=/logs \
    WRR_BROWSER_ARGS=--no-sandbox \
    DISABLE_AUTOUPDATER=1 \
    PYTHONUNBUFFERED=1
VOLUME ["/config", "/logs"]
ENTRYPOINT ["tini", "--", "wrr"]
CMD ["serve"]
