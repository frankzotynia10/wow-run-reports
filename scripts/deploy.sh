#!/bin/bash
# Keeps the server on the latest release. Run it from a scheduler, such as n8n or cron: it does nothing when nothing changed.
#
#   scripts/deploy.sh            in the folder with compose.yaml, .env, config/ and logs/
#
# It needs docker compose, curl and tar, and no git. The last line it prints says what happened:
#   DEPLOYED v1.2.3    the new release is running
#   UNCHANGED v1.2.3   nothing to do
#   NEEDS_SETUP ...    .env is not filled in yet, nothing was started
# Before it, a line "CHANGED" says that this differs from the run before, so a scheduler can report only news.
# Any other ending, with an exit code that isn't 0, is a failure.
set -euo pipefail
REPO="${WRR_REPO:-frankzotynia10/wow-run-reports}"
cd "$(dirname "$0")/.."

if [ -z "${WRR_DEPLOY_LOCKED:-}" ] && command -v flock >/dev/null; then    # one at a time
    WRR_DEPLOY_LOCKED=1 exec flock -n .deploy.lock "$0" "$@" || { echo "another deploy is still running"; exit 75; }
fi

finish() {    # finish <exit code> <line>
    local state="$2"
    case "$state" in DEPLOYED*|UNCHANGED*) state="OK ${state#* }";; esac    # running the same release is no news
    if [ "$state" != "$(cat .deploy-status 2>/dev/null)" ]; then
        echo "$state" > .deploy-status
        echo CHANGED
    fi
    echo "$2"
    exit "$1"
}
trap 'code=$?; [ $code -eq 0 ] || finish $code "FAILED at line $LINENO (exit code $code)"' ERR

tag="${WRR_TAG:-}"
if [ -z "$tag" ]; then    # the page of the latest release redirects to its tag; no API, so no rate limit
    tag="$(curl -fsSL --max-time 30 -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest")"
    tag="${tag##*/}"
fi
[[ "$tag" =~ ^v[0-9]+(\.[0-9]+)*$ ]] || { echo "no usable release found: '$tag'"; false; }
running="$(cat .deployed 2>/dev/null || true)"

if [ "$tag" != "$running" ] && [ "$tag" != "$(cat .fetched 2>/dev/null || true)" ]; then
    echo "fetching $tag"
    rm -rf .deploy-new && mkdir .deploy-new
    curl -fsSL --max-time 300 "${WRR_TARBALL:-https://github.com/$REPO/archive/refs/tags/$tag.tar.gz}" | tar -xz --strip-components=1 -C .deploy-new
    [ -f .deploy-new/compose.yaml ] && [ -f .deploy-new/Dockerfile ]
    cp -a .deploy-new/. . && rm -rf .deploy-new    # .env, config/ and logs/ are not in a release, so they stay
    echo "$tag" > .fetched
    if [ -z "${WRR_DEPLOY_FRESH:-}" ]; then    # the script itself may be new: start over with it
        WRR_DEPLOY_FRESH=1 exec "$0" "$@"
    fi
fi

mkdir -p config logs
[ "$(id -u)" != 0 ] || chown 1000:1000 config logs    # the app in the container is user 1000
if [ ! -f .env ]; then
    cp .env.example .env
    chmod 600 .env
    password="$(head -c 512 /dev/urandom | tr -dc 'A-Za-z0-9' | head -c 32 || true)"
    sed -i "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$password/" .env
fi
if ! grep -q '^DISCORD_WEBHOOK_URL=..*' .env; then
    finish 0 "NEEDS_SETUP fill in DISCORD_WEBHOOK_URL and CLAUDE_CODE_OAUTH_TOKEN in $(pwd)/.env, see docs/server.md"
fi

if [ "$tag" != "$running" ]; then
    echo "building and starting $tag"
    docker compose up -d --build --quiet-pull 2>&1 | tail -n 40
    echo "$tag" > .deployed
    docker image prune -f >/dev/null 2>&1 || true
    finish 0 "DEPLOYED $tag"
fi
if [ -z "$(docker compose ps -q --status running wow-run-reports 2>/dev/null)" ]; then    # after a reboot, or a stop by hand
    echo "not running, starting it"
    docker compose up -d 2>&1 | tail -n 20
fi
finish 0 "UNCHANGED $tag"
