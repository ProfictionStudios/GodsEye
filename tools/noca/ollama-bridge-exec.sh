#!/bin/bash
# one bridged connection: Windows Python joins this process's stdin/stdout to Windows' 127.0.0.1:11434 (Ollama)
exec /mnt/e/AI/GodsEye/backend/.venv/Scripts/python.exe -I 'D:\GodsEyeTools\noca\scripts\stdio_tcp.py' 127.0.0.1 11434
