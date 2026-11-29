param(
    [Parameter(Mandatory)] [string]$Wav,
    [Parameter(Mandatory)] [string]$VoiceNames,
    [Parameter(Mandatory)] [int]$Bits
)
$ErrorActionPreference = 'Stop'
if ([IntPtr]::Size * 8 -ne $Bits) { throw "Expected a $Bits-bit host" }

$names = @(Get-Content -LiteralPath $VoiceNames)

function Test-Names($api, $listed) {
    foreach ($name in $names) {
        $count = @($listed | Where-Object { $_ -ceq $name }).Count
        if ($count -ne 1) { throw "$api lists '$name' $count times. Available: [$listed]" }
    }
    Write-Host "PASS $Bits-bit $api lists each voice once: $($names -join ', ')"
}

$sapi = New-Object -ComObject SAPI.SpVoice
$tokens = $sapi.GetVoices()
$descriptions = for ($i = 0; $i -lt $tokens.Count; $i++) { $tokens.Item($i).GetDescription() }
Test-Names 'SAPI.SpVoice' $descriptions

Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $enabled = $synth.GetInstalledVoices() | Where-Object Enabled
    Test-Names 'System.Speech' @($enabled | ForEach-Object { $_.VoiceInfo.Name })
    $synth.SelectVoice($names[0])
    if ($synth.Voice.Name -cne $names[0]) { throw "Selected unexpected voice $($synth.Voice.Name)" }
    $format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(24000, 'Sixteen', 'Mono')
    $synth.SetOutputToWaveFile($Wav, $format)
    $synth.Speak('VoiceLink installer speech check.')
} finally {
    $synth.Dispose()
}
