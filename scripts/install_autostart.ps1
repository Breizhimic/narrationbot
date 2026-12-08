# Installe NarrationBot comme les autres bots : démarrage à l'ouverture de session, sans fenêtre,
# et accès HTTPS depuis les appareils du tailnet (iPhone) via Tailscale Serve.
param([int]$Port = 8777)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { throw "venv introuvable : $pythonw" }

# 1. Raccourci dans le dossier Démarrage (pythonw = aucune console)
$startup = [Environment]::GetFolderPath("Startup")
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path $startup "NarrationBot.lnk"))
$link.TargetPath = $pythonw
$link.Arguments = "-m narrationbot service"
$link.WorkingDirectory = $root
$link.WindowStyle = 7
$link.Description = "NarrationBot : interface web locale (port $Port)"
$link.IconLocation = "$pythonw,0"
$link.Save()
Write-Output "Démarrage automatique : $startup\NarrationBot.lnk"

# 2. Tailscale Serve : https://<pc>.<tailnet>.ts.net:$Port -> http://127.0.0.1:$Port (tailnet uniquement, pas Funnel)
$tailscale = @((Get-Command tailscale -ErrorAction SilentlyContinue).Source, "C:\Program Files\Tailscale\tailscale.exe") |
    Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if ($tailscale) {
    & $tailscale serve --bg --https=$Port "http://127.0.0.1:$Port"
    $dns = (& $tailscale status --json | ConvertFrom-Json).Self.DNSName.TrimEnd(".")
    Write-Output "Accès tailnet : https://${dns}:$Port"
} else {
    Write-Output "Tailscale introuvable : accès distant non configuré."
}

# 3. Lancement immédiat (sans attendre le prochain redémarrage)
Start-Process -FilePath $pythonw -ArgumentList "-m narrationbot service" -WorkingDirectory $root -WindowStyle Hidden
Write-Output "Service lancé. Journaux : $root\logs\narrationbot.log"
