#!/bin/bash
# The VM user's password, chosen and typed by the user (hidden input), never shown or stored in plain text:
#  - its SHA-512 crypt hash goes into the VM's automatic install (8_build_iso.sh)
#  - the password itself goes only into NOCA's encrypted credential store, for `noca vm add --password-stdin`
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
d="$HOME/.noca-vm"
mkdir -p "$d"; chmod 700 "$d"
while true; do
  read -r -s -p "Choose a password for the VM user 'noca' (at least 8 characters): " a; echo
  read -r -s -p "Type it again: " b; echo
  if [ "$a" = "$b" ] && [ ${#a} -ge 8 ]; then break; fi
  echo "They differ or are shorter than 8 characters. Try again."
done
printf '%s' "$a" | openssl passwd -6 -stdin > "$d/password.hash"
ref=$(printf '%s' "$a" | noca credentials put --family vm --resource noca-target 2>/dev/null) \
  || ref=$(printf '%s' "$a" | noca credentials put --resource noca-target-ssh)
unset a b
printf "%s\n" "$ref" | grep -oE "ncu1:[^\"]+" > "$d/password.ref"   # put prints {"reference": "ncu1:..."}
chmod 600 "$d"/password.*
echo "Saved: the hash for the install, the password only in NOCA's encrypted store. You can leave this tab; Claude continues."
