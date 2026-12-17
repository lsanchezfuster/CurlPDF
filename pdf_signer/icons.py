"""Crisp minimalist SVG vector icons for toolbars and lateral tool buttons."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_SVG_TEMPLATES: dict[str, str] = {
    "select": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M5 3.5 L18.5 11.8 L12.2 13.4 L9.2 19.8 Z"
                fill="{color}" fill-opacity="0.22"
                stroke="{color}" stroke-width="2.4" stroke-linejoin="round"/>
        </svg>
    """,
    "text": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4.5 6.5 V4.5 H19.5 V6.5" stroke="{color}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M12 4.5 V19.5" stroke="{color}" stroke-width="2.6" stroke-linecap="round"/>
          <path d="M8 19.5 H16" stroke="{color}" stroke-width="2.5" stroke-linecap="round"/>
        </svg>
    """,
    "check": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4.5 12.5 L9.5 17.5 L19.5 6.5"
                stroke="{color}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "cross": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M5.5 5.5 L18.5 18.5 M18.5 5.5 L5.5 18.5"
                stroke="{color}" stroke-width="2.7" stroke-linecap="round"/>
        </svg>
    """,
    "highlight": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4 19.5 H20" stroke="{color}" stroke-width="3.2" stroke-linecap="round"/>
          <path d="M14.5 4.2 L19.8 9.5 L10.6 18.7 L6.2 19.2 L5.3 15.0 Z"
                fill="{color}" fill-opacity="0.22"
                stroke="{color}" stroke-width="2.4" stroke-linejoin="round"/>
          <path d="M12.3 6.4 L17.6 11.7" stroke="{color}" stroke-width="2.2"/>
        </svg>
    """,
    "underline": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M7 4.5 V11.5 C7 14.3 9.2 16.5 12 16.5 C14.8 16.5 17 14.3 17 11.5 V4.5"
                stroke="{color}" stroke-width="2.6" stroke-linecap="round"/>
          <path d="M4.5 20 H19.5" stroke="{color}" stroke-width="2.8" stroke-linecap="round"/>
        </svg>
    """,
    "sign": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M13.5 3.5 L20.5 10.5 L11.5 16.2 L5.5 18.5 L7.8 12.5 Z"
                fill="{color}" fill-opacity="0.20"
                stroke="{color}" stroke-width="2.3" stroke-linejoin="round"/>
          <path d="M5.5 18.5 L11.2 12.8" stroke="{color}" stroke-width="2.2" stroke-linecap="round"/>
          <circle cx="12.2" cy="11.8" r="1.4" fill="{color}"/>
          <path d="M4 20.5 C7.5 19.2, 10.5 21.3, 14 20.0 C16 19.3, 18 20.5, 20.5 19.8"
                stroke="{color}" stroke-width="2.2" stroke-linecap="round"/>
        </svg>
    """,
    "undo": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M9 14 L4 9 L9 4" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M4 9 H14.5 C17.8 9 20 11.2 20 14.5 C20 17.8 17.8 20 14.5 20 H11"
                stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>
        </svg>
    """,
    "redo": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M15 14 L20 9 L15 4" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M20 9 H9.5 C6.2 9 4 11.2 4 14.5 C4 17.8 6.2 20 9.5 20 H13"
                stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>
        </svg>
    """,
    "open": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M3 7.5 C3 6.4 3.9 5.5 5 5.5 H9.5 L11.5 7.8 H19 C20.1 7.8 21 8.7 21 9.8 V17.5 C21 18.6 20.1 19.5 19 19.5 H5 C3.9 19.5 3 18.6 3 17.5 Z"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        </svg>
    """,
    "save": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M5 4 H16.5 L20 7.5 V19 C20 19.6 19.6 20 19 20 H5 C4.4 20 4 19.6 4 19 V5 C4 4.4 4.4 4 5 4 Z"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
          <path d="M8 4 V9 H15 V4" stroke="{color}" stroke-width="1.6" stroke-linejoin="round"/>
          <rect x="7.5" y="13" width="9" height="7" rx="0.8" stroke="{color}" stroke-width="1.6"/>
        </svg>
    """,
    "present": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3" y="4" width="18" height="12.5" rx="1.8"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.8"/>
          <path d="M10.2 8.0 L15.2 10.25 L10.2 12.5 Z" fill="{color}"/>
          <path d="M12 16.5 V20 M8.5 20 H15.5" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
        </svg>
    """,
    "reader": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4 9 V5 C4 4.4 4.4 4 5 4 H9 M15 4 H19 C19.6 4 20 4.4 20 5 V9 M20 15 V19 C20 19.6 19.6 20 19 20 H15 M9 20 H5 C4.4 20 4 19.6 4 19 V15"
                stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "moon": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M20.5 14.5 A8.5 8.5 0 1 1 9.5 3.5 A6.8 6.8 0 0 0 20.5 14.5 Z"
                fill="{color}" fill-opacity="0.12"
                stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        </svg>
    """,
    "sun": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <circle cx="12" cy="12" r="4.2"
                  fill="{color}" fill-opacity="0.14"
                  stroke="{color}" stroke-width="1.8"/>
          <path d="M12 2.5 V5 M12 19 V21.5 M2.5 12 H5 M19 12 H21.5
                   M5.3 5.3 L7.1 7.1 M16.9 16.9 L18.7 18.7
                   M18.7 5.3 L16.9 7.1 M7.1 16.9 L5.3 18.7"
                stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
        </svg>
    """,
    "comment": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4 5.5 C4 4.4 4.9 3.5 6 3.5 H18 C19.1 3.5 20 4.4 20 5.5 V14.5 C20 15.6 19.1 16.5 18 16.5 H10 L5.5 20.5 V16.5 H6 C4.9 16.5 4 15.6 4 14.5 Z"
                fill="{color}" fill-opacity="0.18"
                stroke="{color}" stroke-width="2.4" stroke-linejoin="round"/>
          <path d="M8 8.5 H16 M8 12 H13.5" stroke="{color}" stroke-width="2.2" stroke-linecap="round"/>
        </svg>
    """,
    "shape": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3.5" y="4.5" width="11" height="10" rx="1.2"
                fill="{color}" fill-opacity="0.18"
                stroke="{color}" stroke-width="2.4"/>
          <circle cx="15.5" cy="14.5" r="5"
                  fill="{color}" fill-opacity="0.18"
                  stroke="{color}" stroke-width="2.4"/>
        </svg>
    """,
    "search": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <circle cx="10.5" cy="10.5" r="6.2"
                  fill="{color}" fill-opacity="0.08"
                  stroke="{color}" stroke-width="1.8"/>
          <path d="M15.2 15.2 L20 20" stroke="{color}" stroke-width="2.0" stroke-linecap="round"/>
        </svg>
    """,
    "rotate": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M20 4.5 V9.5 H15" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M19.5 9.5 A8 8 0 1 0 19.8 14" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
        </svg>
    """,
    "print": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M7 8 V4.5 H17 V8" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
          <rect x="4" y="8" width="16" height="8" rx="1.8"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.8"/>
          <rect x="7" y="13.5" width="10" height="6.5" rx="0.8" fill="none" stroke="{color}" stroke-width="1.8"/>
        </svg>
    """,
    "pages": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3.5" y="4" width="17" height="16" rx="2"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.8"/>
          <path d="M9.5 4 V20" stroke="{color}" stroke-width="1.8"/>
          <path d="M5.5 8 H7.8 M5.5 12 H7.8 M5.5 16 H7.8" stroke="{color}" stroke-width="1.7" stroke-linecap="round"/>
        </svg>
    """,
    "strikeout": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M16.5 7.5 C16.5 5.6 14.5 4.5 12 4.5 C9.4 4.5 7.8 5.6 7.8 7.3 C7.8 8.8 9.0 9.6 11.4 10.2"
                stroke="{color}" stroke-width="2.5" stroke-linecap="round"/>
          <path d="M7.5 16.5 C7.5 18.4 9.5 19.5 12.2 19.5 C14.8 19.5 16.6 18.3 16.6 16.5 C16.6 15.1 15.5 14.3 13.4 13.7"
                stroke="{color}" stroke-width="2.5" stroke-linecap="round"/>
          <path d="M4 12 H20" stroke="{color}" stroke-width="2.8" stroke-linecap="round"/>
        </svg>
    """,
    "ink": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M3.5 17.5 C6.5 10.5, 9.8 10.5, 11.8 15.2 C13.8 19.8, 16.8 18.5, 20.5 7.2"
                stroke="{color}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "image": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3.5" y="4.5" width="17" height="15" rx="2"
                fill="{color}" fill-opacity="0.16"
                stroke="{color}" stroke-width="2.4"/>
          <circle cx="8.8" cy="9.5" r="2.0" fill="{color}"/>
          <path d="M4.5 17.5 L9.5 12.5 L13.5 16 L16.2 13.3 L19.5 17.5"
                stroke="{color}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "fit_page": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="6" y="3.5" width="12" height="17" rx="1.6"
                fill="{color}" fill-opacity="0.07"
                stroke="{color}" stroke-width="1.8"/>
          <path d="M12 6.5 V17.5 M9.5 9 L12 6.5 L14.5 9 M9.5 15 L12 17.5 L14.5 15"
                stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "two_page": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3" y="4.5" width="8" height="15" rx="1.3"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.8"/>
          <rect x="13" y="4.5" width="8" height="15" rx="1.3"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.8"/>
        </svg>
    """,
    "properties": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <circle cx="12" cy="12" r="8.5"
                  fill="{color}" fill-opacity="0.08"
                  stroke="{color}" stroke-width="1.8"/>
          <path d="M12 11 V16.2" stroke="{color}" stroke-width="2.0" stroke-linecap="round"/>
          <circle cx="12" cy="7.8" r="1.2" fill="{color}"/>
        </svg>
    """,
    "arrow_up": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M12 19 V5" stroke="{color}" stroke-width="2.8" stroke-linecap="round"/>
          <path d="M6.5 10.5 L12 5 L17.5 10.5" stroke="{color}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "arrow_down": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M12 5 V19" stroke="{color}" stroke-width="2.8" stroke-linecap="round"/>
          <path d="M6.5 13.5 L12 19 L17.5 13.5" stroke="{color}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "rotate_ccw": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4.5 5 V10 H9.5" stroke="{color}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M5 10 A7.8 7.8 0 1 1 5.8 15.8" stroke="{color}" stroke-width="2.6" stroke-linecap="round"/>
        </svg>
    """,
    "rotate_cw": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M19.5 5 V10 H14.5" stroke="{color}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M19 10 A7.8 7.8 0 1 0 18.2 15.8" stroke="{color}" stroke-width="2.6" stroke-linecap="round"/>
        </svg>
    """,
    "bookmark": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M6 4.5 C6 3.7 6.7 3 7.5 3 H16.5 C17.3 3 18 3.7 18 4.5 V20.5 L12 16.2 L6 20.5 Z"
                fill="{color}" fill-opacity="0.10"
                stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        </svg>
    """,
}

ALL_ICON_NAMES: tuple[str, ...] = tuple(_SVG_TEMPLATES.keys())


def _render_svg_pixmap(svg_str: str, size: int) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    return pix


def make_svg_icon(
    name: str,
    normal_color: str = "#1e293b",
    active_color: str = "#1d4ed8",
    size: int = 48,
) -> QIcon:
    """Create a crisp HiDPI QIcon from a named minimalist vector SVG."""
    template = _SVG_TEMPLATES.get(name)
    if template is None:
        return QIcon()

    icon = QIcon()
    normal_pix = _render_svg_pixmap(template.format(color=normal_color), size)
    active_pix = _render_svg_pixmap(template.format(color=active_color), size)
    icon.addPixmap(normal_pix, QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(active_pix, QIcon.Mode.Normal, QIcon.State.On)
    icon.addPixmap(active_pix, QIcon.Mode.Active, QIcon.State.On)
    return icon
