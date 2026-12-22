# Builds dist\YAHV.exe, a single portable file.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python = ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    py -3.12 -m venv .venv
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE) { throw "Could not install the dependencies" }
}

& $python tools\make_icon.py
if ($LASTEXITCODE) { throw "Could not create the icon" }

cmd /c native\build.cmd
if ($LASTEXITCODE) { throw "Could not compile the thumbnail DLL" }

# Build aside, so that a failure leaves the current program untouched.
& $python -m PyInstaller --noconfirm --log-level WARN --distpath build\new yahv.spec
if ($LASTEXITCODE) { throw "Build failed" }

New-Item -ItemType Directory -Force dist | Out-Null
try { Move-Item build\new\YAHV.exe dist\YAHV.exe -Force }
catch { throw "Close YAHV first, then build again" }
Write-Host "Done: dist\YAHV.exe"
