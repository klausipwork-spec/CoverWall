# Builds dist\CoverWall\CoverWall.exe (no Python needed on the machine that runs it).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) { py -3 -m venv .venv }
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade -r requirements.txt pyinstaller
& $py tools\make_icon.py

& $py -m PyInstaller --noconfirm --clean --windowed `
    --name CoverWall `
    --icon assets\coverwall.ico `
    --collect-submodules comtypes `
    --hidden-import uiautomation `
    CoverWall.pyw

Write-Host ""
Write-Host "Done: $PSScriptRoot\dist\CoverWall\CoverWall.exe"
