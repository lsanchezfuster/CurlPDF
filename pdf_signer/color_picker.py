"""Modern interactive color swatch bar with live preview and RGB color dialog."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QColorDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)


def rgb_tuple_to_qcolor(rgb: tuple[float, float, float]) -> QColor:
    """Convert normalized (0..1) RGB tuple to QColor."""
    r = max(0, min(255, round(rgb[0] * 255)))
    g = max(0, min(255, round(rgb[1] * 255)))
    b = max(0, min(255, round(rgb[2] * 255)))
    return QColor(r, g, b)


def qcolor_to_rgb_tuple(color: QColor) -> tuple[float, float, float]:
    """Convert QColor to normalized (0..1) RGB tuple."""
    return (
        round(color.redF(), 4),
        round(color.greenF(), 4),
        round(color.blueF(), 4),
    )


def rgb_tuple_to_hex(rgb: tuple[float, float, float]) -> str:
    """Convert normalized (0..1) RGB tuple to #rrggbb hex string."""
    return rgb_tuple_to_qcolor(rgb).name().lower()


def hex_to_rgb_tuple(hex_str: str) -> Optional[tuple[float, float, float]]:
    """Parse #rrggbb hex string into normalized RGB tuple, or None if invalid."""
    color = QColor(hex_str.strip())
    if not color.isValid():
        return None
    return qcolor_to_rgb_tuple(color)


def _rgb_distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


class _ColorPreviewStrip(QWidget):
    """Live visual preview showing how the selected color looks on text."""

    def __init__(self, mode: str = "highlight", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._mode = mode
        self._color = QColor(255, 235, 64)
        self._dark_mode = False
        self._scale_factor = 1.2
        self._variant = ""
        self._stroke_width: float = 2.0
        self._preview_opacity: float = 0.35 if mode == "highlight" else 1.0
        self._preview_font_family: Optional[str] = None
        self._preview_font_italic: bool = False
        self.setFixedHeight(36)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self.update()

    def set_dark_mode(self, dark: bool) -> None:
        self._dark_mode = bool(dark)
        self.update()

    def set_ui_scale(self, factor: float) -> None:
        self._scale_factor = max(0.8, float(factor))
        self.setFixedHeight(max(32, round(32 * self._scale_factor)))
        self.update()

    def set_variant(self, variant: str) -> None:
        self._variant = str(variant or "")
        self.update()

    def set_stroke_width(self, width: float) -> None:
        self._stroke_width = max(1.0, min(10.0, float(width)))
        self.update()

    def set_preview_opacity(self, opacity: float) -> None:
        self._preview_opacity = max(0.10, min(1.0, float(opacity)))
        self.update()

    def set_preview_font(
        self, family: Optional[str], italic: bool = False
    ) -> None:
        self._preview_font_family = family
        self._preview_font_italic = bool(italic)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)

        if self._mode in ("stamp", "shape", "comment") and self._dark_mode:
            border_hex = "#3f3f46"
            bg_hex = "#141416"
        else:
            border_hex = "#3f3f46" if self._dark_mode else "#e2e8f0"
            bg_hex = "#ffffff"

        painter.setPen(QPen(QColor(border_hex), 1))
        painter.setBrush(QColor(bg_hex))
        painter.drawRoundedRect(rect, 6, 6)

        font = QFont(self.font())
        font.setPointSize(max(10, round(10.5 * self._scale_factor)))
        painter.setFont(font)
        text_rect = rect.adjusted(8, 2, -8, -2)

        if self._mode == "highlight":
            fill = QColor(self._color)
            fill.setAlpha(max(26, min(230, round(255 * self._preview_opacity))))
            hl_rect = rect.adjusted(10, 5, -10, -5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(hl_rect, 4, 4)
            painter.setPen(QColor("#0f172a"))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "Highlighted text preview")
        elif self._mode == "underline":
            painter.setPen(QColor("#0f172a"))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "Underlined text preview")
            y = rect.bottom() - 5
            pen = QPen(self._color, 2.2)
            painter.setPen(pen)
            painter.drawLine(rect.left() + 18, y, rect.right() - 18, y)
        elif self._mode == "strikeout":
            painter.setPen(QColor("#0f172a"))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "Strikethrough preview")
            y = rect.center().y()
            pen = QPen(self._color, 2.2)
            painter.setPen(pen)
            painter.drawLine(rect.left() + 18, y, rect.right() - 18, y)
        elif self._mode == "ink":
            cy = rect.center().y()
            ink_col = QColor(self._color)
            ink_col.setAlpha(max(26, min(255, round(255 * self._preview_opacity))))
            pen = QPen(
                ink_col,
                self._stroke_width,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen)
            painter.drawPolyline(
                [
                    QPointF(rect.left() + 18, cy + 5),
                    QPointF(rect.left() + rect.width() * 0.30, cy - 6),
                    QPointF(rect.left() + rect.width() * 0.52, cy + 6),
                    QPointF(rect.left() + rect.width() * 0.74, cy - 5),
                    QPointF(rect.right() - 18, cy + 2),
                ]
            )
        elif self._mode == "text":
            text_font = QFont(font)
            if self._preview_font_family:
                text_font.setFamily(self._preview_font_family)
            text_font.setItalic(self._preview_font_italic)
            painter.setFont(text_font)
            painter.setPen(self._color)
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "Sample filled text Aa Bb")
        elif self._mode == "mark":
            cy = rect.center().y()
            cx = rect.center().x()
            s = max(12.0, rect.height() * 0.48)
            pen = QPen(
                self._color,
                2.5,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen)
            if self._variant == "cross":
                half = s * 0.36
                painter.drawLine(QPointF(cx - half, cy - half), QPointF(cx + half, cy + half))
                painter.drawLine(QPointF(cx + half, cy - half), QPointF(cx - half, cy + half))
            else:
                painter.drawPolyline(
                    [
                        QPointF(cx - s * 0.45, cy + s * 0.05),
                        QPointF(cx - s * 0.10, cy + s * 0.40),
                        QPointF(cx + s * 0.45, cy - s * 0.38),
                    ]
                )
        elif self._mode == "shape":
            cy = rect.center().y()
            cx = rect.center().x()
            s = max(12.0, rect.height() * 0.50)
            lw = self._stroke_width
            pen = QPen(
                self._color,
                lw,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if self._variant == "ellipse":
                painter.drawEllipse(QPointF(cx, cy), s * 0.46, s * 0.36)
            elif self._variant == "arrow":
                ax0, ax1 = cx - s * 0.9, cx + s * 0.9
                head = min(9.0, 4.5 + lw * 0.7)
                painter.drawLine(QPointF(ax0, cy), QPointF(ax1, cy))
                painter.drawLine(QPointF(ax1 - head, cy - head * 0.8), QPointF(ax1, cy))
                painter.drawLine(QPointF(ax1 - head, cy + head * 0.8), QPointF(ax1, cy))
            else:
                painter.drawRect(
                    int(cx - s * 0.65),
                    int(cy - s * 0.34),
                    int(s * 1.3),
                    int(s * 0.68),
                )
        elif self._mode == "comment":
            ns = max(14, round(rect.height() * 0.56))
            ny = round(rect.center().y() - ns / 2.0)
            note_rect = rect.adjusted(10, ny - rect.top(), -(rect.width() - 10 - ns), -(rect.bottom() - ny - ns))
            painter.setPen(QPen(self._color.darker(145), 1.3))
            painter.setBrush(self._color)
            painter.drawRoundedRect(note_rect, 4, 4)
            painter.setPen(QColor("#e2e8f0" if self._dark_mode else "#334155"))
            painter.drawText(
                rect.adjusted(10 + ns + 10, 2, -8, -2),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                "Sticky note comment",
            )
        elif self._mode == "stamp":
            accent_rect = rect.adjusted(6, 5, -(rect.width() - 11), -5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._color)
            painter.drawRoundedRect(accent_rect, 2, 2)
            box_rect = rect.adjusted(14, 4, -8, -4)
            painter.setPen(QPen(self._color, 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box_rect, 4, 4)
            sig_font = QFont(font)
            sig_font.setBold(True)
            painter.setFont(sig_font)
            painter.setPen(self._color if not self._dark_mode else QColor("#f1f5f9"))
            painter.drawText(
                box_rect.adjusted(8, 0, -8, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                "Digitally Signed — Preview",
            )


class ColorSwatchBar(QWidget):
    """Preset color swatches + RGB picker '+' button + optional live preview."""

    colorChanged = Signal(tuple)

    def __init__(
        self,
        presets: dict[str, tuple[str, tuple[float, float, float]]],
        default_key: Optional[str] = None,
        preview_mode: str = "none",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._presets = dict(presets)
        self._keys = list(self._presets.keys())
        self._buttons: dict[str, QPushButton] = {}

        if default_key and default_key in self._presets:
            init_rgb = self._presets[default_key][1]
        elif self._keys:
            init_rgb = self._presets[self._keys[0]][1]
        else:
            init_rgb = (0.14, 0.27, 0.50)

        self._current_rgb: tuple[float, float, float] = init_rgb
        self._selected_key: Optional[str] = self._match_preset_key(init_rgb)
        self._dark_mode: bool = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        for key in self._keys:
            label, rgb = self._presets[key]
            btn = QPushButton("")
            btn.setToolTip(label)
            btn.setFixedSize(24, 24)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=key: self._on_preset_clicked(k))
            self._buttons[key] = btn
            row.addWidget(btn)

        self._btn_custom = QPushButton("+")
        self._btn_custom.setToolTip("Custom RGB color...")
        self._btn_custom.setFixedSize(24, 24)
        self._btn_custom.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_custom.clicked.connect(self._on_custom_clicked)
        row.addWidget(self._btn_custom)
        row.addStretch(1)
        layout.addLayout(row)

        self._lbl_preview: Optional[QLabel] = None
        self._preview: Optional[_ColorPreviewStrip] = None
        if preview_mode != "none":
            prev_row = QHBoxLayout()
            prev_row.setContentsMargins(0, 0, 0, 0)
            prev_row.setSpacing(6)
            self._lbl_preview = QLabel("Preview:")
            self._lbl_preview.setStyleSheet("color: #475569; font-weight: 600;")
            self._preview = _ColorPreviewStrip(mode=preview_mode)
            prev_row.addWidget(self._lbl_preview)
            prev_row.addWidget(self._preview, stretch=1)
            layout.addLayout(prev_row)

        self._refresh_visuals()

    def _match_preset_key(self, rgb: tuple[float, float, float]) -> Optional[str]:
        for key, (_label, preset_rgb) in self._presets.items():
            if _rgb_distance(rgb, preset_rgb) < 0.03:
                return key
        return None

    def current_rgb(self) -> tuple[float, float, float]:
        return self._current_rgb

    def current_key_or_hex(self) -> str:
        """Return matching preset key or '#rrggbb' hex for settings persistence."""
        key = self._match_preset_key(self._current_rgb)
        if key is not None:
            return key
        return rgb_tuple_to_hex(self._current_rgb)

    def set_rgb(self, rgb: tuple[float, float, float], emit_signal: bool = False) -> None:
        self._current_rgb = (
            max(0.0, min(1.0, float(rgb[0]))),
            max(0.0, min(1.0, float(rgb[1]))),
            max(0.0, min(1.0, float(rgb[2]))),
        )
        self._selected_key = self._match_preset_key(self._current_rgb)
        self._refresh_visuals()
        if emit_signal:
            self.colorChanged.emit(self._current_rgb)

    def set_key_or_hex(self, value: str, emit_signal: bool = False) -> None:
        """Select color from preset key or '#rrggbb' hex string."""
        if value in self._presets:
            self.set_rgb(self._presets[value][1], emit_signal=emit_signal)
            return
        parsed = hex_to_rgb_tuple(value)
        if parsed is not None:
            self.set_rgb(parsed, emit_signal=emit_signal)

    def _on_preset_clicked(self, key: str) -> None:
        if key in self._presets:
            self.set_rgb(self._presets[key][1], emit_signal=True)

    def _on_custom_clicked(self) -> None:
        initial = rgb_tuple_to_qcolor(self._current_rgb)
        chosen = QColorDialog.getColor(initial, self, "Choose Color")
        if chosen.isValid():
            self.set_rgb(qcolor_to_rgb_tuple(chosen), emit_signal=True)

    def set_dark_mode(self, dark: bool) -> None:
        self._dark_mode = bool(dark)
        if self._preview is not None:
            self._preview.set_dark_mode(self._dark_mode)
        self._refresh_visuals()

    def set_ui_scale(self, factor: float) -> None:
        if self._preview is not None:
            self._preview.set_ui_scale(factor)

    def set_preview_opacity(self, opacity: float) -> None:
        if self._preview is not None:
            self._preview.set_preview_opacity(opacity)

    def set_preview_font(
        self, family: Optional[str], italic: bool = False
    ) -> None:
        if self._preview is not None:
            self._preview.set_preview_font(family, italic=italic)

    def set_preview_variant(self, variant: str) -> None:
        if self._preview is not None:
            self._preview.set_variant(variant)

    def set_preview_stroke_width(self, width: float) -> None:
        if self._preview is not None:
            self._preview.set_stroke_width(width)

    def _refresh_visuals(self) -> None:
        if self._lbl_preview is not None:
            lbl_col = "#94a3b8" if self._dark_mode else "#475569"
            self._lbl_preview.setStyleSheet(f"color: {lbl_col}; font-weight: 600;")
        sel_col = "#3b82f6" if self._dark_mode else "#2563eb"
        unsel_col = "#475569" if self._dark_mode else "#cbd5e1"
        hover_col = "#60a5fa" if self._dark_mode else "#1d4ed8"
        for key, btn in self._buttons.items():
            _, rgb = self._presets[key]
            hex_col = rgb_tuple_to_hex(rgb)
            is_selected = key == self._selected_key
            border = f"2px solid {sel_col}" if is_selected else f"1px solid {unsel_col}"
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {hex_col}; border: {border}; "
                "border-radius: 6px; padding: 0px; } "
                f"QPushButton:hover {{ border: 2px solid {hover_col}; }}"
            )

        is_custom = self._selected_key is None
        if is_custom:
            custom_hex = rgb_tuple_to_hex(self._current_rgb)
            qcol = rgb_tuple_to_qcolor(self._current_rgb)
            text_hex = "#ffffff" if qcol.lightness() < 140 else "#0f172a"
            self._btn_custom.setStyleSheet(
                f"QPushButton {{ background-color: {custom_hex}; color: {text_hex}; "
                f"border: 2px solid {sel_col}; border-radius: 6px; font-weight: bold; padding: 0px; }}"
            )
            self._btn_custom.setToolTip(f"Custom RGB ({custom_hex.upper()}) — click to change")
        else:
            if self._dark_mode:
                self._btn_custom.setStyleSheet(
                    "QPushButton { background-color: #141416; color: #d4d4d8; "
                    "border: 1px dashed #52525b; border-radius: 6px; font-weight: bold; padding: 0px; } "
                    "QPushButton:hover { background-color: #27272a; border-color: #3b82f6; }"
                )
            else:
                self._btn_custom.setStyleSheet(
                    "QPushButton { background-color: #f1f5f9; color: #334155; "
                    "border: 1px dashed #94a3b8; border-radius: 6px; font-weight: bold; padding: 0px; } "
                    "QPushButton:hover { background-color: #e2e8f0; border-color: #2563eb; }"
                )
            self._btn_custom.setToolTip("Custom RGB color...")

        if self._preview is not None:
            self._preview.set_color(rgb_tuple_to_qcolor(self._current_rgb))


class FloatingColorPopover(QFrame):
    """Compact floating color & quick-action popover anchored beside a tool or element."""

    colorSelected = Signal(tuple)
    opacityChanged = Signal(float)
    commentRequested = Signal()
    deleteRequested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setObjectName("FloatingColorPopover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._dark_mode = False
        self._current_rgb: tuple[float, float, float] = (1.0, 0.92, 0.25)
        self._swatch_buttons: list[tuple[tuple[float, float, float], QPushButton]] = []
        self._suppress_opacity = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(6)

        self._lbl_title = QLabel("")
        self._lbl_title.setVisible(False)
        outer.addWidget(self._lbl_title)

        self._swatch_row = QHBoxLayout()
        self._swatch_row.setContentsMargins(0, 0, 0, 0)
        self._swatch_row.setSpacing(6)
        outer.addLayout(self._swatch_row)

        self._opacity_wrap = QWidget()
        op_lay = QHBoxLayout(self._opacity_wrap)
        op_lay.setContentsMargins(0, 2, 0, 0)
        op_lay.setSpacing(6)
        self._lbl_op = QLabel("Opacity")
        self._slider_op = QSlider(Qt.Orientation.Horizontal)
        self._slider_op.setRange(15, 100)
        self._slider_op.setValue(35)
        self._slider_op.setFixedWidth(104)
        self._lbl_op_val = QLabel("35%")
        self._lbl_op_val.setFixedWidth(34)
        self._lbl_op_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._slider_op.valueChanged.connect(self._on_opacity_slider)
        op_lay.addWidget(self._lbl_op)
        op_lay.addWidget(self._slider_op)
        op_lay.addWidget(self._lbl_op_val)
        self._opacity_wrap.setVisible(False)
        outer.addWidget(self._opacity_wrap)

        self._actions_wrap = QWidget()
        act_lay = QHBoxLayout(self._actions_wrap)
        act_lay.setContentsMargins(0, 2, 0, 0)
        act_lay.setSpacing(6)
        self._btn_comment = QPushButton("Comment")
        self._btn_comment.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_comment.clicked.connect(self._on_comment_clicked)
        self._btn_delete = QPushButton("Delete")
        self._btn_delete.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_delete.clicked.connect(self._on_delete_clicked)
        act_lay.addWidget(self._btn_comment)
        act_lay.addWidget(self._btn_delete)
        self._actions_wrap.setVisible(False)
        outer.addWidget(self._actions_wrap)

        self._btn_custom = QPushButton("+")
        self._btn_custom.setFixedSize(26, 26)
        self._btn_custom.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_custom.setToolTip("Choose custom color...")
        self._btn_custom.clicked.connect(self._on_custom_color)

    def _on_opacity_slider(self, val: int) -> None:
        self._lbl_op_val.setText(f"{val}%")
        if not self._suppress_opacity:
            self.opacityChanged.emit(val / 100.0)

    def _on_comment_clicked(self) -> None:
        self.hide()
        self.commentRequested.emit()

    def _on_delete_clicked(self) -> None:
        self.hide()
        self.deleteRequested.emit()

    def _on_custom_color(self) -> None:
        initial = rgb_tuple_to_qcolor(self._current_rgb)
        chosen = QColorDialog.getColor(initial, self, "Choose Color")
        if chosen.isValid():
            rgb = qcolor_to_rgb_tuple(chosen)
            self._current_rgb = rgb
            self._refresh_styles()
            self.colorSelected.emit(rgb)

    def _on_preset_clicked(self, rgb: tuple[float, float, float]) -> None:
        self._current_rgb = rgb
        self._refresh_styles()
        self.colorSelected.emit(rgb)

    def _clear_swatches(self) -> None:
        for _rgb, btn in self._swatch_buttons:
            self._swatch_row.removeWidget(btn)
            btn.deleteLater()
        self._swatch_buttons.clear()
        self._swatch_row.removeWidget(self._btn_custom)

    def _refresh_styles(self) -> None:
        bg = "#1e1e22" if self._dark_mode else "#ffffff"
        bd = "#3f3f46" if self._dark_mode else "#cbd5e1"
        fg = "#e4e4e7" if self._dark_mode else "#1e293b"
        muted = "#a1a1aa" if self._dark_mode else "#64748b"
        btn_bg = "#27272a" if self._dark_mode else "#f8fafc"
        btn_hover = "#3f3f46" if self._dark_mode else "#e2e8f0"
        sel_ring = "#60a5fa" if self._dark_mode else "#2563eb"

        self.setStyleSheet(
            f"QFrame#FloatingColorPopover {{ background: {bg}; border: 1px solid {bd}; border-radius: 10px; }} "
            f"QLabel {{ color: {muted}; font-size: 11px; background: transparent; }} "
            f"QPushButton {{ background: {btn_bg}; color: {fg}; border: 1px solid {bd}; "
            f"border-radius: 6px; padding: 3px 9px; font-size: 11px; }} "
            f"QPushButton:hover {{ background: {btn_hover}; }}"
        )

        matched_preset = False
        for rgb, btn in self._swatch_buttons:
            hex_col = rgb_tuple_to_hex(rgb)
            is_sel = _rgb_distance(rgb, self._current_rgb) <= 0.04
            if is_sel:
                matched_preset = True
            border = f"2px solid {sel_ring}" if is_sel else f"1px solid {bd}"
            btn.setStyleSheet(
                f"QPushButton {{ background: {hex_col}; border: {border}; border-radius: 13px; padding: 0px; }} "
                f"QPushButton:hover {{ border: 2px solid {sel_ring}; }}"
            )

        if not matched_preset:
            hex_c = rgb_tuple_to_hex(self._current_rgb)
            tc = "#ffffff" if rgb_tuple_to_qcolor(self._current_rgb).lightness() < 140 else "#0f172a"
            self._btn_custom.setStyleSheet(
                f"QPushButton {{ background: {hex_c}; color: {tc}; border: 2px solid {sel_ring}; "
                f"border-radius: 13px; font-weight: 600; font-size: 13px; padding: 0px; }}"
            )
        else:
            self._btn_custom.setStyleSheet(
                f"QPushButton {{ background: {btn_bg}; color: {fg}; border: 1px dashed {bd}; "
                f"border-radius: 13px; font-weight: 600; font-size: 14px; padding: 0px; }} "
                f"QPushButton:hover {{ background: {btn_hover}; border-color: {sel_ring}; }}"
            )

    def open_for(
        self,
        *,
        presets: dict[str, tuple[str, tuple[float, float, float]]],
        current_rgb: tuple[float, float, float],
        global_pos: QPoint,
        dark_mode: bool = False,
        title: str = "",
        show_opacity: bool = False,
        opacity: float = 0.35,
        show_comment: bool = False,
        show_delete: bool = False,
    ) -> None:
        """Configure swatches/controls and display anchored cleanly near global_pos."""
        self._dark_mode = bool(dark_mode)
        self._current_rgb = tuple(float(v) for v in current_rgb)

        if title:
            self._lbl_title.setText(title)
            self._lbl_title.setVisible(True)
        else:
            self._lbl_title.setVisible(False)

        self._clear_swatches()
        for key, (label, rgb) in list(presets.items())[:4]:
            btn = QPushButton("")
            btn.setFixedSize(26, 26)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(label)
            btn.clicked.connect(lambda _chk=False, col=rgb: self._on_preset_clicked(col))
            self._swatch_row.addWidget(btn)
            self._swatch_buttons.append((rgb, btn))
        self._swatch_row.addWidget(self._btn_custom)

        self._opacity_wrap.setVisible(bool(show_opacity))
        if show_opacity:
            self._suppress_opacity = True
            pct = max(15, min(100, round(float(opacity) * 100)))
            self._slider_op.setValue(pct)
            self._lbl_op_val.setText(f"{pct}%")
            self._suppress_opacity = False

        self._btn_comment.setVisible(bool(show_comment))
        self._btn_delete.setVisible(bool(show_delete))
        self._actions_wrap.setVisible(bool(show_comment or show_delete))

        self._refresh_styles()
        self.adjustSize()

        x = global_pos.x()
        y = global_pos.y()
        screen = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left() + 8, min(x, avail.right() - self.width() - 8))
            y = max(avail.top() + 8, min(y, avail.bottom() - self.height() - 8))
        self.move(x, y)
        self.show()
        self.raise_()
