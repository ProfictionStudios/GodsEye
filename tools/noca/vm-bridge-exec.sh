#!/bin/bash
# one bridged connection to the NOCA target VM: Windows Python joins stdin/stdout to <vm ip>:<port> (Windows can reach Hyper-V's
# Default Switch; WSL in NAT mode cannot, and nothing new listens on Windows)
exec /mnt/e/AI/GodsEye/backend/.venv/Scripts/python.exe -I 'D:\GodsEyeTools\noca\scripts\stdio_tcp.py' "$1" "$2"
