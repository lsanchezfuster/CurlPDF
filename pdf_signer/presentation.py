"""Full-screen PDF presentation visualizer."""

from __future__ import annotations

from typing import Optional

import pymupdf
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QLabel, QWidget


class PresentationWindow(QWidget):
    """Full-screen PDF slide viewer with keyboard/mouse navigation and blackout mode."""

    closedOnPage = Signal(int)

    def __init__(
        self,
        doc: pymupdf.Document,
        start_page: int = 0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("PDF Presentation")
        self.setWindowFlags(
            Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

        self._doc = doc
        self._total = len(doc)
        self._page_index = max(0, min(start_page, max(0, self._total - 1)))
        self._screen_mode: str = "slide"  # "slide" | "black" | "white"

        self._cached_pixmap: Optional[QPixmap] = None
        self._cached_key: Optional[tuple[int, int, int, float]] = None

        self._hud = QLabel(self)
        self._hud.setStyleSheet(
            "QLabel { background: rgba(15, 23, 42, 205); color: #f8fafc; "
            "border: 1px solid rgba(148, 163, 184, 90); border-radius: 8px; "
            "padding: 8px 16px; font-size: 13px; font-weight: 500; }"
        )
        self._hud.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._hud_timer = QTimer(self)
        self._hud_timer.setSingleShot(True)
        self._hud_timer.timeout.connect(self._hud.hide)

        self._show_hud()

    @property
    def page_index(self) -> int:
        return self._page_index

    def _show_hud(self) -> None:
        state_note = ""
        if self._screen_mode == "black":
            state_note = "  [BLACKOUT]"
        elif self._screen_mode == "white":
            state_note = "  [WHITEOUT]"
        self._hud.setText(
            f"Slide {self._page_index + 1} / {self._total}{state_note}   •   "
            "← / → / Click: Navigate   •   B / W: Screen   •   Esc: Exit"
        )
        self._hud.adjustSize()
        x = max(12, (self.width() - self._hud.width()) // 2)
        y = max(12, self.height() - self._hud.height() - 24)
        self._hud.move(x, y)
        self._hud.show()
        self._hud.raise_()
        self._hud_timer.start(2500)

    def next_page(self) -> None:
        if self._screen_mode != "slide":
            self._screen_mode = "slide"
            self.update()
            self._show_hud()
            return
        if self._page_index < self._total - 1:
            self._page_index += 1
            self.update()
        self._show_hud()

    def prev_page(self) -> None:
        if self._screen_mode != "slide":
            self._screen_mode = "slide"
            self.update()
            self._show_hud()
            return
        if self._page_index > 0:
            self._page_index -= 1
            self.update()
        self._show_hud()

    def go_to_page(self, idx: int) -> None:
        if 0 <= idx < self._total:
            self._page_index = idx
            self._screen_mode = "slide"
            self.update()
            self._show_hud()

    def toggle_blackout(self) -> None:
        self._screen_mode = "slide" if self._screen_mode == "black" else "black"
        self.update()
        self._show_hud()

    def toggle_whiteout(self) -> None:
        self._screen_mode = "slide" if self._screen_mode == "white" else "white"
        self.update()
        self._show_hud()

    def _render_current_slide(self) -> Optional[QPixmap]:
        if self._total <= 0 or self.width() <= 10 or self.height() <= 10:
            return None

        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = (self._page_index, self.width(), self.height(), dpr)
        if self._cached_pixmap is not None and self._cached_key == key:
            return self._cached_pixmap

        page = self._doc[self._page_index]
        rect = page.rect
        if rect.width <= 0 or rect.height <= 0:
            return None

        fit_scale = min(self.width() / rect.width, self.height() / rect.height)
        render_scale = max(0.2, fit_scale * dpr)
        pix = page.get_pixmap(
            matrix=pymupdf.Matrix(render_scale, render_scale), alpha=False
        )
        qimg = QImage(
            pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
        ).copy()
        qpix = QPixmap.fromImage(qimg)
        qpix.setDevicePixelRatio(dpr)

        self._cached_pixmap = qpix
        self._cached_key = key
        return qpix

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        k = event.key()
        if k in (Qt.Key.Key_Escape, Qt.Key.Key_Q, Qt.Key.Key_F5):
            self.close()
            return
        if k in (
            Qt.Key.Key_Right,
            Qt.Key.Key_Down,
            Qt.Key.Key_Space,
            Qt.Key.Key_PageDown,
            Qt.Key.Key_Return,
        ):
            self.next_page()
            return
        if k in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Up,
            Qt.Key.Key_Backspace,
            Qt.Key.Key_PageUp,
        ):
            self.prev_page()
            return
        if k == Qt.Key.Key_Home:
            self.go_to_page(0)
            return
        if k == Qt.Key.Key_End:
            self.go_to_page(self._total - 1)
            return
        if k == Qt.Key.Key_B:
            self.toggle_blackout()
            return
        if k == Qt.Key.Key_W:
            self.toggle_whiteout()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.next_page()
        elif event.button() == Qt.MouseButton.RightButton:
            self.prev_page()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._show_hud()
        super().mouseMoveEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        dy = event.angleDelta().y()
        if dy < 0:
            self.next_page()
        elif dy > 0:
            self.prev_page()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._hud.isVisible():
            x = max(12, (self.width() - self._hud.width()) // 2)
            y = max(12, self.height() - self._hud.height() - 24)
            self._hud.move(x, y)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._hud_timer.stop()
        self.closedOnPage.emit(self._page_index)
        super().closeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        if self._screen_mode == "black":
            painter.fillRect(self.rect(), QColor(0, 0, 0))
            return
        if self._screen_mode == "white":
            painter.fillRect(self.rect(), QColor(255, 255, 255))
            return

        painter.fillRect(self.rect(), QColor(11, 15, 23))
        qpix = self._render_current_slide()
        if qpix is not None:
            dpr = qpix.devicePixelRatio() or 1.0
            logical_w = round(qpix.width() / dpr)
            logical_h = round(qpix.height() / dpr)
            x = (self.width() - logical_w) // 2
            y = (self.height() - logical_h) // 2
            painter.drawPixmap(x, y, qpix)
