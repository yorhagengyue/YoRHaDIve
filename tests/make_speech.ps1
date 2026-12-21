# Synthesize test commands with the Windows built-in voice (16 kHz mono wav), so speech
# recognition can be tested without a person at the microphone.
param([string]$OutDir = "$PSScriptRoot\..\data\test_audio")
Add-Type -AssemblyName System.Speech
New-Item -ItemType Directory -Force $OutDir | Out-Null
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$lines = Get-Content -LiteralPath "$PSScriptRoot\speech_lines.txt" -Encoding UTF8
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = $synth.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name + ' (' + $_.VoiceInfo.Culture + ')' }
Write-Output ("voices: " + ($voices -join ', '))
$zh = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1
if ($zh) { $synth.SelectVoice($zh.VoiceInfo.Name) }
$i = 0
foreach ($line in $lines) {
    if (-not $line.Trim()) { continue }
    $i++
    $path = Join-Path $OutDir ("cmd{0:d2}.wav" -f $i)
    $synth.SetOutputToWaveFile($path, $fmt)
    $synth.Speak($line)
    $synth.SetOutputToNull()
    Write-Output ("wrote " + (Split-Path $path -Leaf))
}
$synth.Dispose()
