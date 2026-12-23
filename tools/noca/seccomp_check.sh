#!/bin/bash
# which processes in the WSL distro already run under a seccomp filter
for p in 1 $(pgrep -x dockerd) $(pgrep -x containerd | head -1) $(pgrep -u noca -x systemd | head -1) $$; do
  printf "%-6s %-12s %s\n" "$p" "$(cat /proc/$p/comm)" "$(sudo grep -E '^Seccomp' /proc/$p/status | tr '\n' ' ')"
done
ls -la /proc/1/ns/ | head -3 >/dev/null
