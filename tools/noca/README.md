# NVIDIA NOCA in God's Eye (setup on the 3090 PC, 23 Dec 2026)

NOCA ([github.com/NVIDIA/NOCA](https://github.com/NVIDIA/NOCA), Apache-2.0, v0.0.2) is NVIDIA's computer-use agent. It plans a task, then
clicks, types and runs commands on a **separate Ubuntu desktop**, never on this PC.

In God's Eye it is the **Computer agent** page (`backend/app/noca.py`, `frontend/src/components/NocaPage.tsx`). Nothing is
pre-approved: every action that changes the VM waits for the user's Approve.

## Layout

| Part | Where | What it is |
|---|---|---|
| WSL distro `noca` | `D:\GodsEyeTools\noca\wsl` | Ubuntu 26.04. User `noca`, passwordless sudo, systemd |
| Docker Engine, Cosign 3.1.3, `noca` CLI | inside the distro | `2_tools.sh` |
| Gateway (OpenShell 0.1.4) | user service `noca-openshell-*` | https://127.0.0.1:8080 inside WSL |
| Model router | user service `noca-router` | 127.0.0.1:8090. Both NOCA roles (planning, general / screenshots) go to Ollama's `gemma4:26b-a4b-it-mtp-q4_K_M` |
| Ollama bridge | user service `ollama-bridge` | Windows' Ollama (127.0.0.1:11434) inside WSL, see below |
| Sandbox `godseye` | Docker, OpenShell | Where the agent runs: Landlock, seccomp, egress allowlist |
| Target `noca-target` | Hyper-V VM, `D:\GodsEyeTools\noca\vm` | Ubuntu 24.04.5 desktop. 4 vCPU, 6 GB, 64 GB disk, Default Switch |
| VM bridges | user services `noca-vm-bridge-*` | VM ports 22 / 8000-8002 on WSL's 127.0.0.1:2222 / 8000-8002 (`6_vm_bridge.sh <vm ip>`) |

## Setup order

1. **WSL2 and Hyper-V** (admin prompts, then a restart):
   - `wsl --install --no-distribution`
   - `Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All -All`
2. **`.wslconfig`:** copy `wslconfig.example` to `%USERPROFILE%\.wslconfig`.
3. **The distro:** `wsl --install -d Ubuntu-26.04 --name noca --location D:\GodsEyeTools\noca\wsl --no-launch --web-download`
4. **Root setup and tools:**
   - `wsl -d noca -u root -- bash 1_root_setup.sh`
   - `wsl --terminate noca`
   - `wsl -d noca -- bash 2_tools.sh`
5. **Gateway and router, in the distro:**
   - `noca credentials configure --backend systemd`
   - `noca gateway start`
   - `noca router provider create --name ollama --type local --base-url http://127.0.0.1:11434` (no `/v1`: the router adds it)
   - `noca router route add --alias noca/planning --provider ollama --model <model> --timeout 600`, the same for `noca/general`
   - install `noca-router.service` as a user service
6. **Ollama bridge:** `5_bridge.sh`.
7. **Sandbox:** `noca sandbox create --name godseye --base-tag v0.0.2`. It pulls the signed agent image, about 1.6 GB.
8. **The VM (admin):**
   - `3_create_vm.ps1`, then `4_boot_from_disk.ps1`.
   - The user installs Ubuntu in the VM with their own username and password, turns on automatic login, and runs:
     `sudo apt install -y openssh-server && gsettings set org.gnome.desktop.session idle-delay 0 && gsettings set org.gnome.desktop.screensaver lock-enabled false && hostname -I`
9. **Connect the VM:**
   - `6_vm_bridge.sh <vm ip>`
   - `noca vm add --service-tag v0.0.2` (BYOVM; host 127.0.0.1, port 2222). The user types the VM password.
   - `noca sandbox link godseye <vm>`

## Gotchas (measured, 23 Dec 2026)

- **Ubuntu 24.04 does not work.** NOCA's headless credential store runs `systemd-creds --user`, which needs systemd 256 or newer. 24.04 has 255 and fails with `credential_backend_unavailable`; 26.04 has 259.
- **WSL must use NAT without localhost forwarding.** In mirrored mode, or NAT with localhost forwarding, WSL puts every Linux process (even PID 1) under its own seccomp filter, with a notification listener for port tracking. OpenShell's sandbox then dies with "seccomp notification probe: notification launcher disappeared" (Linux allows one listener per filter chain). With `networkingMode=nat` and `localhostForwarding=false`, the filter count is 0 and the sandbox starts.
- **The bridges.** In that mode WSL cannot reach Windows' 127.0.0.1 or the Hyper-V Default Switch network (Windows does not forward between them). So socat in WSL hands each connection to `stdio_tcp.py`, run by Windows' Python through WSL interop. It joins stdin/stdout to the Windows-side address. Nothing new listens on Windows, and no firewall or routing change is needed. Ollama answers through it in 0.1 s.
- **WSL's idle stop.** WSL stops the distro about 45 s after its last process. The services all come back on their own within about 8 s. While NOCA is in use, God's Eye keeps one `sleep infinity` process alive and ends it after 15 minutes without a NOCA call.
- **gemma4 coordinates.** Without thinking, gemma4 answers clicks on a 0-1000 grid; NOCA v0.0.2 scales that grid for the Gemma 4 family. A forced tool call with a screenshot through the router takes about 6 s.
- **Line endings.** The scripts in this folder must keep LF line endings (`.gitattributes`).
