@echo off
rem Double-click to stop a running Mochi (see scripts\stop-mochi.ps1).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop-mochi.ps1"
