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

# Version info stamped into the exe (product name and version, the same in every field), from APP_VERSION in app.py
$ver = [regex]::Match((Get-Content app.py -Raw), 'APP_VERSION = "(\d+)\.(\d+)\.(\d+)"')
if (-not $ver.Success) { throw "APP_VERSION not found in app.py" }
$v = "$($ver.Groups[1]).$($ver.Groups[2]).$($ver.Groups[3])"
$nums = "$($ver.Groups[1]), $($ver.Groups[2]), $($ver.Groups[3]), 0"
New-Item -ItemType Directory -Force build | Out-Null
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($nums), prodvers=($nums), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'aniwatch'),
      StringStruct('FileDescription', 'Anime Watcher'),
      StringStruct('FileVersion', '$v'),
      StringStruct('InternalName', 'AnimeWatcher'),
      StringStruct('LegalCopyright', 'Apache-2.0'),
      StringStruct('OriginalFilename', 'AnimeWatcher.exe'),
      StringStruct('ProductName', 'Anime Watcher'),
      StringStruct('ProductVersion', '$v')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@ | Set-Content -Encoding ascii build\version_info.txt

# app icon
& $py -c "import app; img = app.make_icon_image(256); img.save('icon.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])"
if ($LASTEXITCODE) { throw "icon generation failed" }

& $py -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name AnimeWatcher --icon "$PSScriptRoot\icon.ico" `
    --add-data "$PSScriptRoot\ui.html;." `
    --add-data "$PSScriptRoot\watch_overlay.js;." `
    --version-file "$PSScriptRoot\build\version_info.txt" `
    --distpath . --workpath build --specpath build `
    app.py
if ($LASTEXITCODE) { throw "PyInstaller failed" }

Write-Host "Built $PSScriptRoot\AnimeWatcher.exe ($v)" -ForegroundColor Green
