# Arrête le service NarrationBot et l'instance ComfyUI qu'il a lancée (les autres ComfyUI ne sont pas touchés).
$services = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
    Where-Object { $_.CommandLine -match "-m narrationbot service" }
foreach ($svc in $services) {
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$($svc.ProcessId)" |
        Where-Object { $_.CommandLine -match "ComfyUI" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false -ErrorAction SilentlyContinue; "ComfyUI arrêté ($($_.ProcessId))" }
    Stop-Process -Id $svc.ProcessId -Force -Confirm:$false -ErrorAction SilentlyContinue
    "NarrationBot arrêté ($($svc.ProcessId))"
}
if (-not $services) { "NarrationBot ne tourne pas." }
