#Requires -Version 7.0
# Builds the application, the thumbnail provider and the codecs folder beside them.
param(
    [ValidateSet('Debug', 'Release')][string]$Configuration = 'Release',
    # x86-64-v2 covers processors since 2009. AVX2 (x86-64-v3) made no measurable difference, the codecs choose at run time.
    [string]$Cpu = 'x86-64-v2'
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path -Parent $PSScriptRoot
. "$PSScriptRoot/env.ps1"
$deps = "$root/build/deps"
if (-not (Test-Path "$deps/bin/turbojpeg.dll")) { throw 'Codec libraries are missing. Run scripts/deps.ps1.' }
$out = "$root/build/$($Configuration.ToLowerInvariant())"
$null = New-Item -ItemType Directory -Force "$out/codecs"
$env:BLOOD_CPU = $Cpu
$mode = $Configuration -eq 'Release' ? @('--release') : @()
Push-Location $root
try {
    blood build kova.main @mode -o "$out/kova-image.exe"
    blood build kova.shell --emit cdylib @mode -o "$out/kova_thumbnails.dll"
} finally { Pop-Location }
if (-not (llvm-readobj --file-headers "$out/kova-image.exe" | Select-String 'IMAGE_SUBSYSTEM_WINDOWS_GUI')) { throw 'The program would open a console window.' }

# Ship what the program loads and what those libraries import, nothing else.
$queue = [Collections.Generic.Queue[string]]::new()
[regex]::Matches((Get-Content -Raw "$root/package.blood"), 'DELAYLOAD:([^"]+\.dll)') | ForEach-Object { $queue.Enqueue($_.Groups[1].Value) }
$needed = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
while ($queue.Count) {
    $dll = $queue.Dequeue()
    if (-not (Test-Path "$deps/bin/$dll") -or -not $needed.Add($dll)) { continue }
    llvm-readobj --coff-imports "$deps/bin/$dll" | Select-String '^\s+Name: (.+\.dll)$' | ForEach-Object { $queue.Enqueue($_.Matches[0].Groups[1].Value) }
}
Get-ChildItem "$out/codecs" -Filter *.dll | Where-Object { -not $needed.Contains($_.Name) } | Remove-Item
$needed | ForEach-Object { Copy-Item "$deps/bin/$_" "$out/codecs" }
Write-Output "$out ($($needed.Count) codec libraries)"
