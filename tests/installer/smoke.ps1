#requires -Version 5.1
param(
    [Parameter(Mandatory)] [string]$Installer,
    [Parameter(Mandatory)] [string]$InstallDir,
    [switch]$IAmCI
)
$ErrorActionPreference = 'Stop'
if (-not $IAmCI -and $env:CI -ne 'true') { throw 'Installer smoke test requires CI=true or -IAmCI.' }
if (-not [Environment]::Is64BitProcess) { throw 'Use 64-bit Windows PowerShell.' }

$Installer = (Resolve-Path -LiteralPath $Installer).Path
$InstallDir = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
$repo = Resolve-Path "$PSScriptRoot/../.."
$version = (Get-Content "$repo/gui/src-tauri/tauri.conf.json" -Raw | ConvertFrom-Json).version
$uninstallKey = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\VoiceLink'
$clsid = 'SOFTWARE\Classes\CLSID\{D7A5E2B1-3F8C-4E69-A1B4-7C2D9E0F5A38}'
$views = 'Registry64', 'Registry32'
$scratch = (New-Item -Type Directory -Path (Join-Path $env:TEMP ("voicelink-smoke-" + [guid]::NewGuid()))).FullName
$voiceNames = Join-Path $scratch 'voices.txt'
$summary = [Collections.Generic.List[string]]::new()

function Step([string]$label, [scriptblock]$action) {
    Write-Host "Running $label"
    try {
        $evidence = & $action
        $summary.Add("| $label | PASS | $evidence |")
        Write-Host "PASS $label - $evidence"
    } catch {
        $summary.Add("| $label | FAIL | $($_.Exception.Message) |")
        Write-Host "FAIL $label - $_"
        throw
    }
}

function Test-UninstallEntry($expected) {
    $entries = @(
        foreach ($view in $views) {
            $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine', $view)
            $entry = $hklm.OpenSubKey($uninstallKey)
            if ($entry) {
                try {
                    if ($entry.GetValue('DisplayName') -cne 'VoiceLink' -or
                        $entry.GetValue('DisplayVersion') -cne $expected -or
                        ([string]$entry.GetValue('InstallLocation')).Trim('"') -ne $InstallDir) {
                        throw "Unexpected $view entry: name=$($entry.GetValue('DisplayName')), version=$($entry.GetValue('DisplayVersion')), location=$($entry.GetValue('InstallLocation')); expected VoiceLink $expected in $InstallDir"
                    }
                    $view
                } finally { $entry.Dispose() }
            }
            $hklm.Dispose()
        }
    )
    if ($entries.Count -ne 1) { throw "Expected one uninstall entry for $expected, found [$entries]" }
}

function Test-Installed {
    Test-UninstallEntry $version
    foreach ($file in 'voicelink-gui.exe', 'voicelink_sapi.dll', 'voicelink_sapi_32.dll') {
        if (-not (Test-Path -LiteralPath "$InstallDir\$file" -PathType Leaf)) { throw "Missing $InstallDir\$file" }
    }
    if (-not (Test-Path -LiteralPath "$InstallDir\server" -PathType Container)) { throw "Missing $InstallDir\server" }
    foreach ($view in $views) {
        $dll = if ($view -eq 'Registry64') { 'voicelink_sapi.dll' } else { 'voicelink_sapi_32.dll' }
        $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine', $view)
        $key = $hklm.OpenSubKey("$clsid\InprocServer32")
        $actual = if ($key) { $key.GetValue(''); $key.Dispose() }
        $hklm.Dispose()
        if ($actual -ne "$InstallDir\$dll") { throw "$view InprocServer32='$actual', expected '$InstallDir\$dll'" }
    }
    "VoiceLink $version in $InstallDir, payload present, both DLL paths registered"
}

function Test-CleanRegistry {
    foreach ($view in $views) {
        $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine', $view)
        foreach ($path in $uninstallKey, $clsid) {
            $key = $hklm.OpenSubKey($path)
            if ($key) { $key.Dispose(); throw "Unexpected HKLM $view key $path" }
        }
        foreach ($speech in 'Speech', 'Speech_OneCore') {
            $tokens = $hklm.OpenSubKey("SOFTWARE\Microsoft\$speech\Voices\Tokens")
            if ($tokens) {
                $left = @($tokens.GetSubKeyNames() | Where-Object { $_ -like 'VoiceLink_*' })
                $tokens.Dispose()
                if ($left.Count) { throw "Unexpected $view $speech tokens: $left" }
            }
        }
        $hklm.Dispose()
    }
}

function Install($path) {
    # NSIS requires /D= last and unquoted, even when the directory contains spaces.
    $p = Start-Process -FilePath $path -ArgumentList "/S /D=$InstallDir" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "$path exited $($p.ExitCode)" }
}

function Test-Voices($phase) {
    foreach ($bits in 64, 32) {
        Step "$phase speech (x$bits)" {
            $system = if ($bits -eq 64) { 'System32' } else { 'SysWOW64' }
            $powershell = "$env:WINDIR\$system\WindowsPowerShell\v1.0\powershell.exe"
            $wav = "$scratch\$phase-$bits.wav"
            & $powershell -NoProfile -NonInteractive -File "$PSScriptRoot\voices.ps1" -Bits $bits -Wav $wav -VoiceNames $voiceNames | Out-Host
            if ($LASTEXITCODE -ne 0) { throw "$bits-bit voice probe failed (see preceding output)" }
            $audio = & python "$PSScriptRoot\tone.py" --check-wav $wav
            if ($LASTEXITCODE -ne 0) { throw "Invalid $bits-bit WAV (see preceding output)" }
            "11 unique voices in both APIs, $audio"
        }
    }
}

function Uninstall {
    # On Windows -Wait waits for descendants, including the temporary NSIS uninstaller.
    $p = Start-Process "$InstallDir\uninstall.exe" -ArgumentList '/S' -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "Uninstall exited $($p.ExitCode)" }
    Test-CleanRegistry
    'No uninstall entry, engine CLSID or classic/OneCore tokens in either view'
}

$stub = $null
try {
    Step 'Preflight' {
        Test-CleanRegistry
        if (Test-Path -LiteralPath $InstallDir) { throw "Install directory already exists: $InstallDir" }
        $source = Get-Content "$repo/sapi_bridge/src/dllmain.cpp" -Raw
        $table = [regex]::Match($source, '(?s)g_voices\[\]\s*=\s*\{(.*?)\};').Groups[1].Value
        $rows = [regex]::Matches($table, '\{\s*L"VoiceLink_[^"]+",\s*L"([^"]+)",\s*L"([^"]+)"')
        $names = @($rows | ForEach-Object { $_.Groups[1].Value })
        if ($names.Count -ne 11 -or @($names | Sort-Object -Unique).Count -ne 11) { throw "Expected 11 built-in voices, found [$names]" }
        $names | Set-Content -LiteralPath $voiceNames -Encoding ASCII
        $voiceId = $rows[0].Groups[2].Value
        $script:stub = Start-Process python -ArgumentList "`"$PSScriptRoot\tone.py`" --serve $voiceId" -PassThru -NoNewWindow -RedirectStandardOutput "$scratch\stub.out" -RedirectStandardError "$scratch\stub.err"
        $limit = [DateTime]::UtcNow.AddSeconds(10)
        while ((Get-Content "$scratch\stub.out" -ErrorAction SilentlyContinue) -ne 'ready') {
            if ($stub.HasExited -or [DateTime]::UtcNow -gt $limit) { throw "Stub failed to start: $(Get-Content "$scratch\stub.err")" }
            Start-Sleep -Milliseconds 100
        }
        "Clean runner, 11 built-in voices, framed tone server ready for $voiceId"
    }
    Step 'Fresh install' { Install $Installer; Test-Installed }
    Test-Voices 'Fresh'
    Step 'Fresh uninstall' { Uninstall }

    Step 'Release lookup' {
        $script:tag = gh release view --repo ManveerAnand/VoiceLink --json tagName --jq .tagName
        if ($LASTEXITCODE -ne 0 -or -not $tag) { throw 'Latest published release lookup failed' }
        "Latest stable $tag, testing $version"
    }
    if (($tag -creplace '^v', '') -ceq $version) {
        $notice = "Latest release $tag matches build $version"
        Write-Host "::notice::Upgrade skipped. $notice"
        $summary.Add("| Upgrade | SKIP | $notice |")
    } else {
        Step 'Install previous release' {
            gh release download $tag --repo ManveerAnand/VoiceLink --pattern '*x64-setup.exe' --dir $scratch | Out-Host
            if ($LASTEXITCODE -ne 0) { throw "Failed to download installer for $tag" }
            $old = @(Get-ChildItem -LiteralPath $scratch -Filter '*x64-setup.exe' -File)
            if ($old.Count -ne 1) { throw "Expected one release installer, found $($old.Count)" }
            Install $old[0].FullName
            Test-UninstallEntry ($tag -creplace '^v', '')
            "$tag installed in $InstallDir"
        }
        Step 'Upgrade over existing install' { Install $Installer; Test-Installed }
        Test-Voices 'Upgrade'
        Step 'Upgrade uninstall' { Uninstall }
    }
} finally {
    if ($stub -and -not $stub.HasExited) { $stub.Kill(); $stub.WaitForExit() }
    $report = @('| Check | Result | Evidence |', '| --- | --- | --- |') + $summary.ToArray()
    $report | ForEach-Object { Write-Host $_ }
    if ($env:GITHUB_STEP_SUMMARY) { $report | Out-File $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8 }
}
