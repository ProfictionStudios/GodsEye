#!/bin/bash
# NOCA on WSL2, step 1 (as root, right after `wsl --install -d Ubuntu-24.04 --no-launch` + `ubuntu2404.exe install --root`):
# systemd on (NOCA needs `systemctl --user`), and a normal user "noca" with passwordless sudo, made the default user.
# The user has no password (locked); nobody logs in to it except through `wsl -u noca`.
set -euo pipefail
cat > /etc/wsl.conf <<'EOF'
[boot]
systemd=true

[user]
default=noca
EOF
if ! id noca >/dev/null 2>&1; then
  useradd -m -s /bin/bash noca
  passwd -l noca >/dev/null
fi
echo 'noca ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/noca
chmod 0440 /etc/sudoers.d/noca
loginctl enable-linger noca 2>/dev/null || true
echo "STEP1 DONE (run: wsl --terminate noca, then step 2 as noca)"
