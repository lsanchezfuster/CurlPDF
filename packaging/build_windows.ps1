# Build a standalone Windows application bundle (dist\CurlPDF\CurlPDF.exe)
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$VenvPy = Join-Path $RootDir ".venv-win\Scripts\python.exe"
$PyInstaller = Join-Path $RootDir ".venv-win\Scripts\pyinstaller.exe"

if (Get-Process -Name "CurlPDF" -ErrorAction SilentlyContinue) {
    throw "CurlPDF.exe is currently running. Please close it before rebuilding dist\CurlPDF."
}

if (-not (Test-Path $VenvPy)) {
    Write-Host "Creating Windows virtual environment in .venv-win..."
    python -m venv (Join-Path $RootDir ".venv-win")
    & (Join-Path $RootDir ".venv-win\Scripts\pip.exe") install -r (Join-Path $RootDir "requirements.txt") pyinstaller pillow
}

# Generate multi-resolution assets/pdf-signer.ico from assets/curlpdf.svg (fallback assets/pdf-signer.svg)
$IconGen = @"
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from pathlib import Path
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

app = QApplication([])
svg_path = Path(r'$RootDir') / 'assets' / 'curlpdf.svg'
if not svg_path.is_file():
    svg_path = Path(r'$RootDir') / 'assets' / 'pdf-signer.svg'
ico_path = Path(r'$RootDir') / 'assets' / 'pdf-signer.ico'
renderer = QSvgRenderer(str(svg_path))
sizes = [16, 24, 32, 48, 64, 128, 256]
imgs = []
for sz in sizes:
    qimg = QImage(sz, sz, QImage.Format.Format_RGBA8888)
    qimg.fill(Qt.GlobalColor.transparent)
    p = QPainter(qimg)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(p)
    p.end()
    raw = bytes(qimg.constBits())
    im = Image.frombytes('RGBA', (sz, sz), raw, 'raw', 'RGBA', qimg.bytesPerLine())
    imgs.append(im)
imgs[-1].save(str(ico_path), format='ICO', sizes=[(s, s) for s in sizes], append_images=imgs[:-1])
print('Generated icon:', ico_path)
"@

& $VenvPy -c $IconGen
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed." }

Push-Location $RootDir
try {
    & $PyInstaller --noconfirm --clean (Join-Path $RootDir "packaging\pdf_signer.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
} finally {
    Pop-Location
}

Write-Host "Built Windows app bundle: $RootDir\dist\CurlPDF\CurlPDF.exe"
