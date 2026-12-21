# Start a second, private Ollama server on its own port with chosen settings, without touching
# the installed one or any saved environment variable. Stops any previous private server first.
param([int]$Port = 11500, [string]$Flash = "0", [string]$Library = "", [switch]$Eager, [switch]$Stop)
$root = Split-Path $PSScriptRoot -Parent
$pidFile = Join-Path $root "data\alt_ollama.pid"
if (Test-Path $pidFile) {
    $old = Get-Content $pidFile | Select-Object -First 1
    if ($old) { Stop-Process -Id ([int]$old) -Force -ErrorAction SilentlyContinue -Confirm:$false }
    Remove-Item $pidFile -Force -Confirm:$false
    Start-Sleep -Seconds 2
}
if ($Stop) { Write-Output "private server stopped"; exit 0 }
$env:OLLAMA_HOST = "127.0.0.1:$Port"
$env:OLLAMA_MODELS = "D:\AI"
$env:OLLAMA_FLASH_ATTENTION = $Flash
$env:OLLAMA_KEEP_ALIVE = "30m"
if ($Library) { $env:OLLAMA_LLM_LIBRARY = $Library }
# known workaround for "CUDA error: shared object initialization failed" on RTX 50-series cards
if ($Eager) { $env:CUDA_MODULE_LOADING = "EAGER" }
$exe = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"
$p = Start-Process -FilePath $exe -ArgumentList "serve" -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $root "data\alt_ollama.out.log") -RedirectStandardError (Join-Path $root "data\alt_ollama.log")
$p.Id | Out-File -FilePath $pidFile -Encoding ascii
for ($i = 0; $i -lt 30; $i++) {
    try { $v = (Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/version" -TimeoutSec 2).version; break } catch { Start-Sleep -Milliseconds 500 }
}
Write-Output "private Ollama $v on port $Port (flash attention=$Flash, library=$Library), pid $($p.Id)"
