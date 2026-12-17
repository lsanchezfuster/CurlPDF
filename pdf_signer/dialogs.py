"""Reusable Qt6 dialogs: Document Properties, Signature Drawing Pad, Page Range, Password, and Async Worker."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Optional

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QThread, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .page_ops import DocumentProperties, parse_page_range
from .settings import APP_ICON_CHOICES, resolve_app_icon_path


def _format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024.0:.1f} KB"
    return f"{size / (1024.0 * 1024.0):.2f} MB"


class DocumentPropertiesDialog(QDialog):
    """Modal dialog displaying PDF metadata, page dimensions, encryption, and signatures."""

    def __init__(
        self,
        props: DocumentProperties,
        dark_mode: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Document Properties — {props.file_name}")
        self.setMinimumWidth(480)

        bg = "#141416" if dark_mode else "#f8fafc"
        fg = "#e4e4e7" if dark_mode else "#0f172a"
        sub = "#a1a1aa" if dark_mode else "#475569"
        card_bg = "#1e1e20" if dark_mode else "#ffffff"
        border = "#2e2e32" if dark_mode else "#cbd5e1"
        self.setStyleSheet(
            f"QDialog {{ background: {bg}; color: {fg}; }}"
            f"QLabel {{ color: {fg}; }}"
            f"QLabel[role='key'] {{ color: {sub}; font-weight: 600; }}"
            f"QWidget#PropCard {{ background: {card_bg}; border: 1px solid {border}; border-radius: 8px; }}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 14)
        root.setSpacing(12)

        card = QWidget(self)
        card.setObjectName("PropCard")
        form = QFormLayout(card)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        rows = [
            ("File Name", props.file_name),
            ("Location", props.file_path),
            ("File Size", _format_bytes(props.file_size_bytes)),
            ("Pages", str(props.page_count)),
            ("Page Size", props.page_size_summary),
            ("PDF Version", props.pdf_version or "Unknown"),
            ("Digital Signatures", str(props.signature_count)),
            ("Encrypted", "Yes" if props.is_encrypted else "No"),
            ("Permissions", props.permissions_summary),
            ("Title", props.title or "—"),
            ("Author", props.author or "—"),
            ("Subject", props.subject or "—"),
            ("Keywords", props.keywords or "—"),
            ("Creator", props.creator or "—"),
            ("Producer", props.producer or "—"),
            ("Created", props.creation_date or "—"),
            ("Modified", props.mod_date or "—"),
        ]

        for label_txt, val_txt in rows:
            k_lbl = QLabel(f"{label_txt}:")
            k_lbl.setProperty("role", "key")
            v_lbl = QLabel(val_txt)
            v_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v_lbl.setWordWrap(True)
            form.addRow(k_lbl, v_lbl)

        root.addWidget(card)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        root.addWidget(btns)


class PdfPasswordDialog(QDialog):
    """Prompt dialog for entering the password of an encrypted PDF."""

    def __init__(
        self,
        file_name: str,
        retry_message: str = "",
        dark_mode: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Password Required")
        self.setMinimumWidth(380)

        bg = "#141416" if dark_mode else "#f8fafc"
        fg = "#e4e4e7" if dark_mode else "#0f172a"
        self.setStyleSheet(f"QDialog {{ background: {bg}; color: {fg}; }} QLabel {{ color: {fg}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 14)
        root.setSpacing(10)

        lbl = QLabel(f"'{file_name}' is password-protected.\nEnter the password to open it:")
        lbl.setWordWrap(True)
        root.addWidget(lbl)

        if retry_message:
            err = QLabel(retry_message)
            err.setStyleSheet("color: #ef4444; font-weight: 600;")
            err.setWordWrap(True)
            root.addWidget(err)

        self._edit = QLineEdit(self)
        self._edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._edit.setPlaceholderText("PDF password...")
        root.addWidget(self._edit)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)
        self._edit.setFocus()

    def password(self) -> str:
        return self._edit.text()


class PageRangeDialog(QDialog):
    """Prompt dialog for selecting a 1-based page range (e.g. '1-3, 5')."""

    def __init__(
        self,
        title: str,
        prompt: str,
        page_count: int,
        default_spec: str = "",
        dark_mode: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(360)
        self._page_count = page_count
        self._parsed_indices: list[int] = []

        bg = "#141416" if dark_mode else "#f8fafc"
        fg = "#e4e4e7" if dark_mode else "#0f172a"
        self.setStyleSheet(f"QDialog {{ background: {bg}; color: {fg}; }} QLabel {{ color: {fg}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 14)
        root.setSpacing(10)

        lbl = QLabel(f"{prompt} (1–{page_count}):")
        lbl.setWordWrap(True)
        root.addWidget(lbl)

        self._edit = QLineEdit(default_spec, self)
        self._edit.setPlaceholderText("e.g. 1-3, 5")
        root.addWidget(self._edit)

        self._lbl_err = QLabel("")
        self._lbl_err.setStyleSheet("color: #ef4444; font-size: 12px;")
        self._lbl_err.hide()
        root.addWidget(self._lbl_err)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(self._on_ok)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)
        self._edit.selectAll()
        self._edit.setFocus()

    def _on_ok(self) -> None:
        try:
            self._parsed_indices = parse_page_range(self._edit.text(), self._page_count)
        except ValueError as exc:
            self._lbl_err.setText(str(exc))
            self._lbl_err.show()
            return
        self.accept()

    def selected_indices(self) -> list[int]:
        return list(self._parsed_indices)


class _SignaturePadCanvas(QWidget):
    """Smooth anti-aliased freehand drawing surface for handwritten signatures."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 190)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._strokes: list[tuple[list[QPointF], QColor, float]] = []
        self._active_stroke: Optional[list[QPointF]] = None
        self._pen_color = QColor("#16326b")
        self._pen_width = 3.2

    def set_pen_color(self, color: QColor) -> None:
        self._pen_color = QColor(color)

    def set_pen_width(self, width: float) -> None:
        self._pen_width = max(1.0, float(width))

    def has_strokes(self) -> bool:
        return bool(self._strokes)

    def clear(self) -> None:
        self._strokes.clear()
        self._active_stroke = None
        self.update()

    def undo_stroke(self) -> None:
        if self._strokes:
            self._strokes.pop()
            self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pt = event.position()
            self._active_stroke = [pt]
            self._strokes.append((self._active_stroke, QColor(self._pen_color), self._pen_width))
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._active_stroke is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            pt = event.position()
            if not self._active_stroke or (pt - self._active_stroke[-1]).manhattanLength() >= 1.5:
                self._active_stroke.append(pt)
                self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._active_stroke is not None:
            self._active_stroke = None
            self.update()

    def _draw_strokes(self, painter: QPainter, scale: float = 1.0) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for pts, col, width in self._strokes:
            if not pts:
                continue
            pen = QPen(col, width * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            if len(pts) == 1:
                p = QPointF(pts[0].x() * scale, pts[0].y() * scale)
                painter.drawPoint(p)
            else:
                path = QPainterPath(QPointF(pts[0].x() * scale, pts[0].y() * scale))
                for i in range(1, len(pts)):
                    prev = QPointF(pts[i - 1].x() * scale, pts[i - 1].y() * scale)
                    cur = QPointF(pts[i].x() * scale, pts[i].y() * scale)
                    mid = QPointF((prev.x() + cur.x()) * 0.5, (prev.y() + cur.y()) * 0.5)
                    path.quadTo(prev, mid)
                last = QPointF(pts[-1].x() * scale, pts[-1].y() * scale)
                path.lineTo(last)
                painter.drawPath(path)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        # Subtle signature baseline guide
        guide_y = int(self.height() * 0.76)
        painter.setPen(QPen(QColor("#cbd5e1"), 1.0, Qt.PenStyle.DashLine))
        painter.drawLine(24, guide_y, self.width() - 24, guide_y)
        # Border
        painter.setPen(QPen(QColor("#94a3b8"), 1.0))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        self._draw_strokes(painter, scale=1.0)
        painter.end()

    def export_transparent_png_bytes(self) -> bytes | None:
        """Render strokes at 3x resolution onto a transparent canvas and auto-crop."""
        if not self._strokes:
            return None
        scale = 3.0
        w = max(64, int(round(self.width() * scale)))
        h = max(64, int(round(self.height() * scale)))
        qimg = QImage(w, h, QImage.Format.Format_RGBA8888)
        qimg.fill(Qt.GlobalColor.transparent)
        painter = QPainter(qimg)
        self._draw_strokes(painter, scale=scale)
        painter.end()

        raw = bytes(qimg.constBits())
        pil_img = Image.frombytes("RGBA", (w, h), raw, "raw", "RGBA", qimg.bytesPerLine())
        bbox = pil_img.getbbox()
        if bbox is None:
            return None
        pad = 16
        crop_box = (
            max(0, bbox[0] - pad),
            max(0, bbox[1] - pad),
            min(w, bbox[2] + pad),
            min(h, bbox[3] + pad),
        )
        cropped = pil_img.crop(crop_box)
        buf = BytesIO()
        cropped.save(buf, format="PNG")
        return buf.getvalue()


class SignaturePadDialog(QDialog):
    """Interactive handwritten signature pad that exports a transparent PNG."""

    def __init__(
        self,
        dark_mode: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Draw Handwritten Signature")
        self.setMinimumSize(540, 310)
        self._png_bytes: bytes | None = None

        bg = "#141416" if dark_mode else "#f8fafc"
        fg = "#e4e4e7" if dark_mode else "#0f172a"
        self.setStyleSheet(f"QDialog {{ background: {bg}; color: {fg}; }} QLabel {{ color: {fg}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hint = QLabel("Draw your signature below using your mouse or stylus:")
        root.addWidget(hint)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Ink:"))
        self._combo_color = QComboBox(self)
        self._combo_color.addItem("Navy Blue", userData="#16326b")
        self._combo_color.addItem("Black", userData="#111827")
        self._combo_color.addItem("Royal Blue", userData="#1d4ed8")
        self._combo_color.addItem("Dark Green", userData="#14532d")
        self._combo_color.currentIndexChanged.connect(self._sync_pen)
        controls.addWidget(self._combo_color)

        controls.addWidget(QLabel("Width:"))
        self._combo_width = QComboBox(self)
        for label, val in (("Fine", 2.0), ("Medium", 3.2), ("Bold", 4.8)):
            self._combo_width.addItem(label, userData=val)
        self._combo_width.setCurrentIndex(1)
        self._combo_width.currentIndexChanged.connect(self._sync_pen)
        controls.addWidget(self._combo_width)

        controls.addStretch(1)

        btn_undo = QPushButton("Undo Stroke", self)
        btn_undo.clicked.connect(lambda: self._pad.undo_stroke())
        controls.addWidget(btn_undo)

        btn_clear = QPushButton("Clear", self)
        btn_clear.clicked.connect(lambda: self._pad.clear())
        controls.addWidget(btn_clear)
        root.addLayout(controls)

        self._pad = _SignaturePadCanvas(self)
        root.addWidget(self._pad, 1)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = btns.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("Use Signature")
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _sync_pen(self) -> None:
        hex_col = str(self._combo_color.currentData() or "#16326b")
        width = float(self._combo_width.currentData() or 3.2)
        self._pad.set_pen_color(QColor(hex_col))
        self._pad.set_pen_width(width)

    def _on_accept(self) -> None:
        self._png_bytes = self._pad.export_transparent_png_bytes()
        if not self._png_bytes:
            return
        self.accept()

    def png_bytes(self) -> bytes | None:
        return self._png_bytes


class _FunctionWorker(QThread):
    """Background worker thread running a Python callable without freezing Qt UI."""

    finished_ok = Signal(object)
    failed = Signal(object)

    def __init__(
        self,
        fn: Callable[[], Any],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn()
        except Exception as exc:
            self.failed.emit(exc)
            return
        self.finished_ok.emit(res)


def run_with_progress(
    parent: Optional[QWidget],
    title: str,
    message: str,
    fn: Callable[[], Any],
    dark_mode: bool = False,
) -> Any:
    """Execute fn in a background QThread while displaying a non-freezing progress dialog."""
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setFixedWidth(360)
    dlg.setWindowFlags(
        dlg.windowFlags() & ~Qt.WindowType.WindowCloseButtonHint
    )
    bg = "#141416" if dark_mode else "#f8fafc"
    fg = "#e4e4e7" if dark_mode else "#0f172a"
    dlg.setStyleSheet(f"QDialog {{ background: {bg}; color: {fg}; }} QLabel {{ color: {fg}; }}")

    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(18, 16, 18, 16)
    lay.setSpacing(10)
    lbl = QLabel(message, dlg)
    lbl.setWordWrap(True)
    lay.addWidget(lbl)

    bar = QProgressBar(dlg)
    bar.setRange(0, 0)  # indeterminate busy indicator
    bar.setTextVisible(False)
    bar.setFixedHeight(10)
    lay.addWidget(bar)

    result_box: dict[str, Any] = {"ok": False, "value": None, "error": None}
    worker = _FunctionWorker(fn, parent=dlg)

    def _on_ok(val: Any) -> None:
        result_box["ok"] = True
        result_box["value"] = val
        dlg.accept()

    def _on_err(exc: Exception) -> None:
        result_box["ok"] = False
        result_box["error"] = exc
        dlg.reject()

    worker.finished_ok.connect(_on_ok)
    worker.failed.connect(_on_err)
    worker.start()
    dlg.exec()
    worker.wait()

    if not result_box["ok"]:
        err = result_box["error"]
        if isinstance(err, BaseException):
            raise err
        raise RuntimeError("Operation cancelled or failed.")
    return result_box["value"]


class IconPickerDialog(QDialog):
    """Dialog letting the user choose between the bundled CurlPDF app icon styles."""

    def __init__(
        self,
        initial_key: str = "swiss_curl",
        dark_mode: bool = False,
        first_run: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            "Welcome to CurlPDF — Choose Your App Icon"
            if first_run
            else "Choose CurlPDF App Icon"
        )
        self.setModal(True)
        self._selected_key = (
            initial_key if initial_key in APP_ICON_CHOICES else "swiss_curl"
        )

        if dark_mode:
            bg, card_bg, fg, sub_fg, border, sel_bg, sel_border = (
                "#121316",
                "#1c1d22",
                "#e4e4e7",
                "#a1a1aa",
                "#2e3138",
                "#252836",
                "#3b82f6",
            )
            btn_bg, accent, accent_fg = "#1e1e20", "#dc2626", "#ffffff"
        else:
            bg, card_bg, fg, sub_fg, border, sel_bg, sel_border = (
                "#f8fafc",
                "#ffffff",
                "#0f172a",
                "#475569",
                "#cbd5e1",
                "#eff6ff",
                "#2563eb",
            )
            btn_bg, accent, accent_fg = "#ffffff", "#dc2626", "#ffffff"

        self.setStyleSheet(
            f"QDialog {{ background-color: {bg}; color: {fg}; }} "
            f"QLabel {{ color: {fg}; background: transparent; }} "
            f"QPushButton {{ background-color: {btn_bg}; color: {fg}; border: 1px solid {border}; "
            f"border-radius: 7px; padding: 6px 14px; font-weight: 600; }} "
            f"QPushButton:hover {{ border-color: {sel_border}; }} "
            f"QPushButton#IconConfirmBtn {{ background-color: {accent}; color: {accent_fg}; border-color: {accent}; }} "
            f"QPushButton#IconCardBtn {{ background-color: {card_bg}; border: 2px solid {border}; border-radius: 12px; padding: 12px; }} "
            f"QPushButton#IconCardBtn:checked {{ background-color: {sel_bg}; border-color: {sel_border}; }}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        hdr = QLabel(
            "Choose the icon style for CurlPDF (you can change it anytime from the status bar):"
            if first_run
            else "Select an icon style for CurlPDF:"
        )
        hdr.setWordWrap(True)
        hdr.setStyleSheet("font-size: 13px; font-weight: 600;")
        root.addWidget(hdr)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._card_buttons: dict[str, QPushButton] = {}

        for key, (title, desc, _rel) in APP_ICON_CHOICES.items():
            card_btn = QPushButton(self)
            card_btn.setObjectName("IconCardBtn")
            card_btn.setCheckable(True)
            card_btn.setChecked(key == self._selected_key)
            card_btn.setFixedSize(166, 178)
            card_btn.setCursor(Qt.CursorShape.PointingHandCursor)

            clay = QVBoxLayout(card_btn)
            clay.setContentsMargins(8, 10, 8, 8)
            clay.setSpacing(6)

            img_lbl = QLabel(card_btn)
            img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            img_lbl.setFixedSize(96, 96)
            icon_p = resolve_app_icon_path(key)
            if icon_p is not None and icon_p.is_file():
                pix = QPixmap(str(icon_p))
                if not pix.isNull():
                    img_lbl.setPixmap(
                        pix.scaled(
                            92,
                            92,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
            clay.addWidget(img_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

            title_lbl = QLabel(title, card_btn)
            title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title_lbl.setStyleSheet("font-size: 12px; font-weight: 700;")
            clay.addWidget(title_lbl)

            desc_lbl = QLabel(desc, card_btn)
            desc_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            desc_lbl.setWordWrap(True)
            desc_lbl.setStyleSheet(f"font-size: 10px; font-weight: 400; color: {sub_fg};")
            clay.addWidget(desc_lbl)

            card_btn.toggled.connect(
                lambda checked, k=key: self._on_card_toggled(k, checked)
            )
            self._group.addButton(card_btn)
            self._card_buttons[key] = card_btn
            cards_row.addWidget(card_btn)

        root.addLayout(cards_row)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        if not first_run:
            cancel_btn = QPushButton("Cancel", self)
            cancel_btn.clicked.connect(self.reject)
            btn_row.addWidget(cancel_btn)
        ok_btn = QPushButton("Use Selected Icon", self)
        ok_btn.setObjectName("IconConfirmBtn")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(ok_btn)
        root.addLayout(btn_row)
        self.setFixedSize(self.sizeHint())

    def _on_card_toggled(self, key: str, checked: bool) -> None:
        if checked:
            self._selected_key = key

    def selected_icon_key(self) -> str:
        return self._selected_key
