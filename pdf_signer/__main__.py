"""Entry point for PDF Signer (cross-platform Linux & Windows)."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from .dialogs import IconPickerDialog
from .main_window import MainWindow
from .settings import (
    APP_ICON_CHOICES,
    install_user_desktop_icon,
    load_settings,
    resolve_app_icon_path,
    save_settings,
)


def _resource_path(rel_path: str) -> Path:
    """Resolve asset paths both in source checkouts and PyInstaller bundles."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel_path


def _apply_initial_icon(app: QApplication, icon_key: str) -> None:
    if sys.platform.startswith("win"):
        ico = _resource_path("assets/pdf-signer.ico")
        if ico.is_file() and icon_key in ("", "swiss_curl"):
            app.setWindowIcon(QIcon(str(ico)))
            return
    resolved = resolve_app_icon_path(icon_key or "swiss_curl")
    if resolved is not None and resolved.is_file():
        app.setWindowIcon(QIcon(str(resolved)))
        return
    for rel in ("assets/curlpdf.png", "assets/pdf-signer.svg", "assets/pdf-signer.ico"):
        p = _resource_path(rel)
        if p.is_file():
            app.setWindowIcon(QIcon(str(p)))
            break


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

    settings = load_settings()
    if (
        not settings.app_icon
        and os.environ.get("QT_QPA_PLATFORM") != "offscreen"
        and os.environ.get("CURLPDF_SKIP_ICON_PICKER") != "1"
    ):
        _apply_initial_icon(app, "swiss_curl")
        dlg = IconPickerDialog(
            initial_key="swiss_curl",
            dark_mode=(settings.theme == "dark"),
            first_run=True,
        )
        chosen = (
            dlg.selected_icon_key()
            if dlg.exec() == IconPickerDialog.DialogCode.Accepted
            else "swiss_curl"
        )
        if chosen not in APP_ICON_CHOICES:
            chosen = "swiss_curl"
        settings.app_icon = chosen
        try:
            save_settings(settings)
        except Exception:
            pass
        install_user_desktop_icon(chosen)

    _apply_initial_icon(app, settings.app_icon)

    initial_pdf = sys.argv[1] if len(sys.argv) > 1 else None
    win = MainWindow(initial_pdf=initial_pdf)
    for extra_pdf in sys.argv[2:]:
        if extra_pdf:
            win.open_pdf(extra_pdf)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
