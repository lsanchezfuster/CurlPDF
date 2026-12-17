"""CUPS `lp` print dialog, command builder, and OS window decoration theme sync."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


def apply_os_window_theme(widget: QWidget, dark: bool) -> None:
    """Sync OS window titlebar/decoration color and Qt colorScheme with Dark/Light mode."""
    app = QApplication.instance()
    if app is not None and hasattr(Qt, "ColorScheme"):
        sh = app.styleHints()
        if hasattr(sh, "setColorScheme"):
            try:
                sh.setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
            except Exception:
                pass

    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return

    if sys.platform.startswith("linux"):
        if widget.isVisible() and shutil.which("xprop"):
            try:
                win_id = int(widget.winId())
            except Exception:
                win_id = 0
            if win_id:
                variant = "dark" if dark else "light"
                try:
                    subprocess.Popen(
                        [
                            "xprop",
                            "-id",
                            str(win_id),
                            "-f",
                            "_GTK_THEME_VARIANT",
                            "8u",
                            "-set",
                            "_GTK_THEME_VARIANT",
                            variant,
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except Exception:
                    pass
    elif sys.platform.startswith("win"):
        try:
            import ctypes

            hwnd = int(widget.winId())
            if hwnd:
                val = ctypes.c_int(1 if dark else 0)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, 20, ctypes.byref(val), ctypes.sizeof(val)
                )
        except Exception:
            pass


@dataclass
class PrintJobConfig:
    """Structured CUPS `lp` print job configuration."""

    printer: str = ""
    copies: int = 1
    page_range_mode: str = "all"  # "all" | "current" | "custom"
    page_range_text: str = ""
    page_subset: str = "all"  # "all" | "odd" | "even"
    sides: str = "one-sided"  # "one-sided" | "two-sided-long-edge" | "two-sided-short-edge"
    color_mode: str = "color"  # "color" | "grayscale"
    pages_per_sheet: int = 1  # 1, 2, 4, 6, 9, 16
    orientation: str = "auto"  # "auto" | "portrait" | "landscape"
    media: str = "auto"  # "auto" | "A4" | "Letter" | "Legal" | "A3" | "A5"
    fit_to_page: bool = False
    collate: bool = True


def discover_cups_printers() -> tuple[list[str], str]:
    """Return `(printer_names, default_printer)` from CUPS `lpstat`."""
    printers: list[str] = []
    default_printer = ""
    if not shutil.which("lpstat"):
        return printers, default_printer

    env = dict(os.environ)
    env["LC_ALL"] = "C"

    try:
        res_p = subprocess.run(
            ["lpstat", "-p"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=5,
            env=env,
        )
        if res_p.returncode == 0:
            for line in res_p.stdout.splitlines():
                m = re.match(r"^printer\s+(\S+)", line.strip())
                if m and m.group(1) not in printers:
                    printers.append(m.group(1))
    except Exception:
        pass

    if not printers:
        try:
            res_e = subprocess.run(
                ["lpstat", "-e"],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=5,
                env=env,
            )
            if res_e.returncode == 0:
                for line in res_e.stdout.splitlines():
                    name = line.strip()
                    if name and name not in printers:
                        printers.append(name)
        except Exception:
            pass

    try:
        res_d = subprocess.run(
            ["lpstat", "-d"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=5,
            env=env,
        )
        if res_d.returncode == 0:
            for line in res_d.stdout.splitlines():
                m = re.search(r":\s*(\S+)\s*$", line.strip())
                if m:
                    default_printer = m.group(1)
                    break
    except Exception:
        pass

    if default_printer and default_printer not in printers:
        printers.insert(0, default_printer)
    return printers, default_printer


def sanitize_page_range(text: str, total_pages: int) -> str:
    """Validate and normalize a CUPS `-P` range like `'1-3, 5'` against `total_pages`."""
    raw = (text or "").strip()
    if not raw or total_pages < 1:
        return ""
    tokens = [t.strip() for t in raw.split(",") if t.strip()]
    if not tokens:
        return ""
    out: list[str] = []
    for tok in tokens:
        m = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", tok)
        if not m:
            return ""
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) is not None else start
        if start < 1 or end < start or start > total_pages:
            return ""
        end = min(end, total_pages)
        out.append(str(start) if end == start else f"{start}-{end}")
    return ",".join(out)


def build_lp_command(
    cfg: PrintJobConfig,
    pdf_path: str,
    current_page: int = 1,
    total_pages: int = 1,
) -> list[str]:
    """Build a CUPS `lp` argument list matching the configured print job."""
    cmd: list[str] = ["lp"]

    printer = (cfg.printer or "").strip()
    if printer:
        cmd.extend(["-d", printer])

    copies = max(1, int(cfg.copies))
    if copies > 1:
        cmd.extend(["-n", str(copies)])

    if cfg.page_range_mode == "current":
        cur = max(1, min(max(1, int(total_pages)), int(current_page)))
        cmd.extend(["-P", str(cur)])
    elif cfg.page_range_mode == "custom":
        cleaned = sanitize_page_range(cfg.page_range_text, max(1, int(total_pages)))
        if cleaned:
            cmd.extend(["-P", cleaned])

    if cfg.page_subset in ("odd", "even"):
        cmd.extend(["-o", f"page-set={cfg.page_subset}"])

    if cfg.sides in ("one-sided", "two-sided-long-edge", "two-sided-short-edge"):
        cmd.extend(["-o", f"sides={cfg.sides}"])

    if cfg.color_mode == "grayscale":
        cmd.extend(["-o", "ColorModel=Gray", "-o", "print-color-mode=monochrome"])

    pps = int(cfg.pages_per_sheet)
    if pps > 1:
        cmd.extend(["-o", f"number-up={pps}"])

    if cfg.orientation in ("portrait", "landscape"):
        cmd.extend(["-o", cfg.orientation])

    if cfg.media and cfg.media != "auto":
        cmd.extend(["-o", f"media={cfg.media}"])

    if cfg.fit_to_page:
        cmd.extend(["-o", "fit-to-page"])

    if copies > 1 and cfg.collate:
        cmd.extend(["-o", "Collate=True"])

    cmd.append(pdf_path)
    return cmd


class PrintDialog(QDialog):
    """Detailed CUPS print dialog supporting duplex, grayscale, N-up, ranges, and `lp` preview."""

    def __init__(
        self,
        pdf_display_name: str,
        total_pages: int,
        current_page: int,
        dark_mode: bool = False,
        printers: Optional[list[str]] = None,
        default_printer: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._pdf_display_name = pdf_display_name or "document.pdf"
        self._total_pages = max(1, int(total_pages))
        self._current_page = max(1, min(self._total_pages, int(current_page)))
        self._dark_mode = bool(dark_mode)

        self.setWindowTitle(f"Print — {self._pdf_display_name}")
        self.setModal(True)
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # 1. Printer selection
        grp_printer = QGroupBox("Printer")
        pr_lay = QHBoxLayout(grp_printer)
        pr_lay.setSpacing(8)
        self._combo_printer = QComboBox()
        self._combo_printer.setEditable(True)
        self._combo_printer.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        pr_le = self._combo_printer.lineEdit()
        if pr_le is not None:
            pr_le.setPlaceholderText("System default printer or CUPS queue name (e.g. papercut)")
        self._btn_refresh_printers = QPushButton("Refresh")
        self._btn_refresh_printers.setToolTip("Re-scan CUPS printers (lpstat)")
        self._btn_refresh_printers.clicked.connect(self._on_refresh_printers)
        pr_lay.addWidget(QLabel("Destination:"))
        pr_lay.addWidget(self._combo_printer, stretch=1)
        pr_lay.addWidget(self._btn_refresh_printers)
        root.addWidget(grp_printer)

        # 2. Pages & Copies
        grp_pages = QGroupBox("Pages & Copies")
        pg_form = QFormLayout(grp_pages)
        pg_form.setSpacing(8)

        range_col = QVBoxLayout()
        range_col.setSpacing(6)
        self._bg_range = QButtonGroup(self)
        self._rb_all = QRadioButton(f"All pages (1–{self._total_pages})")
        self._rb_cur = QRadioButton(f"Current page (p. {self._current_page})")
        self._rb_custom = QRadioButton("Custom range:")
        self._rb_all.setChecked(True)
        for rb in (self._rb_all, self._rb_cur, self._rb_custom):
            self._bg_range.addButton(rb)
        range_col.addWidget(self._rb_all)
        range_col.addWidget(self._rb_cur)

        custom_row = QHBoxLayout()
        custom_row.setSpacing(8)
        self._edit_range = QLineEdit()
        self._edit_range.setPlaceholderText("e.g. 1-3, 5, 8-10")
        self._edit_range.setEnabled(False)
        custom_row.addWidget(self._rb_custom)
        custom_row.addWidget(self._edit_range, stretch=1)
        range_col.addLayout(custom_row)
        pg_form.addRow("Range:", range_col)

        copies_row = QHBoxLayout()
        copies_row.setSpacing(12)
        self._spin_copies = QSpinBox()
        self._spin_copies.setRange(1, 99)
        self._spin_copies.setValue(1)
        self._chk_collate = QCheckBox("Collate")
        self._chk_collate.setChecked(True)
        copies_row.addWidget(self._spin_copies)
        copies_row.addWidget(self._chk_collate)
        copies_row.addStretch(1)
        pg_form.addRow("Copies:", copies_row)

        self._combo_subset = QComboBox()
        self._combo_subset.addItem("All pages in range", userData="all")
        self._combo_subset.addItem("Odd pages only", userData="odd")
        self._combo_subset.addItem("Even pages only", userData="even")
        pg_form.addRow("Subset:", self._combo_subset)
        root.addWidget(grp_pages)

        # 3. Double-sided & Color
        grp_opts = QGroupBox("Duplex & Color")
        opt_form = QFormLayout(grp_opts)
        opt_form.setSpacing(8)

        self._combo_sides = QComboBox()
        self._combo_sides.addItem("One-sided", userData="one-sided")
        self._combo_sides.addItem("Two-sided (Long Edge — standard flip)", userData="two-sided-long-edge")
        self._combo_sides.addItem("Two-sided (Short Edge — tablet flip)", userData="two-sided-short-edge")
        opt_form.addRow("Two-sided:", self._combo_sides)

        self._combo_color = QComboBox()
        self._combo_color.addItem("Color", userData="color")
        self._combo_color.addItem("Black & White (Grayscale)", userData="grayscale")
        opt_form.addRow("Color:", self._combo_color)
        root.addWidget(grp_opts)

        # 4. Paper & Layout
        grp_layout = QGroupBox("Paper & Layout")
        lay_form = QFormLayout(grp_layout)
        lay_form.setSpacing(8)

        self._combo_nup = QComboBox()
        for n in (1, 2, 4, 6, 9, 16):
            label = "1 page per sheet" if n == 1 else f"{n} pages per sheet"
            self._combo_nup.addItem(label, userData=n)
        lay_form.addRow("Pages / sheet:", self._combo_nup)

        self._combo_orient = QComboBox()
        self._combo_orient.addItem("Auto (match document)", userData="auto")
        self._combo_orient.addItem("Portrait", userData="portrait")
        self._combo_orient.addItem("Landscape", userData="landscape")
        lay_form.addRow("Orientation:", self._combo_orient)

        self._combo_media = QComboBox()
        self._combo_media.addItem("Printer default", userData="auto")
        for m in ("A4", "Letter", "Legal", "A3", "A5"):
            self._combo_media.addItem(m, userData=m)
        lay_form.addRow("Paper size:", self._combo_media)

        self._chk_fit = QCheckBox("Scale / fit pages to printable area")
        lay_form.addRow("Scaling:", self._chk_fit)
        root.addWidget(grp_layout)

        # 5. Live lp command preview
        cmd_row = QHBoxLayout()
        cmd_row.setSpacing(8)
        cmd_row.addWidget(QLabel("Command:"))
        self._edit_cmd_preview = QLineEdit()
        self._edit_cmd_preview.setReadOnly(True)
        cmd_row.addWidget(self._edit_cmd_preview, stretch=1)
        root.addLayout(cmd_row)

        # 6. Action buttons
        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = btns.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("Print")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

        if printers is None:
            found_printers, found_default = discover_cups_printers()
        else:
            found_printers, found_default = list(printers), default_printer
        self._populate_printers(found_printers, found_default)

        self._rb_all.toggled.connect(self._on_options_changed)
        self._rb_cur.toggled.connect(self._on_options_changed)
        self._rb_custom.toggled.connect(self._on_custom_toggled)
        self._combo_printer.currentTextChanged.connect(self._on_options_changed)
        self._edit_range.textChanged.connect(self._on_options_changed)
        self._spin_copies.valueChanged.connect(self._on_options_changed)
        self._chk_collate.toggled.connect(self._on_options_changed)
        self._combo_subset.currentIndexChanged.connect(self._on_options_changed)
        self._combo_sides.currentIndexChanged.connect(self._on_options_changed)
        self._combo_color.currentIndexChanged.connect(self._on_options_changed)
        self._combo_nup.currentIndexChanged.connect(self._on_options_changed)
        self._combo_orient.currentIndexChanged.connect(self._on_options_changed)
        self._combo_media.currentIndexChanged.connect(self._on_options_changed)
        self._chk_fit.toggled.connect(self._on_options_changed)
        self._on_options_changed()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        apply_os_window_theme(self, self._dark_mode)

    def _populate_printers(self, printers: list[str], default_printer: str) -> None:
        self._combo_printer.blockSignals(True)
        self._combo_printer.clear()
        for name in printers:
            self._combo_printer.addItem(name, userData=name)
        if default_printer and default_printer in printers:
            self._combo_printer.setCurrentText(default_printer)
        elif printers:
            self._combo_printer.setCurrentIndex(0)
        self._combo_printer.blockSignals(False)

    def _on_refresh_printers(self) -> None:
        cur = self._combo_printer.currentText().strip()
        printers, default_p = discover_cups_printers()
        target = cur if cur in printers else default_p
        self._populate_printers(printers, target)
        self._on_options_changed()

    def _on_custom_toggled(self, checked: bool) -> None:
        self._edit_range.setEnabled(bool(checked))
        if checked:
            self._edit_range.setFocus()
        self._on_options_changed()

    def _on_options_changed(self) -> None:
        self._chk_collate.setEnabled(self._spin_copies.value() > 1)
        cmd = build_lp_command(
            self.config(),
            self._pdf_display_name,
            current_page=self._current_page,
            total_pages=self._total_pages,
        )
        self._edit_cmd_preview.setText(shlex.join(cmd))

    def config(self) -> PrintJobConfig:
        """Return the active `PrintJobConfig` represented by dialog controls."""
        range_mode = "all"
        if self._rb_cur.isChecked():
            range_mode = "current"
        elif self._rb_custom.isChecked():
            range_mode = "custom"
        return PrintJobConfig(
            printer=self._combo_printer.currentText().strip(),
            copies=int(self._spin_copies.value()),
            page_range_mode=range_mode,
            page_range_text=self._edit_range.text().strip(),
            page_subset=str(self._combo_subset.currentData() or "all"),
            sides=str(self._combo_sides.currentData() or "one-sided"),
            color_mode=str(self._combo_color.currentData() or "color"),
            pages_per_sheet=int(self._combo_nup.currentData() or 1),
            orientation=str(self._combo_orient.currentData() or "auto"),
            media=str(self._combo_media.currentData() or "auto"),
            fit_to_page=bool(self._chk_fit.isChecked()),
            collate=bool(self._chk_collate.isChecked()),
        )
