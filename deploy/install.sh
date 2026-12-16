#!/usr/bin/env bash
# Namma Agent — one-line VPS installer (Ubuntu/Debian, Phase 6b).
#
#   curl -fsSL https://raw.githubusercontent.com/SanthoshReddy352/Namma-Agent/main/deploy/install.sh | sudo bash
#
# Sized for the 1 GB Oracle Always-Free E2.1.Micro but works on any apt box.
# What it does (idempotent — safe to re-run; it upgrades in place):
#   1. installs system packages (python3-venv, git, curl, xz-utils)
#   2. creates a 2 GB swap file if the box has < 2 GB RAM and no swap
#      (the 1 GB box's survival step — the UI build and busy days need it)
#   3. creates a 'namma' system user and clones/updates /opt/namma-agent
#   4. venv + python deps (core + telegram-ready; no GUI/desktop extras)
#   5. installs Ollama + the all-minilm embedding model (semantic memory recall)
#   6. web UI: downloads the release's prebuilt UI (checksum-verified) when it was
#      built from exactly this source; otherwise builds it with Node 18+ (fetches
#      Node 22 LTS when apt's is too old)
#   7. applies the server-lite config profile (only on first install)
#   8. generates an access token into .env (only if missing)
#   9. installs + starts the systemd service
#  10. prints the token and what to do next
#
# Flags:  --dry-run        print every step, change nothing
#         --no-swap        skip the swap step
#         --no-embeddings  skip Ollama + all-minilm (~350 MB on disk, ~150 MB
#                          resident); memory recall stays keyword-only
#         --cloud-browser  also install the Lab cloud browser (Phase 24.4): Playwright's
#                          headless Chromium as the namma-cloud-browser service, its
#                          debugging port on 127.0.0.1 only (~100 MB idle). Turn it on
#                          in Settings -> Lab -> Cloud browser.
set -euo pipefail

# Never stop to ask. On Ubuntu 22.04+ apt runs needrestart, which can open a
# full-screen "Pending kernel upgrade" / "outdated daemons" dialog mid-install;
# under `curl ... | sudo bash` that dialog hangs the install waiting for a key.
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_MODE=a        # restart services automatically, no prompt
export NEEDRESTART_SUSPEND=1     # skip needrestart's apt hook during this run

REPO_URL="${NAMMA_REPO:-https://github.com/SanthoshReddy352/Namma-Agent.git}"
INSTALL_DIR="${NAMMA_INSTALL_DIR:-/opt/namma-agent}"
RUN_USER=namma
DRY=0
NOSWAP=0
NOEMBED=0
CLOUDB=0
for a in "$@"; do
  case "$a" in
    --dry-run)       DRY=1 ;;
    --no-swap)       NOSWAP=1 ;;
    --no-embeddings) NOEMBED=1 ;;
    --cloud-browser) CLOUDB=1 ;;
    *) echo "unknown flag: $a" >&2; exit 2 ;;
  esac
done

say()  { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
run()  { if [ "$DRY" = 1 ]; then echo "DRY: $*"; else "$@"; fi }

if [ "$DRY" = 0 ] && [ "$(id -u)" != 0 ]; then
  echo "Run me with sudo (or as root): sudo bash install.sh" >&2
  exit 1
fi

say "1/10 System packages"
run apt-get update -y
run apt-get install -y --no-install-recommends \
  python3 python3-venv python3-pip git ca-certificates curl xz-utils

say "2/10 Swap (the 1 GB box's survival step)"
mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
if [ "$NOSWAP" = 1 ]; then
  echo "skipped (--no-swap)"
elif swapon --show | grep -q .; then
  echo "swap already active — nothing to do"
elif [ "$mem_kb" -ge 2097152 ]; then
  echo "box has >= 2 GB RAM — no swap needed"
else
  run fallocate -l 2G /swapfile
  run chmod 600 /swapfile
  run mkswap /swapfile
  run swapon /swapfile
  if ! grep -q '^/swapfile' /etc/fstab; then
    run sh -c "echo '/swapfile none swap sw 0 0' >> /etc/fstab"
  fi
  echo "2 GB swap file created and persisted"
fi

say "3/10 User + code"
if ! id -u "$RUN_USER" >/dev/null 2>&1; then
  run useradd --system --create-home --shell /usr/sbin/nologin "$RUN_USER"
fi
if [ -d "$INSTALL_DIR/.git" ]; then
  run git -c safe.directory="$INSTALL_DIR" -C "$INSTALL_DIR" fetch --depth 1 origin main
  run git -c safe.directory="$INSTALL_DIR" -C "$INSTALL_DIR" reset --hard origin/main
else
  run git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi

say "4/10 Python environment"
if [ ! -x "$INSTALL_DIR/.venv/bin/python" ]; then
  run python3 -m venv "$INSTALL_DIR/.venv"
fi
# Core + comms only — no pywebview/pystray/playwright on a headless box.
run "$INSTALL_DIR/.venv/bin/pip" install --no-cache-dir -q --upgrade pip
# The list is shared with the in-app self-update (deploy/server-requirements.txt).
run "$INSTALL_DIR/.venv/bin/pip" install --no-cache-dir -q -r "$INSTALL_DIR/deploy/server-requirements.txt"

say "5/10 Memory embeddings (Ollama + all-minilm)"
# Semantic memory recall. Without it, memory search is keyword-only and misses
# paraphrases ("what is my mother tongue?" never reaches the fact that says
# Telugu). all-minilm is 46 MB / 384-dim and ~150 MB resident — it fits the
# 1 GB reference box next to the agent, and Ollama's installer registers a
# systemd unit so it survives reboots. Wholly optional: on failure recall falls
# back to BM25 and the embedder circuit-breaks, costing nothing per turn.
embed_fail() {
  cat >&2 <<EOF

ERROR: $1
  Namma Agent's memory needs a local embedding model for semantic recall.
  Install Ollama manually, then re-run this installer:
    curl -fsSL https://ollama.com/install.sh | sh
    ollama pull all-minilm

  To install without it anyway (memory recall becomes keyword-only), re-run with:
    ... | sudo bash -s -- --no-embeddings
EOF
  exit 1
}

if [ "$NOEMBED" = "1" ]; then
  echo "skipped (--no-embeddings) — recall will be keyword-only"
elif command -v ollama >/dev/null 2>&1 && ollama list 2>/dev/null | grep -q "^all-minilm"; then
  echo "all-minilm already installed"
else
  if ! command -v ollama >/dev/null 2>&1; then
    echo "installing Ollama…"
    run sh -c "curl -fsSL https://ollama.com/install.sh | sh" || true
  fi
  command -v ollama >/dev/null 2>&1 || \
    embed_fail "Ollama could not be installed automatically."
  # The official installer enables ollama.service; make sure it's up before pulling.
  run systemctl enable --now ollama 2>/dev/null || true
  for _ in 1 2 3 4 5; do ollama list >/dev/null 2>&1 && break; sleep 2; done
  ollama list >/dev/null 2>&1 || \
    embed_fail "Ollama is installed but its service is not responding."
  echo "pulling all-minilm (46 MB)…"
  run ollama pull all-minilm >/dev/null 2>&1 || \
    embed_fail "Downloading the all-minilm model failed."
  echo "semantic memory recall enabled"
fi

say "6/10 Web UI"
# Every release attaches the built UI as namma-agent-webui-<ver>-<tree>.tar.gz, where
# <tree> is the git tree hash of namma_agent/webui it was built from. Same tree =
# byte-for-byte the UI this checkout would build, so a 1 GB box downloads it in
# seconds instead of an hour-long, swap-bound Vite build. dist/.source-tree records
# what's installed, so an update never keeps a stale UI and never rebuilds a current one.
WEBUI="$INSTALL_DIR/namma_agent/webui"
RELEASES_URL="${NAMMA_RELEASES:-${REPO_URL%.git}/releases/download}"
ui_tree=$(git -c safe.directory="$INSTALL_DIR" -C "$INSTALL_DIR" rev-parse HEAD:namma_agent/webui 2>/dev/null | cut -c1-12 || true)
ui_have=$(cat "$WEBUI/dist/.source-tree" 2>/dev/null || true)
ui_ready=0
if [ -f "$WEBUI/dist/index.html" ] && { [ -z "$ui_tree" ] || [ "$ui_have" = "$ui_tree" ]; }; then
  echo "web UI already built from this source — nothing to do"
  ui_ready=1
elif [ -n "$ui_tree" ]; then
  ui_ver=$(sed -nE 's/^__version__ *= *"([^"]+)".*/\1/p' "$INSTALL_DIR/namma_agent/version.py")
  ui_asset="namma-agent-webui-$ui_ver-$ui_tree.tar.gz"
  ui_url="$RELEASES_URL/v$ui_ver/$ui_asset"
  if [ "$DRY" = 1 ]; then
    echo "DRY: download the prebuilt UI $ui_url (+ .sha256), verify, unpack into $WEBUI/dist"
    ui_ready=1
  elif curl -fsSL -o "/tmp/$ui_asset" "$ui_url" \
       && curl -fsSL -o "/tmp/$ui_asset.sha256" "$ui_url.sha256" \
       && (cd /tmp && sha256sum -c "$ui_asset.sha256"); then
    rm -rf "$WEBUI/dist" && mkdir -p "$WEBUI/dist"
    tar -xzf "/tmp/$ui_asset" -C "$WEBUI/dist"
    [ -f "$WEBUI/dist/index.html" ] && ui_ready=1
    echo "prebuilt web UI installed (release v$ui_ver) — no Node build needed"
  else
    echo "no prebuilt UI for this exact source in release v$ui_ver — building it with Node"
  fi
  rm -f "/tmp/$ui_asset" "/tmp/$ui_asset.sha256"
fi
if [ "$ui_ready" = 0 ]; then
  # The UI build (Vite) needs Node 18+. Ubuntu 22.04's apt only has Node 12, so
  # when there's no new-enough node, fetch the official LTS build from nodejs.org
  # (checksum-verified) into a private folder used only for this build.
  NODE_DIR="$INSTALL_DIR/.node"
  node_ok() { command -v node >/dev/null 2>&1 && [ "$(node -v | sed -E 's/^v([0-9]+).*/\1/')" -ge 18 ]; }
  if ! node_ok && [ -x "$NODE_DIR/bin/node" ]; then export PATH="$NODE_DIR/bin:$PATH"; fi
  if ! node_ok; then
    case "$(uname -m)" in
      x86_64) narch=x64 ;;
      aarch64|arm64) narch=arm64 ;;
      *) echo "No Node 18+ build for $(uname -m): install Node 18+ yourself and re-run." >&2; exit 1 ;;
    esac
    node_base=https://nodejs.org/dist/latest-v22.x
    if [ "$DRY" = 1 ]; then
      echo "DRY: fetch Node 22 LTS (linux-$narch) from $node_base into $NODE_DIR"
    else
      sums=$(curl -fsSL "$node_base/SHASUMS256.txt")
      node_file=$(printf '%s\n' "$sums" | awk -v a="-linux-$narch.tar.xz" 'substr($2, length($2)-length(a)+1) == a {print $2; exit}')
      node_sum=$(printf '%s\n' "$sums" | awk -v f="$node_file" '$2 == f {print $1}')
      echo "apt's Node is too old for the UI build: fetching $node_file (private copy in $NODE_DIR)"
      curl -fsSL -o "/tmp/$node_file" "$node_base/$node_file"
      echo "$node_sum  /tmp/$node_file" | sha256sum -c -
      rm -rf "$NODE_DIR" && mkdir -p "$NODE_DIR"
      tar -xJf "/tmp/$node_file" -C "$NODE_DIR" --strip-components=1
      rm -f "/tmp/$node_file"
      export PATH="$NODE_DIR/bin:$PATH"
    fi
  fi
  echo "building the UI (few minutes on a small box — the swap file carries it)…"
  # Node sizes its heap from physical RAM (~0.5 GB on a 1 GB box) and ignores swap,
  # so the Vite build died with "JavaScript heap out of memory". Give it room; the
  # swap file from step 2 backs the difference. An existing NODE_OPTIONS wins.
  export NODE_OPTIONS="${NODE_OPTIONS:---max-old-space-size=1536}"
  run sh -c "cd '$WEBUI' && npm install --no-audit --no-fund && npm run build"
  if [ -n "$ui_tree" ]; then run sh -c "echo '$ui_tree' > '$WEBUI/dist/.source-tree'"; fi
fi

say "7/10 Server-lite config profile"
# Your settings live in ONE user config in the data dir (data/user_config.yaml);
# an older install's namma_agent/config.local.yaml is migrated into it by the app.
if [ ! -f "$INSTALL_DIR/data/user_config.yaml" ] && [ ! -f "$INSTALL_DIR/namma_agent/config.local.yaml" ]; then
  run mkdir -p "$INSTALL_DIR/data"
  run cp "$INSTALL_DIR/deploy/config.server-lite.yaml" \
        "$INSTALL_DIR/data/user_config.yaml"
  echo "applied deploy/config.server-lite.yaml (1 GB-friendly defaults)"
else
  echo "user config exists — keeping your settings"
fi

say "8/10 Access token"
touch "$INSTALL_DIR/.env"
if grep -q '^NAMMA_AUTH_TOKEN=' "$INSTALL_DIR/.env"; then
  TOKEN=$(grep '^NAMMA_AUTH_TOKEN=' "$INSTALL_DIR/.env" | head -1 | cut -d= -f2-)
  echo "token already set — keeping it"
else
  TOKEN=$("$INSTALL_DIR/.venv/bin/python" -c "import secrets;print(secrets.token_urlsafe(32))")
  run sh -c "echo 'NAMMA_AUTH_TOKEN=$TOKEN' >> '$INSTALL_DIR/.env'"
fi
run chown -R "$RUN_USER":"$RUN_USER" "$INSTALL_DIR"
run chmod 600 "$INSTALL_DIR/.env"

say "9/10 systemd service"
if [ "$DRY" = 1 ]; then
  echo "DRY: install /etc/systemd/system/namma-agent.service"
else
  sed "s|__INSTALL_DIR__|$INSTALL_DIR|g" "$INSTALL_DIR/deploy/namma-agent.service" \
    > /etc/systemd/system/namma-agent.service
  systemctl daemon-reload
  systemctl enable namma-agent
  # restart, not just start: re-running this script IS the update, and "enable --now"
  # leaves an already-running service on the old code (seen updating 2.4.2 -> 2.4.3).
  systemctl restart namma-agent
fi

if [ "$CLOUDB" = 1 ]; then
  say "Cloud browser (Lab): headless Chromium on 127.0.0.1:9222"
  # The agent drives it through Playwright (connect over CDP); the browser is Playwright's
  # small headless shell, run by its own unit so a crash never takes the agent down.
  run apt-get install -y --no-install-recommends libatomic1
  run "$INSTALL_DIR/.venv/bin/pip" install --no-cache-dir -q playwright
  run sudo -u "$RUN_USER" HOME="/home/$RUN_USER" "$INSTALL_DIR/.venv/bin/python" -m playwright install --only-shell chromium
  run "$INSTALL_DIR/.venv/bin/python" -m playwright install-deps chromium-headless-shell
  if [ "$DRY" = 1 ]; then
    echo "DRY: install /etc/systemd/system/namma-cloud-browser.service"
  else
    sed "s|__INSTALL_DIR__|$INSTALL_DIR|g" "$INSTALL_DIR/deploy/cloud-browser/namma-cloud-browser.service" \
      > /etc/systemd/system/namma-cloud-browser.service
    systemctl daemon-reload
    systemctl enable namma-cloud-browser
    systemctl restart namma-cloud-browser
  fi
  echo "cloud browser running; in the app: Settings -> Lab -> Cloud browser -> http://127.0.0.1:9222"
fi

say "10/10 Done"
cat <<EOF

  Namma Agent is installed and running as a service.

  Access token (also in $INSTALL_DIR/.env — you need it if you expose the web UI):
      $TOKEN

  Next steps:
    * Add your AI provider key:   sudo -u $RUN_USER nano $INSTALL_DIR/.env
        e.g.  ANTHROPIC_API_KEY=sk-ant-...
      then:  sudo systemctl restart namma-agent
    * Connect Telegram (recommended — no open ports needed): docs/GATEWAYS.md
    * Check it:   sudo systemctl status namma-agent
                  curl -s http://127.0.0.1:8000/api/health
    * Full guides: docs/DEPLOY.md (incl. the Oracle free-tier walkthrough)

EOF
