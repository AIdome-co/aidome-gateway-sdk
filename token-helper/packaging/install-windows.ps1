# Install aidome-token for every user of this Windows machine, without internet access.
# Run as an administrator from the unzipped bundle, for example as the install command of an
# Intune Win32 app (system context) or from a Group Policy computer startup script.
# Needs Python 3.11 or later installed for all users. Running it again replaces the install.
#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

# ProgramW6432 is the 64-bit Program Files even when Intune runs this from a 32-bit process.
$programFiles = if ($env:ProgramW6432) { $env:ProgramW6432 } else { $env:ProgramFiles }
$prefix = if ($env:AIDOME_TOKEN_PREFIX) { $env:AIDOME_TOKEN_PREFIX } else {
    Join-Path $programFiles 'AIdome\aidome-token'
}

# Find Python 3.11 or later through the py launcher, then python on PATH.
$python = $null
foreach ($version in '3.14', '3.13', '3.12', '3.11') {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py "-$version" -c 'import sys' 2>$null
        if ($LASTEXITCODE -eq 0) { $python = @('py', "-$version"); break }
    }
}
if (-not $python -and (Get-Command python -ErrorAction SilentlyContinue)) {
    & python -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>$null
    if ($LASTEXITCODE -eq 0) { $python = @('python') }
}
if (-not $python) { throw 'aidome-token needs Python 3.11 or later, installed for all users.' }

# Refuse a bundle that changed after AIdome built it.
foreach ($line in Get-Content -LiteralPath 'SHA256SUMS') {
    $expected, $file = $line -split '\s+', 2
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLowerInvariant()
    if ($actual -ne $expected) { throw "Checksum mismatch for $file; do not install this bundle." }
}

# Only ever remove a previous install of ours, never an arbitrary folder.
if (Test-Path -LiteralPath $prefix) {
    if (-not (Test-Path -LiteralPath (Join-Path $prefix 'pyvenv.cfg'))) {
        throw "$prefix exists and is not an aidome-token install."
    }
    Remove-Item -LiteralPath $prefix -Recurse -Force
}
$launcher = $python[0]
$launcherArgs = @($python | Select-Object -Skip 1)
& $launcher @launcherArgs -m venv $prefix
if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
$venvPython = Join-Path $prefix 'Scripts\python.exe'
& $venvPython -m pip install --quiet --disable-pip-version-check --no-index `
    --find-links .\wheels --require-hashes --requirement requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'pip could not install aidome-token from the bundle.' }

# Put aidome-token on every user's PATH (new sessions pick it up).
$scripts = Join-Path $prefix 'Scripts'
$machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
if (($machinePath -split ';') -notcontains $scripts) {
    [Environment]::SetEnvironmentVariable('Path', "$machinePath;$scripts", 'Machine')
}
& (Join-Path $scripts 'aidome-token.exe') --help | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'aidome-token did not start after install.' }
Write-Output "aidome-token installed in $prefix"
