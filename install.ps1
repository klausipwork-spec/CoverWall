# Copies the built app to the local disk and makes it start when you sign in to Windows.
# (Runs from C:, so it still starts even if this external drive is slow or unplugged at login.)
$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "dist\CoverWall"
$dst = Join-Path $env:LOCALAPPDATA "Programs\CoverWall"
$exe = Join-Path $dst "CoverWall.exe"
if (-not (Test-Path (Join-Path $src "CoverWall.exe"))) { throw "Build it first: .\build.ps1" }

Get-Process CoverWall -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 800
if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null
Copy-Item $src $dst -Recurse

# start at sign-in (same entry as the app's own "Start with Windows" menu item)
Set-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "CoverWall" -Value "`"$exe`""

# Start menu entry, and point the shortcut in this folder at the installed copy
$ws = New-Object -ComObject WScript.Shell
foreach ($path in @((Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\CoverWall.lnk"),
                    (Join-Path $PSScriptRoot "CoverWall.lnk"))) {
    $lnk = $ws.CreateShortcut($path)
    $lnk.TargetPath = $exe
    $lnk.WorkingDirectory = $dst
    $lnk.IconLocation = "$exe,0"
    $lnk.Save()
}

Start-Process $exe -WorkingDirectory $dst
Write-Host "Installed to $dst and set to start when you sign in."
