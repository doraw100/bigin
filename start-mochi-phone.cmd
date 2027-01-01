@echo off
rem Double-click to start Mochi with a phone as its mic, speaker and camera (see scripts\start-mochi.ps1).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-mochi.ps1" -Phone
