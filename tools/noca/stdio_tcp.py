"""Windows side of the WSL -> Windows-localhost bridge for NOCA: copies stdin/stdout to one TCP connection on Windows' 127.0.0.1.

WSL runs in NAT mode without localhost forwarding (with it, or in mirrored mode, WSL puts every Linux process under its own seccomp
filter, and OpenShell's sandbox then cannot install its seccomp notification filter). In NAT mode Linux cannot reach Windows'
127.0.0.1, so socat in WSL listens on its own 127.0.0.1:11434 and starts this script (through WSL's Windows interop) per connection:
    python stdio_tcp.py 127.0.0.1 11434
Nothing listens on Windows; Ollama stays on 127.0.0.1 only. The host "noca-vm" means the NOCA VM, found by its MAC.
"""
import os
import socket
import sys
import threading


VM_MAC = "00-15-5d-00-02-00"          # noca-target's network card (static since 24 Dec 2026)
VM_CACHE = r"D:\GodsEyeTools\noca\vm_ip.txt"


def vm_ip(port: int) -> str:
    """The NOCA VM's current IPv4 address. Hyper-V's Default Switch picks a new range at every Windows start, so the address is
    looked up from the VM's MAC in Windows' neighbour table (arp -a; Hyper-V adds a static entry when it gives the VM its address).
    The last address that answered is kept in VM_CACHE."""
    import re
    import subprocess
    try:
        cached = open(VM_CACHE, encoding="ascii").read().strip()
        socket.create_connection((cached, port), timeout=1.5).close()
        return cached
    except OSError:
        pass
    out = subprocess.run(["arp", "-a"], capture_output=True, text=True, creationflags=0x08000000).stdout.lower()
    for ip, mac in re.findall(r"(\d+\.\d+\.\d+\.\d+)\s+([0-9a-f-]{17})", out):
        if mac == VM_MAC:
            try:
                with open(VM_CACHE, "w", encoding="ascii") as f:
                    f.write(ip)
            except OSError:
                pass
            return ip
    raise OSError("the NOCA VM is not on the network (is it running?)")


def main(host: str, port: int) -> None:
    if host == "noca-vm":
        host = vm_ip(port)
    s = socket.create_connection((host, port))
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    inp, out = sys.stdin.buffer, sys.stdout.buffer

    def up():
        try:
            while True:
                b = inp.read1(65536) if hasattr(inp, "read1") else os.read(inp.fileno(), 65536)
                if not b:
                    break
                s.sendall(b)
        except OSError:
            pass
        finally:
            try:
                s.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    threading.Thread(target=up, daemon=True).start()
    try:
        while True:
            b = s.recv(65536)
            if not b:
                break
            out.write(b)
            out.flush()
    except OSError:
        pass
    finally:
        s.close()


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
