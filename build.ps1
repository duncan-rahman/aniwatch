# Builds AnimeWatcher.exe (single self-contained file) into this folder.
# Usage:  powershell -ExecutionPolicy Bypass -File build.ps1
# In GitHub Actions (or with -NoVenv) it uses the current Python instead of .venv.
param([switch]$NoVenv)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if ($NoVenv -or $env:GITHUB_ACTIONS) {
    $py = "python"
} else {
    if (-not (Test-Path .venv)) { py -3 -m venv .venv }
    $py = ".venv\Scripts\python.exe"
}
& $py -m pip install -q --upgrade pip
& $py -m pip install -q -r requirements.txt
if ($LASTEXITCODE) { throw "pip install failed" }

# app icon
& $py -c "import app; img = app.make_icon_image(256); img.save('icon.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])"
if ($LASTEXITCODE) { throw "icon generation failed" }

& $py -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name AnimeWatcher --icon "$PSScriptRoot\icon.ico" `
    --add-data "$PSScriptRoot\ui.html;." `
    --add-data "$PSScriptRoot\watch_overlay.js;." `
    --distpath . --workpath build --specpath build `
    app.py
if ($LASTEXITCODE) { throw "PyInstaller failed" }

Write-Host "Built $PSScriptRoot\AnimeWatcher.exe" -ForegroundColor Green
