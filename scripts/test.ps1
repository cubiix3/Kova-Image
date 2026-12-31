#Requires -Version 7.0
# Static check and all unit tests.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
. "$PSScriptRoot/env.ps1"
$env:PATH = "$PSScriptRoot/../build/deps/bin;$env:PATH"
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    blood check
    blood test
} finally { Pop-Location }
