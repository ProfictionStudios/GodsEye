#!/bin/bash
# Step 9: connect the installed VM to NOCA. usage: bash 9_connect_vm.sh <vm ip>
#  - bridges the VM's SSH (22 -> WSL 172.17.0.1:2222) and NOCA's controller ports (8000-8002) into WSL (6_vm_bridge.sh)
#  - registers it (BYOVM, user noca): the password goes from NOCA's encrypted credential store straight into `noca vm add`
#    (a process pipe; it is never printed or written to disk)
#  - links the sandbox "godseye" to it and tests SSH and the controllers
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH" DOCKER_HOST="unix:///var/run/docker.sock"
IP="$1"
bash /mnt/d/GodsEyeTools/noca/scripts/6_vm_bridge.sh "$IP"
ref="$(grep -oE "ncu1:[^\"]+" "$HOME/.noca-vm/password.ref")"   # put prints {"reference": "ncu1:..."}
if ! noca vm list -o json | grep -q '"noca-target"'; then
  noca credentials read "$ref" --raw | noca vm add --kind byovm --name noca-target --host 172.17.0.1 --port 2222 --user noca \
    --password-stdin --service-tag v0.0.2
fi
noca vm test noca-target || true
noca sandbox link godseye noca-target
noca vm services status noca-target || true
noca sandbox info godseye | head -20
echo "CONNECT DONE"
