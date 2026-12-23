"""Crisp minimalist SVG vector icons for toolbars and lateral tool buttons."""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_SVG_TEMPLATES: dict[str, str] = {
    "select": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M5 3.5 L18.5 11.8 L12.2 13.4 L9.2 19.8 Z"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.55" stroke-linejoin="round"/>
        </svg>
    """,
    "text": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M5 6.8 V4.8 H19 V6.8" stroke="{color}" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M12 4.8 V19.2" stroke="{color}" stroke-width="1.6" stroke-linecap="round"/>
          <path d="M8.5 19.2 H15.5" stroke="{color}" stroke-width="1.55" stroke-linecap="round"/>
        </svg>
    """,
    "check": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4.8 12.6 L9.6 17.4 L19.2 6.8"
                stroke="{color}" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "cross": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M6 6 L18 18 M18 6 L6 18"
                stroke="{color}" stroke-width="1.6" stroke-linecap="round"/>
        </svg>
    """,
    "highlight": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4.2 19.5 H19.8" stroke="{color}" stroke-width="1.65" stroke-linecap="round"/>
          <path d="M14.5 4.2 L19.8 9.5 L10.6 18.7 L6.2 19.2 L5.3 15.0 Z"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.55" stroke-linejoin="round"/>
          <path d="M12.3 6.4 L17.6 11.7" stroke="{color}" stroke-width="1.45"/>
        </svg>
    """,
    "underline": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M7.2 4.8 V11.5 C7.2 14.2 9.3 16.4 12 16.4 C14.7 16.4 16.8 14.2 16.8 11.5 V4.8"
                stroke="{color}" stroke-width="1.55" stroke-linecap="round"/>
          <path d="M4.8 19.8 H19.2" stroke="{color}" stroke-width="1.6" stroke-linecap="round"/>
        </svg>
    """,
    "sign": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M13.5 3.6 L20.4 10.5 L11.5 16.2 L5.6 18.4 L7.8 12.5 Z"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.55" stroke-linejoin="round"/>
          <path d="M5.6 18.4 L11.2 12.8" stroke="{color}" stroke-width="1.45" stroke-linecap="round"/>
          <circle cx="12.2" cy="11.8" r="1.15" fill="{color}"/>
          <path d="M4.2 20.5 C7.5 19.3, 10.5 21.2, 14 20.0 C16 19.3, 18 20.5, 20.2 19.8"
                stroke="{color}" stroke-width="1.5" stroke-linecap="round"/>
        </svg>
    """,
    "undo": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M9 14 L4.2 9.2 L9 4.4" stroke="{color}" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M4.2 9.2 H14.5 C17.6 9.2 19.8 11.4 19.8 14.5 C19.8 17.6 17.6 19.8 14.5 19.8 H11"
                stroke="{color}" stroke-width="1.55" stroke-linecap="round"/>
        </svg>
    """,
    "redo": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M15 14 L19.8 9.2 L15 4.4" stroke="{color}" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M19.8 9.2 H9.5 C6.4 9.2 4.2 11.4 4.2 14.5 C4.2 17.6 6.4 19.8 9.5 19.8 H13"
                stroke="{color}" stroke-width="1.55" stroke-linecap="round"/>
        </svg>
    """,
    "open": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M3.2 7.5 C3.2 6.4 4.1 5.6 5.2 5.6 H9.5 L11.5 7.8 H18.8 C19.9 7.8 20.8 8.7 20.8 9.8 V17.4 C20.8 18.5 19.9 19.4 18.8 19.4 H5.2 C4.1 19.4 3.2 18.5 3.2 17.4 Z"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.5" stroke-linejoin="round"/>
        </svg>
    """,
    "save": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M5 4.2 H16.4 L19.8 7.6 V18.8 C19.8 19.4 19.4 19.8 18.8 19.8 H5 C4.4 19.8 4 19.4 4 18.8 V5.2 C4 4.6 4.4 4.2 5 4.2 Z"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.5" stroke-linejoin="round"/>
          <path d="M8 4.2 V9 H14.8 V4.2" stroke="{color}" stroke-width="1.4" stroke-linejoin="round"/>
          <rect x="7.5" y="13" width="8.8" height="6.8" rx="0.8" stroke="{color}" stroke-width="1.4"/>
        </svg>
    """,
    "present": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3.2" y="4.2" width="17.6" height="12.2" rx="1.8"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.5"/>
          <path d="M10.4 8.0 L15.0 10.3 L10.4 12.6 Z" fill="{color}"/>
          <path d="M12 16.4 V19.8 M8.6 19.8 H15.4" stroke="{color}" stroke-width="1.5" stroke-linecap="round"/>
        </svg>
    """,
    "reader": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4.2 9 V5.2 C4.2 4.6 4.6 4.2 5.2 4.2 H9 M15 4.2 H18.8 C19.4 4.2 19.8 4.6 19.8 5.2 V9 M19.8 15 V18.8 C19.8 19.4 19.4 19.8 18.8 19.8 H15 M9 19.8 H5.2 C4.6 19.8 4.2 19.4 4.2 18.8 V15"
                stroke="{color}" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "moon": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M20.3 14.5 A8.3 8.3 0 1 1 9.5 3.7 A6.6 6.6 0 0 0 20.3 14.5 Z"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.5" stroke-linejoin="round"/>
        </svg>
    """,
    "sun": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <circle cx="12" cy="12" r="4.1"
                  fill="{color}" fill-opacity="0.08"
                  stroke="{color}" stroke-width="1.5"/>
          <path d="M12 2.8 V5.1 M12 18.9 V21.2 M2.8 12 H5.1 M18.9 12 H21.2
                   M5.5 5.5 L7.2 7.2 M16.8 16.8 L18.5 18.5
                   M18.5 5.5 L16.8 7.2 M7.2 16.8 L5.5 18.5"
                stroke="{color}" stroke-width="1.5" stroke-linecap="round"/>
        </svg>
    """,
    "comment": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4.2 5.6 C4.2 4.5 5.1 3.6 6.2 3.6 H17.8 C18.9 3.6 19.8 4.5 19.8 5.6 V14.4 C19.8 15.5 18.9 16.4 17.8 16.4 H10 L5.6 20.2 V16.4 H6.2 C5.1 16.4 4.2 15.5 4.2 14.4 Z"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.55" stroke-linejoin="round"/>
          <path d="M8.2 8.6 H15.8 M8.2 12 H13.2" stroke="{color}" stroke-width="1.45" stroke-linecap="round"/>
        </svg>
    """,
    "shape": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3.8" y="4.8" width="10.6" height="9.6" rx="1.2"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.55"/>
          <circle cx="15.4" cy="14.4" r="4.8"
                  fill="{color}" fill-opacity="0.08"
                  stroke="{color}" stroke-width="1.55"/>
        </svg>
    """,
    "search": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <circle cx="10.5" cy="10.5" r="6.0"
                  fill="{color}" fill-opacity="0.06"
                  stroke="{color}" stroke-width="1.5"/>
          <path d="M15.1 15.1 L19.8 19.8" stroke="{color}" stroke-width="1.6" stroke-linecap="round"/>
        </svg>
    """,
    "rotate": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M19.8 4.8 V9.5 H15.1" stroke="{color}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M19.3 9.5 A7.8 7.8 0 1 0 19.6 13.9" stroke="{color}" stroke-width="1.5" stroke-linecap="round"/>
        </svg>
    """,
    "print": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M7.2 8 V4.6 H16.8 V8" stroke="{color}" stroke-width="1.5" stroke-linejoin="round"/>
          <rect x="4.2" y="8" width="15.6" height="7.8" rx="1.6"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.5"/>
          <rect x="7.2" y="13.4" width="9.6" height="6.2" rx="0.8" fill="none" stroke="{color}" stroke-width="1.5"/>
        </svg>
    """,
    "pages": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3.8" y="4.2" width="16.4" height="15.6" rx="1.8"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.5"/>
          <path d="M9.5 4.2 V19.8" stroke="{color}" stroke-width="1.5"/>
          <path d="M5.7 8 H7.8 M5.7 12 H7.8 M5.7 16 H7.8" stroke="{color}" stroke-width="1.45" stroke-linecap="round"/>
        </svg>
    """,
    "strikeout": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M16.2 7.5 C16.2 5.7 14.3 4.6 12 4.6 C9.5 4.6 7.9 5.7 7.9 7.3 C7.9 8.8 9.1 9.6 11.4 10.2"
                stroke="{color}" stroke-width="1.55" stroke-linecap="round"/>
          <path d="M7.6 16.5 C7.6 18.3 9.6 19.4 12.2 19.4 C14.7 19.4 16.4 18.2 16.4 16.5 C16.4 15.1 15.3 14.3 13.4 13.7"
                stroke="{color}" stroke-width="1.55" stroke-linecap="round"/>
          <path d="M4.2 12 H19.8" stroke="{color}" stroke-width="1.6" stroke-linecap="round"/>
        </svg>
    """,
    "ink": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M3.8 17.3 C6.6 10.6, 9.8 10.6, 11.8 15.1 C13.8 19.6, 16.8 18.3, 20.2 7.4"
                stroke="{color}" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "image": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3.8" y="4.8" width="16.4" height="14.4" rx="1.8"
                fill="{color}" fill-opacity="0.08"
                stroke="{color}" stroke-width="1.55"/>
          <circle cx="8.8" cy="9.5" r="1.7" fill="{color}"/>
          <path d="M4.8 17.3 L9.5 12.5 L13.4 15.9 L16.1 13.3 L19.2 17.3"
                stroke="{color}" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "fit_page": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="6.2" y="3.8" width="11.6" height="16.4" rx="1.5"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.5"/>
          <path d="M12 6.8 V17.2 M9.6 9.1 L12 6.8 L14.4 9.1 M9.6 14.9 L12 17.2 L14.4 14.9"
                stroke="{color}" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "two_page": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <rect x="3.2" y="4.8" width="7.8" height="14.4" rx="1.2"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.5"/>
          <rect x="13" y="4.8" width="7.8" height="14.4" rx="1.2"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.5"/>
        </svg>
    """,
    "properties": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <circle cx="12" cy="12" r="8.2"
                  fill="{color}" fill-opacity="0.06"
                  stroke="{color}" stroke-width="1.5"/>
          <path d="M12 11 V16" stroke="{color}" stroke-width="1.6" stroke-linecap="round"/>
          <circle cx="12" cy="7.9" r="1.05" fill="{color}"/>
        </svg>
    """,
    "arrow_up": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M12 18.8 V5.2" stroke="{color}" stroke-width="1.65" stroke-linecap="round"/>
          <path d="M6.8 10.4 L12 5.2 L17.2 10.4" stroke="{color}" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "arrow_down": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M12 5.2 V18.8" stroke="{color}" stroke-width="1.65" stroke-linecap="round"/>
          <path d="M6.8 13.6 L12 18.8 L17.2 13.6" stroke="{color}" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
    "rotate_ccw": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M4.8 5.2 V9.8 H9.4" stroke="{color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M5.2 9.8 A7.6 7.6 0 1 1 6.0 15.6" stroke="{color}" stroke-width="1.6" stroke-linecap="round"/>
        </svg>
    """,
    "rotate_cw": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M19.2 5.2 V9.8 H14.6" stroke="{color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M18.8 9.8 A7.6 7.6 0 1 0 18.0 15.6" stroke="{color}" stroke-width="1.6" stroke-linecap="round"/>
        </svg>
    """,
    "bookmark": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M6.2 4.6 C6.2 3.8 6.8 3.2 7.6 3.2 H16.4 C17.2 3.2 17.8 3.8 17.8 4.6 V20.2 L12 16.0 L6.2 20.2 Z"
                fill="{color}" fill-opacity="0.06"
                stroke="{color}" stroke-width="1.5" stroke-linejoin="round"/>
        </svg>
    """,
    "chevron_down": """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none">
          <path d="M4.2 6.2 L8 10.0 L11.8 6.2"
                stroke="{color}" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
    """,
}

ALL_ICON_NAMES: tuple[str, ...] = tuple(_SVG_TEMPLATES.keys())
_CHEVRON_CACHE: dict[str, str] = {}


def _render_svg_pixmap(svg_str: str, size: int) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    return pix


def chevron_icon_path(color_hex: str = "#64748b", size: int = 16) -> str:
    """Render and cache a crisp minimalist chevron-down PNG for Qt QSS ::menu-arrow."""
    key = f"{color_hex.lower()}_{size}"
    cached = _CHEVRON_CACHE.get(key)
    if cached and Path(cached).is_file():
        return cached.replace("\\", "/")
    safe = color_hex.lstrip("#").lower()
    out_path = Path(tempfile.gettempdir()) / f"curlpdf_chev_{safe}_{size}.png"
    svg = _SVG_TEMPLATES["chevron_down"].format(color=color_hex)
    pix = _render_svg_pixmap(svg, size)
    pix.save(str(out_path), "PNG")
    path_str = str(out_path).replace("\\", "/")
    _CHEVRON_CACHE[key] = path_str
    return path_str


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
