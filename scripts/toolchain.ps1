#Requires -Version 7.0
# Installs the pinned Blood compiler and the LLVM tools it calls into build/toolchain.
param([string]$Destination = "$PSScriptRoot/../build/toolchain")
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$null = New-Item -ItemType Directory -Force $Destination
$destination = (Resolve-Path $Destination).Path

function Get-Archive([string]$Url, [string]$Sha256) {
    $file = Join-Path $destination ([IO.Path]::GetFileName([uri]::UnescapeDataString($Url)))
    if (-not (Test-Path $file)) { curl.exe -sSfL --retry 3 -o $file $Url }
    if ((Get-FileHash $file).Hash -ne $Sha256) { throw "Checksum mismatch: $file" }
    $file
}

$blood = Get-Archive https://github.com/anomalyco/blood/releases/download/v0.0.28/blood-0.0.28-windows-x86_64.zip 096ab95093b94792736121437f43f5eed7a240d14030196c126db79dd1f6aa0b
$llvm = Get-Archive https://github.com/llvm/llvm-project/releases/download/llvmorg-23.1.7/clang%2Bllvm-23.1.7-x86_64-pc-windows-msvc.tar.zst 525654af41500b4ead89a02f1657d23fc1351ffb3950a936155fd19bf77c5322
$tar = "$env:SystemRoot/System32/tar.exe"
$null = New-Item -ItemType Directory -Force "$destination/blood", "$destination/llvm"
& $tar -xf $blood -C "$destination/blood"
$wanted = 'bin/LLVM-C.dll', 'bin/clang.exe', 'bin/clang-cl.exe', 'bin/lld-link.exe', 'bin/llvm-ar.exe', 'bin/llvm-lib.exe', 'bin/llvm-rc.exe', 'bin/llvm-readobj.exe', 'lib/clang'
# The archive needs a 1 GB window, which the tar of older Windows versions refuses.
if (Get-Command zstd -ErrorAction Ignore) {
    zstd -d -q -f --long=30 $llvm -o "$destination/llvm.tar"
    $llvm = "$destination/llvm.tar"
}
& $tar -xf $llvm -C "$destination/llvm" --strip-components 1 @($wanted | ForEach-Object { "*/$_" })
Remove-Item "$destination/llvm.tar" -ErrorAction Ignore
Write-Output "Blood and LLVM are in $destination"
