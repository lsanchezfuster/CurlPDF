"""Theme-aware delegates and helper utilities for Qt6 Fusion widgets."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QModelIndex, QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)


class ComboItemDelegate(QStyledItemDelegate):
    """Explicitly paints QComboBox popup items so mouse hover is always crisp."""

    def __init__(self, dark: bool = False, parent: Optional[object] = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self._dark_mode = bool(dark)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        painter.save()
        is_active = bool(
            option.state
            & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Selected)
        )
        if is_active:
            bg = QColor("#3b82f6" if self._dark_mode else "#2563eb")
            fg = QColor("#ffffff")
        else:
            bg = QColor("#1e1e20" if self._dark_mode else "#ffffff")
            fg = QColor("#e4e4e7" if self._dark_mode else "#0f172a")

        painter.fillRect(option.rect, bg)
        painter.setPen(fg)
        painter.setFont(option.font)

        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        text_rect = option.rect.adjusted(8, 0, -8, 0)
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )
        painter.restore()

    def sizeHint(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> QSize:
        base = super().sizeHint(option, index)
        return QSize(base.width(), max(26, option.fontMetrics.height() + 10))


def apply_combo_delegate(combo: QComboBox, dark: bool = False) -> None:
    """Attach ComboItemDelegate and enable hover tracking on combo popup view."""
    combo.setItemDelegate(ComboItemDelegate(dark=dark, parent=combo))
    view = combo.view()
    if view is not None:
        view.setMouseTracking(True)
        view.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        vp = view.viewport()
        if vp is not None:
            vp.setMouseTracking(True)
            vp.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
