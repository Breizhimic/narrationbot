# Retire le démarrage automatique et l'accès Tailscale, puis arrête le service. Les histoires ne sont pas touchées.
param([int]$Port = 8777)

$link = Join-Path ([Environment]::GetFolderPath("Startup")) "NarrationBot.lnk"
if (Test-Path $link) { Remove-Item $link -Confirm:$false; "Raccourci de démarrage retiré." }

$tailscale = @((Get-Command tailscale -ErrorAction SilentlyContinue).Source, "C:\Program Files\Tailscale\tailscale.exe") |
    Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if ($tailscale) { & $tailscale serve --https=$Port off; "Tailscale Serve retiré sur le port $Port." }

& (Join-Path $PSScriptRoot "stop.ps1")
