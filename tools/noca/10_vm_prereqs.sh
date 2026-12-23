#!/bin/bash
# NOCA's secure service deployment needs passwordless sudo and curl on the target (`noca vm add` refuses otherwise).
# The VM password comes from NOCA's encrypted credential store into sshpass and sudo through the environment / stdin only:
# it is never printed, logged or written to disk.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
command -v sshpass >/dev/null || sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq sshpass >/dev/null
ref="$(grep -oE "ncu1:[^\"]+" "$HOME/.noca-vm/password.ref")"
SSHPASS="$(noca credentials read "$ref" --raw)"; export SSHPASS
ssh_vm() { sshpass -e ssh -p 2222 -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$HOME/.noca-vm/known_hosts" noca@172.17.0.1 "$@"; }
# sudo -S reads the password from stdin (one line), then runs the script that follows on the same stdin
{ printf '%s\n' "$SSHPASS"; cat <<'REMOTE'
set -e
echo 'noca ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/noca-nopasswd && chmod 0440 /etc/sudoers.d/noca-nopasswd
visudo -cf /etc/sudoers.d/noca-nopasswd
sed -i 's/^Prompt=.*/Prompt=never/' /etc/update-manager/release-upgrades 2>/dev/null || true
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl >/dev/null
echo "systemd $(systemctl --version | head -1 | awk '{print $2}'), $(command -v systemd-creds), $(command -v curl), session: $(loginctl list-sessions --no-legend | head -2 | tr '\n' ' ')"
REMOTE
} | ssh_vm 'sudo -S -p "" bash -s'
unset SSHPASS
ssh_vm_np() { ssh -p 2222 -o UserKnownHostsFile="$HOME/.noca-vm/known_hosts" -o BatchMode=yes noca@172.17.0.1 "$@"; }
echo "PREREQS DONE"
