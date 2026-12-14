# GPU pool: use the GPUs of your other PCs

God's Eye can see the GPUs of your other PCs on the same private Wi-Fi or LAN. Each extra PC runs **llama.cpp's RPC server**, which
shares its GPUs. God's Eye on the main PC (the RTX 3090) finds those PCs. It lists every GPU with its VRAM, plus the combined total.

| File | Where | What it does |
|---|---|---|
| `GodsEye-Worker.bat` | each extra PC (Flow X13, ROG Ally, ...) | Installs llama.cpp build **b13269** in `C:\GodsEyeWorker`: Vulkan always, plus CUDA when the PC has an NVIDIA GPU. Opens the firewall for your private network, then shares the GPUs until you close its window. |
| `GodsEye-Connect.bat` | the main PC | Starts God's Eye if needed, then finds and connects every worker, and prints each GPU, its VRAM and the total. |
| **Connect** button | God's Eye, right-hand panel, **GPU pool** | Does the same as `GodsEye-Connect.bat`. |

## Set up an extra PC

1. Get `GodsEye-Worker.bat` onto the PC. In God's Eye, the download button in **GPU pool** gives you the file; copy it over, for
   example on a USB stick.
2. Double-click it. The first run asks for administrator rights once, and asks three questions:
   - **Your God's Eye PC's IP address** (for example 192.168.1.12). With it, only that PC may connect; press Enter to allow
     every PC on your private network.
   - **Make the Wi-Fi Private?** This is only asked if Windows has it set to Public, because Windows blocks sharing there. Say
     yes only for your own home network.
   - **Start automatically when you sign in?** (yes or no)
3. The window then shows, for example, `sharing CUDA0: NVIDIA GeForce RTX 3080 ... 16.0 GB`, along with the PC's address. Leave
   it open. Closing it stops the sharing.

Downloads (official llama.cpp releases from github.com/ggml-org/llama.cpp, build b13269):

| Build | Download |
|---|---|
| Vulkan | 29 MB |
| CUDA 13.5 (drivers that report CUDA 13.x) | 238 MB, plus the 407 MB CUDA runtime |
| CUDA 12.4 (older drivers, 12.4 to 12.x) | 392 MB, plus 373 MB |

Which GPUs a worker shares:
- **Backend:** CUDA when every real GPU in the PC is NVIDIA, otherwise Vulkan. The Flow X13 with the RX 6850M XT dock therefore
  uses Vulkan; with the RTX 3080 dock it uses CUDA.
- **Integrated GPUs** are skipped when the PC also has a dedicated one. On the ROG Ally the integrated GPU is the only one, so it
  is shared.
- **Forcing Vulkan:** `GodsEye-Worker.bat /vulkan` uses Vulkan even on NVIDIA.

Other options:
- `/reinstall` sets the worker up again and asks the questions again.
- `/uninstall` removes the firewall rules, the automatic start and, if you say yes, `C:\GodsEyeWorker`.

## Connect on the main PC

Press **Connect** in God's Eye (right-hand panel, **GPU pool**), or run `cluster\GodsEye-Connect.bat`.
- **The panel** lists:
  - every GPU: this PC's from `nvidia-smi` now; each worker's as llama.cpp measured it when that worker started;
  - each GPU's VRAM;
  - the total number of GPUs and PCs, and the combined VRAM.
- **Offline workers:** a worker whose window was closed is shown struck through and is not counted.
- **Wrong build:** a worker on a different llama.cpp build gets a warning, because RPC needs the same build on every PC. Fix it
  with `/reinstall` on that worker.
- **No workers found:**
  - Make sure the worker window is open on the other PC.
  - Both PCs must be on the same network, set to **Private** on the worker.
  - Some routers block broadcasts or keep Wi-Fi devices apart ("AP isolation" or "client isolation"). In that case, add the
    worker's address with **+** in the panel, or run `GodsEye-Connect.bat 192.168.1.17`.

How it works:
- **Finding workers:**
  - God's Eye sends `GODSEYE-DISCOVER 1` to UDP port 50053, to the broadcast address and to any address you added.
  - Each worker answers with a small JSON packet: its name, llama.cpp build, backend, RPC port and GPUs.
  - God's Eye then checks that the worker's RPC port (TCP 50052) accepts a connection.
- **What "connected" means:** llama.cpp's RPC has no session of its own. "Connected" means found, reachable and remembered (in
  `E:\GodsEye\cluster\state.json`). A model started across the pool (`llama-server --rpc host:50052,...`) is what actually uses
  the workers' VRAM.

## Security

llama.cpp's RPC server has **no password and no encryption**. Anyone who can reach port 50052 can use the GPU and send it data.
That is why the worker:
- opens the firewall only for **Private** or Domain networks, and only for your local subnet, or for the one God's Eye PC address
  you gave;
- shares only while its window is open.

Never forward ports 50052 or 50053 on your router, and never run a worker on public Wi-Fi.
