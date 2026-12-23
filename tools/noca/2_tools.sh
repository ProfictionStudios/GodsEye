#!/bin/bash
# NOCA on WSL2, step 2 (as the user "noca", systemd running): Docker Engine (Docker's apt repository), Cosign 3.1.3 (its .deb, checked
# against Sigstore's checksum list), lsof/curl/tar, then the NOCA CLI v0.0.2 (NVIDIA's install.sh: downloads the CLI, checks its SHA-256,
# copies it to ~/.local/bin; read before use). Each step is skipped when already done.
set -euo pipefail
NOCA_TAG="${NOCA_TAG:-v0.0.2}"
[ "$(ps -p 1 -o comm=)" = "systemd" ] || { echo "systemd is not PID 1: run step 1 and restart WSL"; exit 2; }

sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ca-certificates curl gnupg lsof tar coreutils dbus-user-session >/dev/null

if ! command -v docker >/dev/null 2>&1; then
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin >/dev/null
fi
sudo usermod -aG docker noca
sudo systemctl enable --now docker >/dev/null 2>&1 || true

if ! command -v cosign >/dev/null 2>&1; then
  t="$(mktemp -d)"; cd "$t"
  curl -fsSLO https://github.com/sigstore/cosign/releases/download/v3.1.3/cosign_3.1.3_amd64.deb
  curl -fsSLO https://github.com/sigstore/cosign/releases/download/v3.1.3/cosign_checksums.txt
  grep ' cosign_3.1.3_amd64.deb$' cosign_checksums.txt | sha256sum -c -
  sudo dpkg -i cosign_3.1.3_amd64.deb >/dev/null
  cd /; rm -rf "$t"
fi

if [ ! -x "$HOME/.local/bin/noca" ]; then
  curl -fsSL "https://github.com/NVIDIA/NOCA/releases/download/$NOCA_TAG/install.sh" | NOCA_INSTALL_VERSION="$NOCA_TAG" sh
fi
grep -q 'NOCA (God' "$HOME/.bashrc" || cat >> "$HOME/.bashrc" <<'EOF'
# NOCA (God's Eye setup)
export PATH="$HOME/.local/bin:$PATH"
export DOCKER_HOST="unix:///var/run/docker.sock"
EOF
export PATH="$HOME/.local/bin:$PATH" DOCKER_HOST="unix:///var/run/docker.sock"
echo "--- versions"
sudo docker info --format 'docker {{.ServerVersion}} {{.OSType}}'   # (Ubuntu 26.04 has no `sg`; the group applies from the next login)
cosign version 2>/dev/null | grep -i gitversion || true
noca version
echo "STEP2 DONE"
