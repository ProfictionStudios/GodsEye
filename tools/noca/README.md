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
| Model router | user service `noca-router` | 127.0.0.1:8090. Both NOCA roles (planning, general / screenshots) go to Ollama's `qwen3.8:27b`, with the compatibility settings in `qwen3.8-compat.toml` (`noca sandbox config set godseye --file ...`) |
| Ollama bridge | user service `ollama-bridge` | Windows' Ollama (127.0.0.1:11434) inside WSL, see below |
| Sandbox `godseye` | Docker, OpenShell | Where the agent runs: Landlock, seccomp, egress allowlist |
| Target `noca-target` | Hyper-V VM, `D:\GodsEyeTools\noca\vm` | Ubuntu 24.04.5 desktop. 4 vCPU, 6 GB, 64 GB disk, Default Switch |
| VM bridges | user services `noca-vm-bridge-*` | VM ports 22 / 8000-8002 on 172.17.0.1:2222 / 8000-8002 (Docker's fixed host address in WSL; `6_vm_bridge.sh <vm ip>`) |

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
   - `3_create_vm.ps1`.
   - **The user chooses the VM password once:** `wsl -d noca -- bash 7_vm_password.sh` (hidden input). The SHA-512 hash goes into the install; the password goes only into NOCA's encrypted credential store.
   - **Self-installing ISO:** `8_build_iso.sh` makes a copy of the Ubuntu 24.04.5 desktop ISO. It has `autoinstall` on the first boot entry (1 s timeout) and `/autoinstall.yaml`:
     - user `noca`, SSH with password login;
     - GDM automatic login into Xorg (NOCA captures X11, not Wayland);
     - no lock, blanking or sleep, no first-login wizard;
     - powers off when done.
   - **`vmhelper.ps1`** (run once as administrator) is the only way Claude can see and drive the VM, because the vmconnect window is elevated.
     - It saves the VM's screen every 4 s to `vmctl\screen.png` and its state to `vmctl\state.txt`.
     - It runs only a fixed list of commands dropped into `vmctl\in\*.cmd`: type, key, combo <vk>+<vk>, click x y, ctrlaltdel, start, turnoff, iso <file in noca\iso>, boot disk|dvd, ip, quit.
   - **The install sequence:** turnoff, iso <autoinstall iso>, boot dvd, start. The install then runs on its own and powers off; then boot disk, start.
9. **Connect the VM:**
   - `10_vm_prereqs.sh` first: passwordless sudo and curl on the VM, which NOCA's service deployment needs. The password is piped from the credential store into sshpass and sudo.
   - Then `9_connect_vm.sh <vm ip>`. It sets up the bridges (`6_vm_bridge.sh`), runs `noca vm add` (BYOVM, 172.17.0.1:2222, user `noca`, password piped from the credential store), `noca sandbox link godseye noca-target`, and runs the tests.
10. **Models:** `noca router route update noca/planning --model qwen3.8:27b` (and the same for noca/general), then `noca sandbox config set godseye --file qwen3.8-compat.toml`.

11. **The VM on demand** (the user's choice): `11_vm_on_demand.ps1` (admin, once).
    - It adds the user to "Hyper-V Administrators" (effective at the next sign-in), makes the VM's MAC static (`00155D000200`) and starts the VM.
    - God's Eye then starts the VM with the first task, runs `noca vm services start noca-target`, and shuts the VM down after 15 idle minutes if it started it.
    - The bridges are set up with `6_vm_bridge.sh noca-vm`: "noca-vm" makes `stdio_tcp.py` look the VM's IP up by its MAC (`arp -a`) each time, keeping the last good one in `vm_ip.txt`.

**First real task, 24 Dec 2026:** "Take a screenshot of the current desktop and describe what is visible" completed. NOCA planned it, took a screenshot through the computer controller, analysed the image, checked itself, and its description matched the VM screen exactly.

## Gotchas (measured, 23 Dec 2026)

- **Ubuntu 24.04 does not work.** NOCA's headless credential store runs `systemd-creds --user`, which needs systemd 256 or newer. 24.04 has 255 and fails with `credential_backend_unavailable`; 26.04 has 259.
- **WSL must use NAT without localhost forwarding.** In mirrored mode, or NAT with localhost forwarding, WSL puts every Linux process (even PID 1) under its own seccomp filter, with a notification listener for port tracking. OpenShell's sandbox then dies with "seccomp notification probe: notification launcher disappeared" (Linux allows one listener per filter chain). With `networkingMode=nat` and `localhostForwarding=false`, the filter count is 0 and the sandbox starts.
- **The bridges.** In that mode WSL cannot reach Windows' 127.0.0.1 or the Hyper-V Default Switch network (Windows does not forward between them). So socat in WSL hands each connection to `stdio_tcp.py`, run by Windows' Python through WSL interop. It joins stdin/stdout to the Windows-side address. Nothing new listens on Windows, and no firewall or routing change is needed. Ollama answers through it in 0.1 s.
- **WSL's idle stop.** WSL stops the distro about 45 s after its last process. The services all come back on their own within about 8 s. While NOCA is in use, God's Eye keeps one `sleep infinity` process alive and ends it after 15 minutes without a NOCA call.
- **gemma4 coordinates.** Without thinking, gemma4 answers clicks on a 0-1000 grid; NOCA v0.0.2 scales that grid for the Gemma 4 family. A forced tool call with a screenshot through the router takes about 6 s.
- **VM address: not 127.0.0.1.** NOCA's agent runs in OpenShell's own network namespace, where 127.0.0.1 is the sandbox itself. With the VM registered at 127.0.0.1, every screenshot failed with "service_transport_error" and no connection showed in OpenShell's log. The bridges therefore listen on Docker's host address 172.17.0.1, and the VM is registered there.
- **Model: gemma4 does not work as the planner.** gemma4 failed NOCA's planner schema three times (an extra `outcome` field, an invented skill `computer_use`), and the task ended with `invalid_plan`. qwen3.8:27b with `constrained_planner_schema`, `repair_json_arguments` and `coordinate_scale = 1000` (it answers clicks on a 0-1000 grid, like gemma4) planned and finished the task. Without thinking it answers a click in 0.5 s.
- **What the VM needs.** NOCA's service deployment needs passwordless sudo, curl, systemd 250+ and systemd-creds on the target. Ubuntu 24.04 desktop has no curl by default.
- **The credential reference is JSON.** `noca credentials put` prints `{"reference": "ncu1:..."}`; `credentials read` needs only the `ncu1:...` part, and anything else gives `credential_corrupt`.
- **The VM's IP.** The installed Ubuntu does not report its IP to Hyper-V (no KVP daemon). Hyper-V keeps it as a "Permanent" neighbour entry on the Default Switch, or a scan for SSH on 172.30.224.0/20 finds it.
- **After a Windows restart:**
  - Hyper-V's Default Switch picks a new address range (172.30.224.x became 172.18.176.x), so a fixed VM IP in the bridges goes stale. That is why the bridges look the VM up by its static MAC.
  - NOCA's controllers on the VM do not start at boot, so God's Eye starts them.
  - The status check waits up to about 70 s for the gateway and sandbox, because WSL wakes cold.
- **Line endings.** The scripts in this folder must keep LF line endings (`.gitattributes`). Python's `write_text` on Windows writes CRLF, which breaks bash (`set: pipefail: invalid option`).
