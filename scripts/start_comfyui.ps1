# Lance ComfyUI (API locale sur 127.0.0.1:8188), sans ouvrir le navigateur.
param([string]$ComfyDir = "C:\Dev\ComfyUI")
& "$ComfyDir\venv\Scripts\python.exe" "$ComfyDir\main.py" --listen 127.0.0.1 --port 8188 --disable-auto-launch
