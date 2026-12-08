@echo off
rem Runs CoverWall from source (after build.ps1 or setup has created .venv).
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0CoverWall.pyw"
