"""GodsEye-Worker.bat's choice of GPUs and build, run in Windows PowerShell 5.1 with stand-in device lists (as llama.cpp's Vulkan
build reports them on the user's PCs). Only the script's function definitions are loaded: nothing is installed, opened or started."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

BAT = Path(__file__).resolve().parents[2] / "cluster" / "GodsEye-Worker.bat"

ALLY = [{"id": "Vulkan0", "name": "AMD Radeon RX 6850M XT", "total_mb": 12272, "free_mb": 11900, "integrated": False},
        {"id": "Vulkan1", "name": "AMD Radeon 780M Graphics", "total_mb": 8192, "free_mb": 7800, "integrated": True}]
X13 = [{"id": "Vulkan0", "name": "NVIDIA GeForce RTX 3080 Laptop GPU", "total_mb": 16384, "free_mb": 15900, "integrated": False},
       {"id": "Vulkan1", "name": "NVIDIA GeForce GTX 1650", "total_mb": 4096, "free_mb": 3900, "integrated": False},
       {"id": "Vulkan2", "name": "AMD Radeon(TM) Graphics", "total_mb": 2048, "free_mb": 1900, "integrated": True}]
DESKTOP = [{"id": "Vulkan0", "name": "NVIDIA GeForce RTX 3090", "total_mb": 24539, "free_mb": 22898, "integrated": False}]
ALLY_ALONE = [{"id": "Vulkan0", "name": "AMD Radeon 780M Graphics", "total_mb": 8192, "free_mb": 7800, "integrated": True},
              {"id": "Vulkan1", "name": "llvmpipe (LLVM 15.0.7, 256 bits)", "total_mb": 16000, "free_mb": 16000, "integrated": True}]

pytestmark = pytest.mark.skipif(not shutil.which("powershell"), reason="needs Windows PowerShell")


def choose(root, devices, args="", cuda="13.4"):
    """-> (names shared, CUDA build or None) as the worker decides them."""
    exe = root / "llama" / "b13269-vulkan" / "llama-server.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"")
    script = f"""
$s = [IO.File]::ReadAllText('{BAT}')
$ps = $s.Substring($s.IndexOf([char]10 + '#PS-BEGIN'))
$t = $null; $e = $null
$ast = [System.Management.Automation.Language.Parser]::ParseInput($ps, [ref]$t, [ref]$e)
if ($e.Count) {{ throw "parse errors: $($e.Count)" }}
foreach ($f in $ast.FindAll({{ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] }}, $true)) {{ . ([scriptblock]::Create($f.Extent.Text)) }}
$TAG = 'b13269'; $ROOT = '{root.resolve()}'; $env:GE_ARGS = '{args}'
function Say($t, $c) {{ }}
function Get-CudaDriver {{ [version]'{cuda}' }}
function Get-Devices($fl) {{ ('{json.dumps(devices)}' | ConvertFrom-Json) | ForEach-Object {{ $_ }} }}   # 5.1: unroll the list
$sh = @(Select-Shared @(Get-Devices 'vulkan'))
@{{ shared = @($sh | ForEach-Object {{ $_.name }}); cuda = Get-CudaWanted }} | ConvertTo-Json -Compress
"""
    out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout.strip().splitlines()[-1])
    shared = r["shared"] if isinstance(r["shared"], list) else [r["shared"]]
    return shared, r["cuda"]


def test_ally_shares_the_dock_and_its_built_in_780m_through_vulkan(tmp_path):
    assert choose(tmp_path, ALLY) == (["AMD Radeon RX 6850M XT", "AMD Radeon 780M Graphics"], None)
    assert choose(tmp_path, ALLY, "/dedicated") == (["AMD Radeon RX 6850M XT"], None)


def test_flow_x13_shares_all_three_and_cuda_only_without_the_amd_one(tmp_path):
    assert choose(tmp_path, X13) == (["NVIDIA GeForce RTX 3080 Laptop GPU", "NVIDIA GeForce GTX 1650", "AMD Radeon(TM) Graphics"], None)
    assert choose(tmp_path, X13, "/dedicated") == (["NVIDIA GeForce RTX 3080 Laptop GPU", "NVIDIA GeForce GTX 1650"], "cuda-13.5")
    assert choose(tmp_path, X13, "/dedicated /vulkan")[1] is None


def test_all_nvidia_pc_uses_the_cuda_build_its_driver_can_run(tmp_path):
    assert choose(tmp_path, DESKTOP) == (["NVIDIA GeForce RTX 3090"], "cuda-13.5")
    assert choose(tmp_path, DESKTOP, cuda="12.6")[1] == "cuda-12.4"
    assert choose(tmp_path, DESKTOP, cuda="12.2")[1] is None          # too old: Vulkan


def test_a_built_in_gpu_alone_is_kept_and_software_renderers_never_count(tmp_path):
    assert choose(tmp_path, ALLY_ALONE, "/dedicated") == (["AMD Radeon 780M Graphics"], None)
