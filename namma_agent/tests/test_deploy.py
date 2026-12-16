"""Phase 6b — deployment artifacts stay valid (offline checks).

Docker can't run in CI-offline tests, but the expensive mistakes here are
textual: a compose file that doesn't parse, a unit file missing its memory
guard, an installer that isn't idempotent-safe (`set -e` lost in an edit).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_compose_parses_and_is_bounded():
    cfg = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    svc = cfg["services"]["namma-agent"]
    assert svc["build"] == "."
    assert svc["restart"] == "unless-stopped"
    # The 1 GB-box guard and the not-silently-public default.
    assert svc["mem_limit"] == "900m"
    assert svc["ports"] == ["127.0.0.1:8000:8000"]
    assert "namma_data:/app/data" in svc["volumes"]
    assert "namma_data" in cfg["volumes"]


def test_dockerfile_essentials():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "HEALTHCHECK" in text and "/api/health" in text
    assert "USER namma" in text                      # non-root
    assert "NAMMA_DATA_DIR=/app/data" in text        # volume-backed state
    assert "NAMMA_HOST=0.0.0.0" in text              # container binds all ifaces
    assert 'VOLUME ["/app/data"]' in text
    assert "--server" in text                        # headless entrypoint


def test_systemd_unit_essentials():
    text = (ROOT / "deploy" / "namma-agent.service").read_text(encoding="utf-8")
    assert "MemoryMax=" in text                      # OOM guard for the 1 GB box
    assert "Restart=on-failure" in text
    assert "EnvironmentFile=-__INSTALL_DIR__/.env" in text
    assert "-m namma_agent --server" in text
    assert "User=namma" in text
    assert "WantedBy=multi-user.target" in text


def test_install_sh_safety_rails():
    text = (ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in text
    assert "--dry-run" in text                       # documented + parsed
    assert "swapon" in text and "/swapfile" in text  # the survival step
    assert "token_urlsafe" in text                   # generates the access token
    assert "systemctl enable namma-agent" in text
    # Re-running the installer is the update: the service must restart onto the new
    # code ("enable --now" left a running 2.4.2 service in place after updating to 2.4.3).
    assert "systemctl restart namma-agent" in text
    assert "enable --now namma-agent" not in text
    assert "\r" not in text                          # CRLF would break bash on the box


def test_install_sh_builds_the_ui_with_node_18_plus():
    """Ubuntu 22.04's apt Node is v12; Vite fails on it ("Unexpected reserved word",
    hit on a stock Oracle box 2026-11-29). The installer must check the major version
    and fetch a checksum-verified Node LTS instead of trusting apt's nodejs."""
    text = (ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
    assert "-ge 18" in text                                   # version gate, not just "is node present"
    assert "nodejs.org/dist/latest-v22.x" in text
    assert "SHASUMS256.txt" in text and "sha256sum -c" in text
    assert "linux-$narch.tar.xz" in text and "aarch64" in text   # x64 + Oracle Ampere (arm64)
    assert "apt-get install -y --no-install-recommends nodejs" not in text
    # Node's default heap on a 1 GB box is too small for the Vite build (OOM seen on the
    # same box); the build gets an explicit heap backed by the swap file.
    build = text.index("npm run build")
    heap = text.find("--max-old-space-size=")
    assert 0 <= heap < build


def test_install_sh_never_waits_for_a_dialog():
    """Under `curl | sudo bash` a needrestart/debconf dialog hangs the install
    (hit on a stock Oracle Ubuntu 22.04 box, 2026-11-29): apt must run
    non-interactively, set before the first apt-get."""
    text = (ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
    first_apt = text.index("apt-get")
    for line in ("export DEBIAN_FRONTEND=noninteractive", "export NEEDRESTART_MODE=a",
                 "export NEEDRESTART_SUSPEND=1"):
        assert line in text and text.index(line) < first_apt, line


def test_install_sh_bash_syntax():
    bash = shutil.which("bash")
    if not bash:
        import pytest
        pytest.skip("no bash on this machine")
    r = subprocess.run([bash, "-n", str(ROOT / "deploy" / "install.sh")],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_server_lite_profile_is_valid_overlay():
    cfg = yaml.safe_load((ROOT / "deploy" / "config.server-lite.yaml").read_text(encoding="utf-8"))
    # Loopback by default — exposing is an explicit, documented step.
    assert cfg["server"]["host"] == "127.0.0.1"
    conv = cfg["conversation"]
    assert conv["max_history_turns"] <= 12 and conv["tool_result_max_chars"] <= 8000


def test_install_sh_downloads_the_release_prebuilt_ui_first():
    """A 1 GB box spent over an hour swap-thrashing through the Vite build (2026-11-30):
    the installer takes the release's prebuilt UI when it was built from exactly this
    checkout's webui tree, verifies it, and only builds with Node as the fallback."""
    text = (ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
    ui = text[text.index('say "6/10 Web UI"'):text.index('say "7/10')]
    download = ui.index('curl -fsSL -o "/tmp/$ui_asset"')
    assert download < ui.index("nodejs.org/dist")                  # prebuilt before Node
    assert 'sha256sum -c "$ui_asset.sha256"' in ui                  # verified, not trusted
    assert "rev-parse HEAD:namma_agent/webui" in ui and "cut -c1-12" in ui
    assert 'namma-agent-webui-$ui_ver-$ui_tree.tar.gz' in ui
    # An update must never keep a stale UI: the installed tree is recorded and compared.
    assert '"$ui_have" = "$ui_tree"' in ui
    assert ui.count(".source-tree") >= 2                            # read, and written after a build


def test_release_publishes_the_ui_the_installer_looks_for():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["webui"]["steps"]
    script = "\n".join(s.get("run", "") for s in steps)
    assert "npm ci" in script and "npm run build" in script
    # Same tree hash recipe and asset name as deploy/install.sh, or the download 404s.
    assert "git rev-parse HEAD:namma_agent/webui | cut -c1-12" in script
    assert 'ASSET="namma-agent-webui-$VER-$TREE.tar.gz"' in script
    assert "sha256sum" in script and ".source-tree" in script
    uploads = [s for s in steps if s.get("uses", "").startswith("softprops/action-gh-release")]
    assert uploads and uploads[0]["with"]["files"] == "webui-dist/*"


def test_cloud_browser_install_keeps_the_debugging_port_local():
    # Phase 24.4: `install.sh --cloud-browser` sets up Playwright's headless Chromium as
    # its own service. Its debugging port controls the browser and every site it is signed
    # in to, so it must only ever listen on 127.0.0.1.
    sh = (ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
    assert "--cloud-browser) CLOUDB=1" in sh
    assert "playwright install --only-shell chromium" in sh
    assert "namma-cloud-browser.service" in sh
    run = (ROOT / "deploy" / "cloud-browser" / "run-headless.sh").read_text(encoding="utf-8")
    assert "--remote-debugging-address=127.0.0.1" in run
    assert "0.0.0.0" not in run and "set -euo pipefail" in run
    unit = (ROOT / "deploy" / "cloud-browser" / "namma-cloud-browser.service").read_text(encoding="utf-8")
    assert "__INSTALL_DIR__" in unit and "/opt/namma-agent" not in unit
    assert "MemoryMax=" in unit and "User=namma" in unit
    compose = yaml.safe_load((ROOT / "deploy" / "cloud-browser" / "docker-compose.yml").read_text(encoding="utf-8"))
    assert all(p.startswith("127.0.0.1:") for p in compose["services"]["chromium"]["ports"])


def test_lab_packages_are_listed_not_left_to_transitive_installs():
    # Phase 24 code imports these; the installers install exactly these lists.
    def names(p):
        return {ln.split("#")[0].split(">=")[0].split("[")[0].strip().lower()
                for ln in p.read_text(encoding="utf-8").splitlines() if ln.split("#")[0].strip()}

    desktop = names(ROOT / "namma_agent" / "requirements.txt")
    server = names(ROOT / "deploy" / "server-requirements.txt")
    assert {"cryptography", "psutil", "playwright"} <= desktop
    assert "cryptography" in server
