#Requires -Version 7.0
<#
Builds the pinned native codec libraries into build/deps (bin, lib, licenses).
Needs Visual Studio 2022 (C++), Git, CMake, Ninja and a Rust toolchain (resvg only).
#>
param([string]$Work = "$PSScriptRoot/../build/toolchain")
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path -Parent $PSScriptRoot
$null = New-Item -ItemType Directory -Force $Work
$work = (Resolve-Path $Work).Path
$out = Join-Path $root 'build/deps'
$env:VCPKG_DISABLE_METRICS = '1'

function Get-Source([string]$Name, [string]$Url, [string]$Commit) {
    $path = Join-Path $work $Name
    if (-not (Test-Path "$path/.git")) {
        git init -q $path
        git -C $path remote add origin $Url
    }
    git -C $path fetch -q --depth 1 origin $Commit
    git -C $path -c advice.detachedHead=false checkout -q --force $Commit
    $path
}

. "$PSScriptRoot/msvc-env.ps1"

$vcpkg = Get-Source vcpkg https://github.com/microsoft/vcpkg 8e3f3fc6a0705eb7777a9cad1260ca1daf317370
$zlib = Get-Source zlib-ng https://github.com/zlib-ng/zlib-ng 12731092979c6d07f42da27da673a9f6c7b13586
$resvg = Get-Source resvg https://github.com/linebender/resvg b923c756ac3fbbbac9d456a1485bdd8158438b7f
$bcdec = Get-Source bcdec https://github.com/iOrange/bcdec 80859ed3b7afb1c527a2a99d70c61457bea72d0c

# The tool belongs to its registry, so a new pin brings a new tool.
if (-not (Test-Path "$vcpkg/vcpkg.exe") -or (Get-Content "$work/vcpkg.pin" -ErrorAction Ignore) -ne (git -C $vcpkg rev-parse HEAD)) { & "$vcpkg/bootstrap-vcpkg.bat" -disableMetrics; git -C $vcpkg rev-parse HEAD | Set-Content "$work/vcpkg.pin" }

# FFmpeg gets no network, protocol, encoder or device code at all.
$overlay = Join-Path $work 'ports'
Remove-Item -Recurse -Force $overlay -ErrorAction Ignore
$null = New-Item -ItemType Directory $overlay
Copy-Item -Recurse "$vcpkg/ports/ffmpeg" $overlay
$port = "$overlay/ffmpeg/portfile.cmake"
$text = Get-Content -Raw $port
$anchor = '--enable-runtime-cpudetect --disable-autodetect'
if (-not $text.Contains($anchor)) { throw 'The FFmpeg port changed: its restrictions no longer apply.' }
Set-Content $port $text.Replace($anchor, "$anchor --disable-network --disable-protocols --disable-encoders --disable-muxers --disable-devices --disable-filters")

$installed = Join-Path $work 'installed'
Push-Location "$PSScriptRoot/deps"
try {
    & "$vcpkg/vcpkg.exe" install --triplet x64-kova --host-triplet x64-kova `
        "--overlay-triplets=$PSScriptRoot/deps/triplets" "--overlay-ports=$overlay" `
        "--x-install-root=$installed" "--x-buildtrees-root=$work/bt" "--x-packages-root=$work/pk" --clean-after-build
} finally { Pop-Location }

cmake -S $zlib -B "$work/zlib-out" -G Ninja -DCMAKE_BUILD_TYPE=Release -DZLIB_COMPAT=ON -DBUILD_TESTING=OFF -DWITH_GTEST=OFF -DBUILD_SHARED_LIBS=ON -DCMAKE_POLICY_DEFAULT_CMP0091=NEW -DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded
cmake --build "$work/zlib-out"

$flags = $env:RUSTFLAGS
$env:RUSTFLAGS = '-C target-feature=+crt-static'
try { cargo build --locked --release --manifest-path "$resvg/crates/c-api/Cargo.toml" --target x86_64-pc-windows-msvc --target-dir "$work/resvg-out" }
finally { $env:RUSTFLAGS = $flags }

$bc = New-Item -ItemType Directory -Force "$work/bcdec-out"
Push-Location $bc
try {
    Set-Content bcdec.c "#define BCDEC_IMPLEMENTATION`n#define BCDEC_BC4BC5_PRECISE`n#include `"bcdec.h`""
    cl /nologo /O2 /MT /LD /I $bcdec bcdec.c /Febcdec.dll /link "/DEF:$PSScriptRoot/deps/bcdec.def"
} finally { Pop-Location }

Remove-Item -Recurse -Force $out -ErrorAction Ignore
$null = New-Item -ItemType Directory "$out/bin", "$out/lib", "$out/licenses", "$out/sources"
$triplet = "$installed/x64-kova"
Copy-Item "$triplet/bin/*.dll" "$out/bin"
Copy-Item "$triplet/lib/*.lib" "$out/lib"
# The LGPL asks for the source of these four next to the binaries.
foreach ($name in 'ffmpeg', 'libheif', 'libde265', 'libraw') {
    $recipe = "$vcpkg/ports/$name"
    $version = [regex]::Match((Get-Content -Raw "$recipe/vcpkg.json"), '"version[^"]*": "([^"]+)"').Groups[1].Value
    $from = [regex]::Match((Get-Content -Raw "$recipe/portfile.cmake"), 'REPO\s+(\S+)\s+REF "?([^"\s]+)"?\s+SHA512 (\w+)')
    $ref = $from.Groups[2].Value.Replace('${VERSION}', $version)
    $archive = "$out/sources/$name-$version.tar.gz"
    curl.exe -sSfL --retry 3 -o $archive "https://github.com/$($from.Groups[1].Value)/archive/$ref.tar.gz"
    if ((Get-FileHash -Algorithm SHA512 $archive).Hash -ne $from.Groups[3].Value) { throw "Checksum mismatch: $archive" }
    Copy-Item -Recurse ($name -eq 'ffmpeg' ? "$overlay/ffmpeg" : $recipe) "$out/sources/build-$name"
}
if (-not (Test-Path "$out/bin/libde265.dll")) { throw 'libheif was built without its HEVC decoder.' }
foreach ($share in Get-ChildItem "$triplet/share" -Directory -Exclude vcpkg-*, *-registry, pkgconf, ffmpeg-bin2c) {
    if (Test-Path "$($share.FullName)/copyright") { Copy-Item "$($share.FullName)/copyright" "$out/licenses/$($share.Name).txt" }
}
# zlib-ng is a drop-in for zlib's DLL and reads PNG and TIFF noticeably faster.
if (-not (Test-Path "$out/bin/libz.dll")) { throw 'The zlib port names its DLL differently now.' }
Copy-Item "$work/zlib-out/zlib1.dll" "$out/bin/libz.dll"
Copy-Item "$zlib/LICENSE.md" "$out/licenses/zlib-ng.txt"
$rust = "$work/resvg-out/x86_64-pc-windows-msvc/release"
Copy-Item "$rust/resvg.dll" "$out/bin"
Copy-Item "$rust/resvg.dll.lib" "$out/lib/resvg.lib"
# resvg links its crates statically, so their notices ship with it.
$meta = cargo metadata --locked --format-version 1 --filter-platform x86_64-pc-windows-msvc --manifest-path "$resvg/crates/c-api/Cargo.toml" | ConvertFrom-Json
$linked = cargo tree --locked --target x86_64-pc-windows-msvc -e normal --prefix none --format '{p}' --manifest-path "$resvg/crates/c-api/Cargo.toml" | ForEach-Object { ($_ -split ' ')[0, 1] -join ' ' } | Sort-Object -Unique
$text = foreach ($p in $meta.packages | Where-Object { "$($_.name) v$($_.version)" -in $linked } | Sort-Object name) {
    $folder = Split-Path $p.manifest_path
    "==== $($p.name) $($p.version) ($($p.license)) $($p.repository)"
    Get-ChildItem $folder -File | Where-Object Name -Match '^(LICEN[CS]E|COPYING|NOTICE|UNLICENSE)' | ForEach-Object { Get-Content $_; '' }
}
$text, (Get-Content "$resvg/LICENSE-MIT", "$resvg/LICENSE-APACHE") | Set-Content "$out/licenses/resvg.txt"
Copy-Item "$bc/bcdec.dll" "$out/bin"
Copy-Item "$bc/bcdec.lib" "$out/lib"
Copy-Item "$bcdec/LICENSE" "$out/licenses/bcdec.txt"
Write-Output "Codec libraries are in $out"
