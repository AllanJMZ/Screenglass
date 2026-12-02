$ErrorActionPreference = "Stop"

$PcDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $PcDir ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
    throw "No se encontró el entorno virtual en $Python"
}

$AssetsDir = Join-Path $PcDir "screenglass\assets"
$IconPath = Join-Path $AssetsDir "dragonglass.ico"

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name DragonGlass `
    --icon $IconPath `
    --add-data "$AssetsDir;screenglass\assets" `
    --paths $PcDir `
    --distpath (Join-Path $PcDir "dist") `
    --workpath (Join-Path $PcDir "build\pyinstaller") `
    --specpath (Join-Path $PcDir "build") `
    --collect-all av `
    --hidden-import win32clipboard `
    --hidden-import win32con `
    --exclude-module PySide6.QtWebEngineCore `
    --exclude-module PySide6.QtWebEngineWidgets `
    --exclude-module PySide6.QtWebEngineQuick `
    --exclude-module PySide6.QtPdf `
    --exclude-module PySide6.QtPdfWidgets `
    --exclude-module PySide6.Qt3DCore `
    --exclude-module PySide6.Qt3DRender `
    --exclude-module PySide6.QtQuick `
    --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtMultimedia `
    --exclude-module PySide6.QtMultimediaWidgets `
    --exclude-module PySide6.QtSql `
    --exclude-module PySide6.QtCharts `
    --exclude-module PySide6.QtDesigner `
    --exclude-module PySide6.QtTest `
    --exclude-module tkinter `
    (Join-Path $PcDir "launcher.py")

