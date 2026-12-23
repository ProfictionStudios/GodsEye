#!/bin/bash
# step 6: make the target VM reachable inside WSL on 172.17.0.1, Docker's fixed host address (SSH 2222 -> 22; NOCA controllers
# 8000-8002 -> 8000-8002). Not 127.0.0.1: NOCA's agent runs in OpenShell's own network namespace, where 127.0.0.1 is itself.
# usage: bash 6_vm_bridge.sh <vm ip>
set -e
IP="$1"; [ -n "$IP" ] || { echo "usage: $0 <vm ip>"; exit 2; }
mkdir -p ~/.config/systemd/user
for pair in 2222:22 8000:8000 8001:8001 8002:8002; do
  l=${pair%%:*}; r=${pair##*:}
  cat > ~/.config/systemd/user/noca-vm-bridge-$l.service <<UNIT
[Unit]
After=docker.service
Description=NOCA target VM $IP:$r on WSL 172.17.0.1:$l (Windows interop bridge)
[Service]
ExecStart=/usr/bin/socat TCP-LISTEN:$l,bind=172.17.0.1,reuseaddr,fork EXEC:"/mnt/d/GodsEyeTools/noca/scripts/vm-bridge-exec.sh $IP $r"
Restart=always
RestartSec=2
[Install]
WantedBy=default.target
UNIT
done
systemctl --user daemon-reload
systemctl --user enable noca-vm-bridge-2222 noca-vm-bridge-8000 noca-vm-bridge-8001 noca-vm-bridge-8002
systemctl --user restart noca-vm-bridge-2222 noca-vm-bridge-8000 noca-vm-bridge-8001 noca-vm-bridge-8002
sleep 2
timeout 10 bash -c 'exec 3<>/dev/tcp/172.17.0.1/2222; head -c 40 <&3' && echo || echo "no SSH answer through the bridge"
