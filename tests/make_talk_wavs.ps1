# Synthesize the lines of a text file with the Windows built-in voice (16 kHz mono wav), one file per line.
param([string]$Lines = "$PSScriptRoot\talk_lines.txt", [string]$OutDir = "$PSScriptRoot\..\data\talk_audio")
Add-Type -AssemblyName System.Speech
New-Item -ItemType Directory -Force $OutDir | Out-Null
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$zh = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1
if ($zh) { $synth.SelectVoice($zh.VoiceInfo.Name) }
$i = 0
foreach ($line in (Get-Content -LiteralPath $Lines -Encoding UTF8)) {
    if (-not $line.Trim()) { continue }
    $i++
    $path = Join-Path $OutDir ("line{0:d2}.wav" -f $i)
    $synth.SetOutputToWaveFile($path, $fmt)
    $synth.Speak($line)
    $synth.SetOutputToNull()
}
$synth.Dispose()
Write-Output ("wrote " + $i + " files")
