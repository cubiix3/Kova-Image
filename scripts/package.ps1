#Requires -Version 7.0
# Builds the release and packs the portable folder and ZIP into dist.
param([string]$Destination = "$PSScriptRoot/../dist", [string]$Cpu = 'x86-64-v2')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$version = [regex]::Match((Get-Content -Raw "$root/package.blood"), 'version: "([^"]+)"').Groups[1].Value
& "$PSScriptRoot/build.ps1" -Configuration Release -Cpu $Cpu

$licenses = Get-ChildItem "$root/build/deps/licenses" -File
if (-not $licenses) { throw 'License texts of the codec libraries are missing. Run scripts/deps.ps1.' }

$null = New-Item -ItemType Directory -Force $Destination
$name = "Kova-Image-$version-x64"
$stage = Join-Path (Resolve-Path $Destination).Path $name
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
$null = New-Item -ItemType Directory $stage, "$stage/licenses"
Copy-Item -Recurse "$root/build/release/kova-image.exe", "$root/build/release/kova_thumbnails.dll", "$root/build/release/codecs" $stage
Copy-Item "$root/README.md", "$root/LICENSE", "$root/LICENSE-MIT", "$root/LICENSE-APACHE", "$root/THIRD_PARTY_NOTICES.md" $stage
Copy-Item $licenses "$stage/licenses"
Get-ChildItem "$stage/codecs" -File | ForEach-Object {
    if ((Get-Item $_).Length -eq 0) { throw "Empty library: $_" }
}
$zip = "$stage.zip"
$sources = "$stage-lgpl-sources.zip"
Remove-Item $zip, "$zip.sha256", $sources -ErrorAction Ignore
[IO.Compression.ZipFile]::CreateFromDirectory($stage, $zip, 'SmallestSize', $true)
"$((Get-FileHash $zip).Hash.ToLowerInvariant())  $name.zip" | Set-Content -Encoding ascii "$zip.sha256"
# Publish this one together with the binaries, the LGPL asks for it.
[IO.Compression.ZipFile]::CreateFromDirectory((Resolve-Path "$root/build/deps/sources").Path, $sources, 'NoCompression', $false)
Write-Output $sources $zip
