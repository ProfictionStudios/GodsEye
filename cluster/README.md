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

Which GPUs a worker shares: **every GPU in the PC** with at least 1 GB, built-in graphics included (for example the Ally's Radeon
780M, which uses the RAM you assign to it as VRAM). Software renderers are never counted.

| PC | Shared | Build |
|---|---|---|
| ROG Ally + RX 6850M XT dock | RX 6850M XT 12 GB + Radeon 780M 8 GB | Vulkan |
| Flow X13 + RTX 3080 dock | RTX 3080 16 GB + GTX 1650 4 GB + built-in Radeon | Vulkan |
| A PC whose GPUs are all NVIDIA | all of them | CUDA (faster) |

- **Backend:** CUDA cannot drive AMD or Intel GPUs. So a PC uses CUDA only when every GPU it shares is NVIDIA; otherwise all of
  its GPUs run through Vulkan. The CUDA build is downloaded only when it will be used.
- **`/dedicated`** leaves built-in graphics out: less VRAM, but no slow shared-RAM GPU in the chain. A PC with only built-in
  graphics (the Ally without its dock) still shares it. On the Flow X13 with the 3080 dock this switches to CUDA.
- **`/vulkan`** uses Vulkan even when CUDA would apply.
- These choices are tested (`backend/tests/test_worker_script.py`) with the device lists of your Ally, Flow X13 and desktop.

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

## Run one model across all the GPUs

In the GPU pool panel, under **Run a model across these GPUs**, one button does it all: **Use multi-GPU (Wi-Fi)**. It finds the
worker PCs on your network again, then loads the chosen model across this PC and all of them. The steps:

1. **Install llama.cpp on this PC (once).** It must be build b13269, the same as on the workers.
   - Downloads come from the official llama.cpp releases: Vulkan is 29 MB; CUDA 13.5 is 644 MB and faster on the 3090.
   - Builds go to `E:\GodsEye\cluster\llama\b13269-<build>`. CUDA is used when it's installed.
2. **Pick a model and a context.** The chat's current model is preselected; every Demon AI (Ollama) model is offered. The context defaults to the model's best, the
   Thinking slider's King value. With the workers' VRAM added, longer contexts and bigger models fit.
3. **Press Use multi-GPU (Wi-Fi).** If no worker PC is ready, it says why (none answered, a closed RPC port, or a worker on
   another llama.cpp build) and loads nothing. Otherwise God's Eye:
   - refuses to start while an image, video or 3D job is using the GPU, and otherwise unloads the Demon AI models and Davency's
     cache from the 3090;
   - starts `llama-server` with the model's own Ollama file. The file is read only, never moved or renamed.
   - runs it with `--rpc` pointing at every connected worker on the same build, listening only on `127.0.0.1:8091`.

   The first load sends each worker its part of the model over the network, which is slow over Wi-Fi. Workers keep what they
   receive in `C:\GodsEyeWorker\cache` (`-c`), so the next load of the same model is quicker.
4. **When it's ready**, the panel lists how much each device holds: this PC's GPU and every worker (`RPC...[address]`), plus
   the number of layers on GPUs. These figures come from llama.cpp's own load log, so they prove the workers are really used.

Using it:
- **Chat:** switches to **GPU pool · model** by itself when the model is ready, and back to Demon on this PC when you press Stop.
  You can change it in options › **Who answers**. In this mode the chat is a plain conversation with the model: Demon's web
  search, memory tools, Thinking levels and pictures apply only to Demon on this PC.
- **Agents:** they see it as the provider `pool`.
- **llama.cpp's own chat page:** linked from the panel (http://127.0.0.1:8091).

Press **Stop** when you're done: until then it holds the 3090's VRAM, and other models and generation jobs may not fit.

Tested on 15 Dec 2026, on the 3090 alone (no worker was running):
- llama3.2 loaded with all 29 of 29 layers on the GPU;
- it answered through the chat's GPU pool entry;
- Stop closed it.

A real worker is the next test.

## What it gives you

More **VRAM**, not more speed:
- **Bigger models and longer contexts:** models and contexts too big for the 3090's 24 GB run fully on GPUs instead of spilling
  into system RAM. That is much faster than the spill.
- **Not faster for models that already fit:** llama.cpp splits a model by layers, and every reply passes through each GPU in turn.
  The slower GPUs and every Wi-Fi hop add time, so a model that fits on the 3090 alone answers faster there.
- **Wired network:** an Ethernet cable on the laptops makes both loading and replies faster.

## Security

llama.cpp's RPC server has **no password and no encryption**. Anyone who can reach port 50052 can use the GPU and send it data.
That is why the worker:
- opens the firewall only for **Private** or Domain networks, and only for your local subnet, or for the one God's Eye PC address
  you gave;
- shares only while its window is open.

Never forward ports 50052 or 50053 on your router, and never run a worker on public Wi-Fi.
