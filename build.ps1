# Builds AnimeWatcher.exe (single self-contained file) into this folder.
# Usage:  powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) { py -3 -m venv .venv }
$py = ".venv\Scripts\python.exe"
& $py -m pip install -q --upgrade pywebview pystray pillow pyinstaller

# app icon
& $py -c "import app; img = app.make_icon_image(256); img.save('icon.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])"

& $py -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name AnimeWatcher --icon "$PSScriptRoot\icon.ico" `
    --add-data "$PSScriptRoot\ui.html;." `
    --add-data "$PSScriptRoot\watch_overlay.js;." `
    --distpath . --workpath build --specpath build `
    app.py

Write-Host "Built $PSScriptRoot\AnimeWatcher.exe" -ForegroundColor Green
