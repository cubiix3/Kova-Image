#Requires -Version 7.0
# Builds the per-user installer from the portable folder. Needs Inno Setup 6.
param([string]$Destination = "$PSScriptRoot/../dist")
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$iscc = (Get-Command ISCC.exe -ErrorAction Ignore)?.Source
$iscc ??= "$env:LOCALAPPDATA/Programs/Inno Setup 6", "${env:ProgramFiles(x86)}/Inno Setup 6", "$env:ProgramFiles/Inno Setup 6" |
    ForEach-Object { "$_/ISCC.exe" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw 'Inno Setup 6 was not found.' }
$zip = & "$PSScriptRoot/package.ps1" -Destination $Destination | Select-Object -Last 1
$stage = $zip -replace '\.zip$'
$version = [regex]::Match($stage, 'Kova-Image-(.+)-x64$').Groups[1].Value
& $iscc /Qp "/DStageDir=$stage" "/DAppVersion=$version" "/O$(Split-Path $stage)" "$PSScriptRoot/../packaging/kova-image.iss"
$setup = "$(Split-Path $stage)/Kova-Image-$version-x64-setup.exe"
"$((Get-FileHash $setup).Hash.ToLowerInvariant())  $(Split-Path -Leaf $setup)" | Set-Content -Encoding ascii "$setup.sha256"
Write-Output $setup
