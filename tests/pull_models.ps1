# Pull candidate models one after another from the official Ollama library.
# Progress bars go to a log file; only one summary line per model is printed.
param([string[]]$Models)
$log = Join-Path $PSScriptRoot "..\data\pull.log"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
# -File passes "a,b,c" as one string, so split it here
$Models = $Models | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ }
foreach ($m in $Models) {
    $t0 = Get-Date
    "=== $m  start $($t0.ToString('HH:mm:ss'))" | Out-File -FilePath $log -Append -Encoding utf8
    $p = Start-Process -FilePath "ollama" -ArgumentList @("pull", $m) -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput "$log.out" -RedirectStandardError "$log.err"
    $secs = [math]::Round(((Get-Date) - $t0).TotalSeconds)
    $tail = (Get-Content -LiteralPath "$log.err" -Tail 2 -ErrorAction SilentlyContinue) -join ' | '
    if ($tail.Length -gt 200) { $tail = $tail.Substring($tail.Length - 200) }
    "=== $m  exit $($p.ExitCode) after ${secs}s" | Out-File -FilePath $log -Append -Encoding utf8
    Write-Output "$m : exit $($p.ExitCode) in ${secs}s  $tail"
}
"ALL DONE" | Out-File -FilePath $log -Append -Encoding utf8
Write-Output "--- installed now ---"
& ollama list
