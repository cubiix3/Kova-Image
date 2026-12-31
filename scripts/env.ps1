# Puts Blood and LLVM on PATH: build/toolchain first, then the per-user installs.
$tools = "$PSScriptRoot/../build/toolchain", "$env:LOCALAPPDATA/Programs"
foreach ($name in 'blood', 'llvm') {
    $exe = $name -eq 'llvm' ? 'lld-link.exe' : 'blood.exe'
    $found = $tools | ForEach-Object { Get-ChildItem "$_/$name" -Recurse -Depth 3 -Filter $exe -ErrorAction Ignore } | Select-Object -First 1
    if ($found) { $env:PATH = "$($found.DirectoryName);$env:PATH" }
    elseif (-not (Get-Command $exe -ErrorAction Ignore)) { throw "$exe was not found. Run scripts/toolchain.ps1." }
}
$version = (blood --version) -join ' '
if ($version -notmatch '\b0\.0\.28\b') { throw "Blood 0.0.28 is required, found: $version" }
