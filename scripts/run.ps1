# Lance l'interface web locale : http://127.0.0.1:8777
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
& "$root\.venv\Scripts\python.exe" -m uvicorn narrationbot.web.app:app --host 127.0.0.1 --port 8777
