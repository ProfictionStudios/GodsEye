#!/bin/bash
# install socat and the Ollama bridge as a user service (step 5)
set -e
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq socat >/dev/null
mkdir -p ~/.config/systemd/user
cp /mnt/d/GodsEyeTools/noca/scripts/ollama-bridge.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now ollama-bridge.service
sleep 2
systemctl --user is-active ollama-bridge.service
time curl -s -m 30 http://127.0.0.1:11434/api/version; echo
