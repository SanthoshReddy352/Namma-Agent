#!/usr/bin/env bash
# Namma Agent — in-app update for a server install (deploy/install.sh layout).
#
#   bash deploy/self-update.sh v2.6.0
#
# Started by the running agent itself (POST /api/update/apply, e.g. "Update now" in
# the desktop app linked to this server), as the service user: no root, no sudo.
# The service user already owns the checkout and the venv, so this only does what
# the agent could do anyway. It:
#   1. fetches exactly that release tag and checks it out,
#   2. reinstalls the server packages (deploy/server-requirements.txt),
#   3. installs that release's prebuilt web UI (checksum-verified),
# and writes its progress to data/update-status.json. The agent restarts itself
# when this exits 0 (systemd brings the service back). Any failure puts the old code
# and UI back, and the agent keeps running the old version.
#
# Not covered (needs root): new system packages or a changed systemd unit. For those,
# re-run the installer: sudo bash /opt/namma-agent/deploy/install.sh
set -euo pipefail

TAG="${1:-}"
if ! [[ "$TAG" =~ ^v?[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "usage: self-update.sh vX.Y.Z" >&2
  exit 2
fi
VER="${TAG#v}"
TAG="v$VER"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
STATUS="${NAMMA_UPDATE_STATUS:-$ROOT/data/update-status.json}"
REPO_URL="${NAMMA_REPO:-https://github.com/SanthoshReddy352/Namma-Agent.git}"
RELEASES_URL="${NAMMA_RELEASES:-${REPO_URL%.git}/releases/download}"
GIT=(git -c safe.directory="$ROOT" -C "$ROOT")
WEBUI="$ROOT/namma_agent/webui"
STEP="start"
OLD=""
WORK="$(mktemp -d)"

status() {   # status <state> [message]
  mkdir -p "$(dirname "$STATUS")"
  local msg="${2:-}"
  msg="${msg//\\/\\\\}"; msg="${msg//\"/\\\"}"
  printf '{"status": "%s", "version": "%s", "step": "%s", "error": "%s", "at": %s}\n' \
    "$1" "$VER" "$STEP" "$msg" "$(date +%s)" > "$STATUS.tmp"
  mv "$STATUS.tmp" "$STATUS"
}

rollback() {
  local code=$?
  trap - ERR
  echo "update failed during: $STEP" >&2
  if [ -n "$OLD" ]; then
    "${GIT[@]}" reset -q --hard "$OLD" || true
    if [ -d "$WORK/dist.old" ]; then rm -rf "$WEBUI/dist" && mv "$WORK/dist.old" "$WEBUI/dist"; fi
    "$ROOT/.venv/bin/pip" install --no-cache-dir -q -r "$ROOT/deploy/server-requirements.txt" || true
  fi
  status failed "The update stopped at '$STEP' and was undone; still on the old version."
  rm -rf "$WORK"
  exit "$code"
}
trap rollback ERR

[ -d "$ROOT/.git" ] || { STEP="check"; status failed "This install is not a git checkout."; exit 1; }
status running

STEP="download the code"
OLD="$("${GIT[@]}" rev-parse HEAD)"
"${GIT[@]}" fetch -q --depth 1 origin "refs/tags/$TAG:refs/tags/$TAG"

STEP="download the web UI"
# Same asset name as deploy/install.sh: the UI built from exactly this tree.
tree="$("${GIT[@]}" rev-parse "$TAG:namma_agent/webui" | cut -c1-12)"
have="$(cat "$WEBUI/dist/.source-tree" 2>/dev/null || true)"
if [ "$have" != "$tree" ]; then
  asset="namma-agent-webui-$VER-$tree.tar.gz"
  curl -fsSL -o "$WORK/$asset" "$RELEASES_URL/$TAG/$asset"
  curl -fsSL -o "$WORK/$asset.sha256" "$RELEASES_URL/$TAG/$asset.sha256"
  (cd "$WORK" && sha256sum -c --quiet "$asset.sha256")
  mkdir -p "$WORK/dist.new"
  tar -xzf "$WORK/$asset" -C "$WORK/dist.new"
  [ -f "$WORK/dist.new/index.html" ]
  echo "$tree" > "$WORK/dist.new/.source-tree"
fi

STEP="switch to the new code"
"${GIT[@]}" reset -q --hard "$TAG"

STEP="install packages"
"$ROOT/.venv/bin/pip" install --no-cache-dir -q -r "$ROOT/deploy/server-requirements.txt"

STEP="install the web UI"
if [ -d "$WORK/dist.new" ]; then
  [ -d "$WEBUI/dist" ] && mv "$WEBUI/dist" "$WORK/dist.old"
  mv "$WORK/dist.new" "$WEBUI/dist"
fi

STEP="check"
"$ROOT/.venv/bin/python" -c "import namma_agent.config, namma_agent.version"

STEP="done"
trap - ERR
status done
rm -rf "$WORK"
echo "updated to $TAG"
