#!/bin/bash
# A self-installing copy of the Ubuntu 24.04.5 desktop ISO for the NOCA target VM (Ubuntu autoinstall, nobody at the keyboard):
#   user noca (password hash from 7_vm_password.sh), hostname noca-target, SSH server with password login (NOCA BYOVM needs it),
#   automatic login into an Xorg session (NOCA captures X11, not Wayland), no screen lock / blanking / sleep, no first-login wizard,
#   power off when done (the Hyper-V helper then boots the disk). Boot menu: the first entry with "autoinstall", 1 s timeout.
set -euo pipefail
SRC=/mnt/d/GodsEyeTools/noca/iso/ubuntu-24.04.5.1-desktop-amd64.iso
OUT=/mnt/d/GodsEyeTools/noca/iso/ubuntu-24.04.5.1-noca-autoinstall.iso
W=/tmp/nocaiso; rm -rf "$W"; mkdir -p "$W"
HASH=$(cat "$HOME/.noca-vm/password.hash")
case "$HASH" in '$6$'*) ;; *) echo "no password hash: run 7_vm_password.sh first"; exit 2;; esac

xorriso -osirrox on -indev "$SRC" -extract /boot/grub/grub.cfg "$W/grub.cfg" >/dev/null 2>&1
chmod u+w "$W/grub.cfg"
sed -i 's/^set timeout=30/set timeout=1/' "$W/grub.cfg"
# only the first entry ("Try or Install Ubuntu") gets the keyword
awk 'BEGIN{done=0} /linux\t\/casper\/vmlinuz  --- quiet splash/ && !done {sub(/vmlinuz  ---/, "vmlinuz autoinstall ---"); done=1} {print}' \
  "$W/grub.cfg" > "$W/grub2.cfg" && mv "$W/grub2.cfg" "$W/grub.cfg"
grep -q 'vmlinuz autoinstall ---' "$W/grub.cfg" || { echo "grub.cfg not changed"; exit 3; }

cat > "$W/autoinstall.yaml" <<EOF
autoinstall:
  version: 1
  interactive-sections: []
  locale: en_US.UTF-8
  keyboard:
    layout: us
  timezone: Asia/Kolkata
  identity:
    hostname: noca-target
    realname: NOCA
    username: noca
    password: "$HASH"
  ssh:
    install-server: true
    allow-pw: true
  storage:
    layout:
      name: direct
  codecs:
    install: false
  drivers:
    install: false
  updates: security
  shutdown: poweroff
  late-commands:
    - |
      cat > /target/etc/gdm3/custom.conf <<'GDM'
      [daemon]
      WaylandEnable=false
      AutomaticLoginEnable=true
      AutomaticLogin=noca
      GDM
    - |
      mkdir -p /target/etc/dconf/db/local.d /target/etc/dconf/profile
      printf 'user-db:user\nsystem-db:local\n' > /target/etc/dconf/profile/user
      cat > /target/etc/dconf/db/local.d/00-noca <<'DCONF'
      [org/gnome/desktop/session]
      idle-delay=uint32 0
      [org/gnome/desktop/screensaver]
      lock-enabled=false
      idle-activation-enabled=false
      [org/gnome/desktop/lockdown]
      disable-lock-screen=true
      [org/gnome/settings-daemon/plugins/power]
      sleep-inactive-ac-type='nothing'
      sleep-inactive-battery-type='nothing'
      DCONF
      curtin in-target -- dconf update
    - curtin in-target -- systemctl enable ssh
    - mkdir -p /target/home/noca/.config && echo yes > /target/home/noca/.config/gnome-initial-setup-done
    - curtin in-target -- chown -R noca:noca /home/noca/.config
EOF

rm -f "$OUT"
xorriso -indev "$SRC" -outdev "$OUT" \
  -map "$W/grub.cfg" /boot/grub/grub.cfg \
  -map "$W/autoinstall.yaml" /autoinstall.yaml \
  -boot_image any replay 2>&1 | grep -vE "^xorriso : UPDATE|^$" | tail -4
rm -rf "$W"
ls -la "$OUT"
echo "ISO DONE"
