"""Entry point for PDF Signer (cross-platform Linux & Windows)."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from .main_window import MainWindow


def _resource_path(rel_path: str) -> Path:
    """Resolve asset paths both in source checkouts and PyInstaller bundles."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel_path


def main() -> int:
    if sys.platform.startswith("win"):
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "io.github.pdfsigner.app"
            )
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app_name = "CurlPDF"
    app.setApplicationName(app_name)
    if not sys.platform.startswith("win"):
        app.setDesktopFileName("curlpdf")

    icon_candidates = (
        ("assets/pdf-signer.ico", "assets/curlpdf.png", "assets/pdf-signer.svg")
        if sys.platform.startswith("win")
        else ("assets/curlpdf.png", "assets/pdf-signer.svg", "assets/pdf-signer.ico")
    )
    for rel in icon_candidates:
        icon_path = _resource_path(rel)
        if icon_path.is_file():
            app.setWindowIcon(QIcon(str(icon_path)))
            break

    initial_pdf = sys.argv[1] if len(sys.argv) > 1 else None
    win = MainWindow(initial_pdf=initial_pdf)
    for extra_pdf in sys.argv[2:]:
        if extra_pdf:
            win.open_pdf(extra_pdf)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
