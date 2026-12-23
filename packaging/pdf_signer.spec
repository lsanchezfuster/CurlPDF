# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build specification for PDF Signer (Windows)."""

from pathlib import Path

ROOT_DIR = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT_DIR / "assets" / "curlpdf.png"), "assets"),
    (str(ROOT_DIR / "assets" / "curlpdf.svg"), "assets"),
    (str(ROOT_DIR / "assets" / "pdf-signer.svg"), "assets"),
    (str(ROOT_DIR / "assets" / "icons"), "assets/icons"),
    (str(ROOT_DIR / "pdf_signer" / "fonts_data"), "pdf_signer/fonts_data"),
]
ico_path = ROOT_DIR / "assets" / "pdf-signer.ico"
if ico_path.is_file():
    datas.append((str(ico_path), "assets"))

hiddenimports = [
    "keyring.backends.Windows",
    "pyhanko.sign.signers",
    "pyhanko.sign.pkcs11",
    "pyhanko.sign.timestamps",
    "pyhanko.stamp",
    "pyhanko_certvalidator",
    "pkcs11",
    "pkcs11._pkcs11",
    "reportlab.graphics.barcode",
]

excludes = [
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebChannel",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "onnxruntime",
    "numpy",
    "networkx",
    "pymupdf4llm",
    "pymupdf_layout",
    "tkinter",
]

a = Analysis(
    [str(ROOT_DIR / "packaging" / "windows_entry.py")],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CurlPDF",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ico_path) if ico_path.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="CurlPDF",
)
