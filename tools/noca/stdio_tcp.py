"""Windows side of the WSL -> Windows-localhost bridge for NOCA: copies stdin/stdout to one TCP connection on Windows' 127.0.0.1.

WSL runs in NAT mode without localhost forwarding (with it, or in mirrored mode, WSL puts every Linux process under its own seccomp
filter, and OpenShell's sandbox then cannot install its seccomp notification filter). In NAT mode Linux cannot reach Windows'
127.0.0.1, so socat in WSL listens on its own 127.0.0.1:11434 and starts this script (through WSL's Windows interop) per connection:
    python stdio_tcp.py 127.0.0.1 11434
Nothing listens on Windows; Ollama stays on 127.0.0.1 only.
"""
import os
import socket
import sys
import threading


def main(host: str, port: int) -> None:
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
