"""Adaptive vector PDF signature stamp generator with multiple visual styles."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
from typing import Sequence

from PIL import Image
import pymupdf
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .fonts import (
    get_baroque_font_candidates,
    get_calligraphy_font_candidates,
    get_calligraphy_meta_font_candidates,
    get_reportlab_font_candidates,
)

STYLE_PRESETS: dict[str, str] = {
    "classic": "Classic (Adobe-style)",
    "classic_times": "Classic Times (Times New Roman)",
    "calligraphy": "Calligraphic Ink Pen",
    "minimal": "Minimal (Transparent)",
    "official": "Official Seal",
    "banner": "Modern Banner",
    "signature_focus": "Signature Focus",
}

FONT_FAMILIES: dict[str, str] = {
    "sans": "Sans-Serif",
    "times": "Times New Roman",
    "serif": "Serif",
    "calligraphy": "Chancery Ink (Z003)",
    "calligraphy_brush": "Brush Script (Lobster Two)",
    "calligraphy_baroque": "Baroque Flourish (Fleur De Leah)",
    "mono": "Monospace",
}

STYLE_ALLOWED_FONTS: dict[str, tuple[str, ...]] = {
    "classic": ("sans", "times", "serif", "mono"),
    "classic_times": ("times",),
    "calligraphy": ("calligraphy", "calligraphy_brush", "calligraphy_baroque"),
    "minimal": ("sans", "times", "serif", "mono"),
    "official": ("sans", "times", "serif", "mono"),
    "banner": ("sans", "times", "serif", "mono"),
    "signature_focus": ("sans", "times", "serif", "mono"),
}

ACCENT_COLORS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "navy": ("Navy Blue", (0.14, 0.27, 0.50)),
    "slate": ("Slate Gray", (0.28, 0.36, 0.45)),
    "emerald": ("Emerald Green", (0.09, 0.42, 0.30)),
    "burgundy": ("Burgundy", (0.50, 0.14, 0.22)),
    "charcoal": ("Charcoal Black", (0.15, 0.17, 0.20)),
}

_FONT_CANDIDATES: dict[
    str, tuple[tuple[str, str, str, str, str, str], ...]
] = get_reportlab_font_candidates()

_FONT_FALLBACKS: dict[str, tuple[str, str, str]] = {
    "sans": ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique"),
    "times": ("Times-Roman", "Times-Bold", "Times-Italic"),
    "serif": ("Times-Roman", "Times-Bold", "Times-Italic"),
    "calligraphy": ("Times-Italic", "Times-BoldItalic", "Times-Italic"),
    "calligraphy_brush": ("Times-Italic", "Times-BoldItalic", "Times-Italic"),
    "calligraphy_baroque": ("Times-Italic", "Times-BoldItalic", "Times-Italic"),
    "mono": ("Courier", "Courier-Bold", "Courier-Oblique"),
}

_CALLIGRAPHY_FONT_CANDIDATES: tuple[str, ...] = get_calligraphy_font_candidates(brush=False)

_CALLIGRAPHY_BRUSH_FONT_CANDIDATES: tuple[str, ...] = get_calligraphy_font_candidates(brush=True)

_CALLIGRAPHY_BAROQUE_FONT_CANDIDATES: tuple[str, ...] = get_baroque_font_candidates()

_CALLIGRAPHY_META_FONT_CANDIDATES: tuple[str, ...] = get_calligraphy_meta_font_candidates()

_NAME_PARTICLES = frozenset(
    {"de", "del", "la", "las", "los", "y", "e", "da", "do", "dos", "das", "van", "von"}
)
_ID_UPPER_TOKENS = frozenset({"dni", "nie", "nif", "cif", "id", "idces", "pas"})


def _format_calligraphy_name(name: str) -> str:
    """Format name in natural Title Case while keeping ID codes/numbers UPPERCASE."""
    tokens = name.split()
    out: list[str] = []
    for idx, tok in enumerate(tokens):
        stripped = tok.strip("()[].,;:")
        if any(ch.isdigit() for ch in tok) or stripped.lower() in _ID_UPPER_TOKENS:
            out.append(tok.upper())
            continue
        low = stripped.lower()
        if idx > 0 and low in _NAME_PARTICLES:
            out.append(tok.lower())
            continue
        lead_len = len(tok) - len(tok.lstrip("([\"'"))
        prefix = tok[:lead_len]
        core = tok[lead_len:]
        parts = [
            (p[0].upper() + p[1:].lower()) if p else p for p in core.split("-")
        ]
        out.append(prefix + "-".join(parts))
    return " ".join(out)


def _split_calligraphy_name_and_id(name: str) -> tuple[str, str]:
    """Split a formatted signer string into (person_name, id_suffix) so IDs never use script glyphs."""
    formatted = _format_calligraphy_name(name).strip()
    if not formatted:
        return "", ""

    id_part = ""
    rest = formatted

    # 1. Trailing parenthesized group containing digits, e.g. "María García (DNI 12345678Z)"
    m_paren = re.match(r"^(.*?)\s*\(([^()]*\d[^()]*)\)\s*$", rest)
    if m_paren:
        rest = m_paren.group(1).strip(" -–—/,")
        id_part = m_paren.group(2).strip()
    else:
        # 2. Separator before ID containing digits, e.g. "Sánchez Fuster Luis - 12345678Z"
        m_sep = re.match(r"^(.*?)\s+[-–—/]\s+(.*\d.*)$", rest)
        if m_sep and m_sep.group(1).strip():
            rest = m_sep.group(1).strip(" -–—/,")
            id_part = m_sep.group(2).strip()
        else:
            # 3. Trailing ID tokens (optional label prefix like DNI/NIF/IDCES + token with digits)
            tokens = rest.split()
            split_idx = len(tokens)
            for idx in range(len(tokens) - 1, -1, -1):
                tok = tokens[idx]
                stripped = tok.strip("()[].,;:")
                if any(ch.isdigit() for ch in tok):
                    split_idx = idx
                    while split_idx > 0 and tokens[split_idx - 1].strip("()[].,;:").lower() in _ID_UPPER_TOKENS:
                        split_idx -= 1
                else:
                    break
            if split_idx < len(tokens):
                rest = " ".join(tokens[:split_idx]).strip(" -–—/,")
                id_part = " ".join(tokens[split_idx:]).strip()

    return rest, id_part

_REGISTERED_FAMILIES: dict[str, tuple[str, str, str]] = {}


@dataclass(frozen=True)
class StampConfig:
    """Visual options and text content for a PDF signature stamp."""

    signer_name: str
    date_str: str
    reason: str = ""
    location: str = ""
    image_path: str | None = None
    show_date: bool = True
    show_reason: bool = True
    show_location: bool = True
    show_border: bool = True
    border_color: tuple[float, float, float] = (0.14, 0.27, 0.50)
    style: str = "classic"
    font_family: str = "sans"
    accent_color: tuple[float, float, float] | None = None


def register_font_family(family: str = "sans") -> tuple[str, str, str]:
    """Register Unicode TrueType fonts for a family and return (regular, bold, italic)."""
    key = family if family in _FONT_CANDIDATES else "sans"
    if key in _REGISTERED_FAMILIES:
        return _REGISTERED_FAMILIES[key]

    chosen = _FONT_FALLBACKS[key]
    for reg_p, bold_p, ital_p, reg_n, bold_n, ital_n in _FONT_CANDIDATES[key]:
        if Path(reg_p).is_file() and Path(bold_p).is_file():
            try:
                pdfmetrics.registerFont(TTFont(reg_n, reg_p))
                pdfmetrics.registerFont(TTFont(bold_n, bold_p))
                if Path(ital_p).is_file():
                    pdfmetrics.registerFont(TTFont(ital_n, ital_p))
                    chosen = (reg_n, bold_n, ital_n)
                else:
                    chosen = (reg_n, bold_n, reg_n)
                break
            except Exception:
                continue

    _REGISTERED_FAMILIES[key] = chosen
    return chosen


def register_unicode_fonts() -> tuple[str, str]:
    """Backward-compatible helper returning (regular, bold) sans-serif fonts."""
    reg, bold, _ = register_font_family("sans")
    return reg, bold


def _wrap_text(text: str, font_name: str, font_size: float, max_width: float) -> list[str]:
    """Word-wrap text to fit within max_width, breaking long tokens if needed."""
    if max_width <= 2 or not text:
        return [text] if text else []

    words = text.split()
    if not words:
        return []

    lines: list[str] = []
    current = ""

    for word in words:
        candidate = word if not current else f"{current} {word}"
        if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width:
            current = candidate
            continue

        if current:
            lines.append(current)
            current = ""

        if pdfmetrics.stringWidth(word, font_name, font_size) <= max_width:
            current = word
        else:
            chunk = ""
            for ch in word:
                test_chunk = chunk + ch
                if pdfmetrics.stringWidth(test_chunk, font_name, font_size) <= max_width:
                    chunk = test_chunk
                else:
                    if chunk:
                        lines.append(chunk)
                    chunk = ch
            current = chunk

    if current:
        lines.append(current)
    return lines


def _layout_entries(
    entries: Sequence[tuple[str, str]],
    max_width: float,
    font_size: float,
    line_factor: float = 1.24,
) -> tuple[list[tuple[str, str]], float]:
    """Wrap (text, font_name) entries and return (wrapped_lines, total_height)."""
    wrapped: list[tuple[str, str]] = []
    for text, font_name in entries:
        for line in _wrap_text(text, font_name, font_size, max_width):
            wrapped.append((line, font_name))
    line_height = font_size * line_factor
    total_height = len(wrapped) * line_height
    return wrapped, total_height


def _fit_entries(
    entries: Sequence[tuple[str, str]],
    max_width: float,
    max_height: float,
    min_size: float = 4.5,
    max_size: float = 18.0,
    line_factor: float = 1.24,
) -> tuple[float, list[tuple[str, str]], float] | None:
    """Binary-search the largest font size that fits entries inside (max_width, max_height)."""
    if max_width <= 4 or max_height <= 4 or not entries:
        return None

    low = min_size
    high = max_size

    lines_min, h_min = _layout_entries(entries, max_width, low, line_factor)
    if h_min > max_height:
        return None

    best_size = low
    best_lines = lines_min
    best_height = h_min

    for _ in range(16):
        mid = (low + high) / 2.0
        lines, total_h = _layout_entries(entries, max_width, mid, line_factor)
        if total_h <= max_height:
            best_size = mid
            best_lines = lines
            best_height = total_h
            low = mid
        else:
            high = mid

    return best_size, best_lines, best_height


def _fit_with_drop(
    prioritized_entries: Sequence[tuple[str, str]],
    max_width: float,
    max_height: float,
    min_size: float = 4.5,
    max_size: float = 14.0,
    min_keep: int = 1,
) -> tuple[float, list[tuple[str, str]], float]:
    """Fit entries into box, dropping trailing lower-priority entries if needed."""
    count = len(prioritized_entries)
    while count >= min_keep:
        result = _fit_entries(
            prioritized_entries[:count],
            max_width=max_width,
            max_height=max_height,
            min_size=min_size,
            max_size=max_size,
        )
        if result is not None:
            return result
        count -= 1

    first_only = prioritized_entries[:1]
    result = _fit_entries(
        first_only,
        max_width=max_width,
        max_height=max_height,
        min_size=3.0,
        max_size=min_size,
    )
    if result is not None:
        return result
    lines, total_h = _layout_entries(first_only, max_width, 3.0)
    return 3.0, lines, total_h


def _draw_centered_lines(
    c: Canvas,
    lines: Sequence[tuple[str, str]],
    font_size: float,
    x: float,
    y_bottom: float,
    box_width: float,
    box_height: float,
    color: tuple[float, float, float],
    align: str = "left",
    line_factor: float = 1.24,
) -> None:
    """Draw wrapped lines vertically centered inside the given rectangle."""
    if not lines:
        return
    line_h = font_size * line_factor
    total_h = len(lines) * line_h
    start_top = y_bottom + (box_height + total_h) / 2.0
    baseline = start_top - font_size * 0.92

    c.setFillColorRGB(*color)
    for text, font_name in lines:
        c.setFont(font_name, font_size)
        if align == "center":
            c.drawCentredString(x + box_width / 2.0, baseline, text)
        else:
            c.drawString(x, baseline, text)
        baseline -= line_h


def _load_image_reader(image_path: str) -> tuple[ImageReader, float, float] | None:
    """Load an optional PNG/JPG signature image into memory with aspect dimensions."""
    path = Path(image_path)
    if not path.is_file():
        return None
    try:
        with Image.open(path) as img:
            rgba = img.convert("RGBA")
            buf = BytesIO()
            rgba.save(buf, format="PNG")
            buf.seek(0)
            w, h = rgba.size
            return ImageReader(buf), float(w), float(h)
    except Exception:
        return None


def _draw_fitted_image(
    c: Canvas,
    reader: ImageReader,
    img_w: float,
    img_h: float,
    x: float,
    y: float,
    box_w: float,
    box_h: float,
) -> None:
    """Draw an image centered and scaled to fit inside (x, y, box_w, box_h)."""
    if img_w <= 0 or img_h <= 0 or box_w <= 2 or box_h <= 2:
        return
    scale = min(box_w / img_w, box_h / img_h)
    draw_w = img_w * scale
    draw_h = img_h * scale
    draw_x = x + (box_w - draw_w) / 2.0
    draw_y = y + (box_h - draw_h) / 2.0
    c.drawImage(reader, draw_x, draw_y, width=draw_w, height=draw_h, mask="auto")


def _draw_seal_emblem(
    c: Canvas,
    cx: float,
    cy: float,
    radius: float,
    accent: tuple[float, float, float],
) -> None:
    """Draw a crisp vector verified-seal emblem centered at (cx, cy)."""
    if radius < 4.0:
        return
    c.saveState()
    # Soft tinted disc
    r, g, b = accent
    c.setFillColorRGB(
        min(1.0, r + (1.0 - r) * 0.88),
        min(1.0, g + (1.0 - g) * 0.88),
        min(1.0, b + (1.0 - b) * 0.88),
    )
    c.setStrokeColorRGB(r, g, b)
    c.setLineWidth(max(0.8, radius * 0.11))
    c.circle(cx, cy, radius, stroke=1, fill=1)

    # Inner dashed/thin ring
    c.setLineWidth(max(0.45, radius * 0.045))
    c.setDash(max(1.5, radius * 0.18), max(1.0, radius * 0.12))
    c.circle(cx, cy, radius * 0.78, stroke=1, fill=0)
    c.setDash()

    # Checkmark
    c.setLineCap(1)
    c.setLineJoin(1)
    c.setLineWidth(max(1.0, radius * 0.16))
    p = c.beginPath()
    p.moveTo(cx - radius * 0.36, cy - radius * 0.02)
    p.lineTo(cx - radius * 0.08, cy - radius * 0.30)
    p.lineTo(cx + radius * 0.40, cy + radius * 0.28)
    c.drawPath(p, stroke=1, fill=0)
    c.restoreState()


def _build_metadata_entries(
    config: StampConfig,
    font_reg: str,
    font_bold: str,
    include_signed_by_label: bool = True,
) -> list[tuple[str, str]]:
    """Build prioritized list of (line_text, font_name) metadata lines."""
    entries: list[tuple[str, str]] = []
    signer = config.signer_name.strip() or "Digital Signature"
    if include_signed_by_label:
        entries.append((f"Digitally signed by {signer}", font_bold))
    else:
        entries.append((signer, font_bold))

    if config.show_date and config.date_str.strip():
        entries.append((f"Date: {config.date_str.strip()}", font_reg))
    if config.show_reason and config.reason.strip():
        entries.append((f"Reason: {config.reason.strip()}", font_reg))
    if config.show_location and config.location.strip():
        entries.append((f"Location: {config.location.strip()}", font_reg))
    return entries


def _render_standard_two_part(
    c: Canvas,
    inner_x: float,
    inner_y: float,
    inner_w: float,
    inner_h: float,
    config: StampConfig,
    font_reg: str,
    font_bold: str,
    accent: tuple[float, float, float],
    img_data: tuple[ImageReader, float, float] | None,
    eyebrow: str | None = "DIGITALLY SIGNED",
    show_divider: bool = True,
) -> None:
    """Shared adaptive 2-column / stacked / compact layout used by Classic & Minimal."""
    text_dark = (0.10, 0.14, 0.20)
    text_muted = (0.25, 0.31, 0.39)
    aspect = inner_w / max(inner_h, 1.0)

    if inner_h < 28.0 or inner_w < 92.0:
        if img_data is not None and inner_w >= 65.0:
            img_reader, iw, ih = img_data
            left_w = inner_w * 0.36
            gap = 4.0
            _draw_fitted_image(c, img_reader, iw, ih, inner_x, inner_y, left_w, inner_h)
            right_x = inner_x + left_w + gap
            right_w = max(8.0, inner_w - left_w - gap)
            entries = _build_metadata_entries(
                config, font_reg, font_bold, include_signed_by_label=False
            )
            size, lines, _ = _fit_with_drop(
                entries, right_w, inner_h, min_size=4.2, max_size=10.5
            )
            _draw_centered_lines(
                c, lines, size, right_x, inner_y, right_w, inner_h, text_dark
            )
        else:
            entries = _build_metadata_entries(
                config, font_reg, font_bold, include_signed_by_label=False
            )
            size, lines, _ = _fit_with_drop(
                entries, inner_w, inner_h, min_size=4.2, max_size=11.0
            )
            _draw_centered_lines(
                c, lines, size, inner_x, inner_y, inner_w, inner_h, text_dark
            )
        return

    if aspect >= 1.65 and inner_w >= 106.0:
        left_w = inner_w * 0.43
        gap = max(5.0, min(10.0, inner_w * 0.04))
        div_x = inner_x + left_w + gap / 2.0
        right_x = inner_x + left_w + gap
        right_w = max(12.0, inner_w - left_w - gap)

        if show_divider:
            c.saveState()
            c.setStrokeColorRGB(0.76, 0.81, 0.88)
            c.setLineWidth(0.6)
            c.line(div_x, inner_y + 2.0, div_x, inner_y + inner_h - 2.0)
            c.restoreState()

        if img_data is not None:
            img_reader, iw, ih = img_data
            _draw_fitted_image(c, img_reader, iw, ih, inner_x, inner_y, left_w, inner_h)
        else:
            signer = config.signer_name.strip() or "Digital Signature"
            tag_h = 0.0
            if eyebrow and inner_h >= 38.0:
                tag_size = max(4.8, min(6.5, inner_h * 0.11))
                tag_h = tag_size * 1.4
                c.saveState()
                c.setFillColorRGB(*accent)
                c.setFont(font_bold, tag_size)
                c.drawString(inner_x, inner_y + inner_h - tag_size, eyebrow)
                c.restoreState()

            name_h = max(8.0, inner_h - tag_h)
            name_fit = _fit_entries(
                [(signer, font_bold)],
                max_width=left_w,
                max_height=name_h,
                min_size=5.0,
                max_size=20.0,
                line_factor=1.16,
            )
            if name_fit is not None:
                n_size, n_lines, _ = name_fit
            else:
                n_size, n_lines, _ = _fit_with_drop(
                    [(signer, font_bold)], left_w, name_h, min_size=3.5, max_size=12.0
                )
            _draw_centered_lines(
                c,
                n_lines,
                n_size,
                inner_x,
                inner_y,
                left_w,
                name_h,
                text_dark,
                align="left",
                line_factor=1.16,
            )

        meta_entries = _build_metadata_entries(
            config, font_reg, font_bold, include_signed_by_label=True
        )
        m_size, m_lines, _ = _fit_with_drop(
            meta_entries, right_w, inner_h, min_size=4.5, max_size=13.5
        )
        _draw_centered_lines(
            c, m_lines, m_size, right_x, inner_y, right_w, inner_h, text_muted
        )
    else:
        top_ratio = 0.45 if img_data is not None else 0.36
        gap = max(4.0, min(8.0, inner_h * 0.06))
        top_h = max(10.0, (inner_h - gap) * top_ratio)
        bot_h = max(10.0, inner_h - gap - top_h)
        top_y = inner_y + bot_h + gap
        div_y = inner_y + bot_h + gap / 2.0

        if show_divider:
            c.saveState()
            c.setStrokeColorRGB(0.76, 0.81, 0.88)
            c.setLineWidth(0.6)
            c.line(inner_x + 2.0, div_y, inner_x + inner_w - 2.0, div_y)
            c.restoreState()

        if img_data is not None:
            img_reader, iw, ih = img_data
            _draw_fitted_image(c, img_reader, iw, ih, inner_x, top_y, inner_w, top_h)
        else:
            signer = config.signer_name.strip() or "Digital Signature"
            n_size, n_lines, _ = _fit_with_drop(
                [(signer, font_bold)], inner_w, top_h, min_size=4.5, max_size=18.0
            )
            _draw_centered_lines(
                c,
                n_lines,
                n_size,
                inner_x,
                top_y,
                inner_w,
                top_h,
                text_dark,
                align="center",
            )

        meta_entries = _build_metadata_entries(
            config, font_reg, font_bold, include_signed_by_label=(img_data is not None)
        )
        m_size, m_lines, _ = _fit_with_drop(
            meta_entries, inner_w, bot_h, min_size=4.5, max_size=13.0
        )
        _draw_centered_lines(
            c, m_lines, m_size, inner_x, inner_y, inner_w, bot_h, text_muted
        )


def _render_official_seal(
    c: Canvas,
    w: float,
    h: float,
    config: StampConfig,
    font_reg: str,
    font_bold: str,
    accent: tuple[float, float, float],
    img_data: tuple[ImageReader, float, float] | None,
) -> None:
    """Formal double-bordered stamp with vector seal emblem."""
    c.saveState()
    c.setFillColorRGB(0.985, 0.988, 0.994)
    c.rect(0, 0, w, h, stroke=0, fill=1)
    if config.show_border:
        outer_lw = max(0.8, min(1.6, min(w, h) * 0.02))
        c.setStrokeColorRGB(*accent)
        c.setLineWidth(outer_lw)
        c.rect(outer_lw / 2.0, outer_lw / 2.0, w - outer_lw, h - outer_lw, stroke=1, fill=0)
        if min(w, h) >= 30.0:
            inset = outer_lw + 2.2
            c.setLineWidth(0.45)
            c.rect(inset, inset, max(1.0, w - 2 * inset), max(1.0, h - 2 * inset), stroke=1, fill=0)
    c.restoreState()

    pad = max(5.0, min(10.0, min(w, h) * 0.10))
    ix, iy = pad, pad
    iw = max(8.0, w - 2 * pad)
    ih = max(8.0, h - 2 * pad)

    text_dark = (0.10, 0.13, 0.18)
    entries = _build_metadata_entries(
        config, font_reg, font_bold, include_signed_by_label=True
    )

    if iw >= 95.0 and ih >= 26.0:
        seal_zone = min(ih * 0.82, iw * 0.28, 46.0)
        radius = seal_zone * 0.45
        cx = ix + seal_zone * 0.5
        cy = iy + ih * 0.5
        _draw_seal_emblem(c, cx, cy, radius, accent)

        gap = max(5.0, min(10.0, iw * 0.04))
        rx = ix + seal_zone + gap
        rw = max(12.0, iw - seal_zone - gap)

        if img_data is not None and ih >= 48.0:
            img_reader, img_w, img_h = img_data
            img_h_box = ih * 0.36
            _draw_fitted_image(c, img_reader, img_w, img_h, rx, iy + ih - img_h_box, rw, img_h_box)
            meta_h = max(10.0, ih - img_h_box - 3.0)
            size, lines, _ = _fit_with_drop(entries, rw, meta_h, min_size=4.2, max_size=12.5)
            _draw_centered_lines(c, lines, size, rx, iy, rw, meta_h, text_dark)
        else:
            size, lines, _ = _fit_with_drop(entries, rw, ih, min_size=4.2, max_size=13.5)
            _draw_centered_lines(c, lines, size, rx, iy, rw, ih, text_dark)
    else:
        size, lines, _ = _fit_with_drop(entries, iw, ih, min_size=3.8, max_size=11.5)
        _draw_centered_lines(c, lines, size, ix, iy, iw, ih, text_dark)


def _render_modern_banner(
    c: Canvas,
    w: float,
    h: float,
    config: StampConfig,
    font_reg: str,
    font_bold: str,
    accent: tuple[float, float, float],
    img_data: tuple[ImageReader, float, float] | None,
) -> None:
    """Crisp white card with a solid accent header bar."""
    radius = min(4.0, w * 0.05, h * 0.12)
    header_h = max(10.0, min(20.0, h * 0.28))

    c.saveState()
    c.setFillColorRGB(1.0, 1.0, 1.0)
    c.roundRect(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0), radius, stroke=0, fill=1)

    # Solid accent header band along top
    c.setFillColorRGB(*accent)
    c.rect(0.5, h - header_h, max(1.0, w - 1.0), header_h - 0.5, stroke=0, fill=1)

    # Header text
    hdr_font_size = max(4.5, min(9.5, header_h * 0.56))
    c.setFillColorRGB(1.0, 1.0, 1.0)
    c.setFont(font_bold, hdr_font_size)
    hdr_text = "DIGITALLY SIGNED" if w >= 90.0 else "SIGNED"
    c.drawString(max(4.0, min(8.0, w * 0.05)), h - header_h + (header_h - hdr_font_size * 0.72) / 2.0, hdr_text)

    if config.show_border:
        c.setStrokeColorRGB(*accent)
        c.setLineWidth(max(0.7, min(1.2, min(w, h) * 0.015)))
        c.rect(0.6, 0.6, max(1.0, w - 1.2), max(1.0, h - 1.2), stroke=1, fill=0)
    c.restoreState()

    pad = max(3.5, min(8.0, min(w, h) * 0.06))
    ix = pad
    iy = pad
    iw = max(8.0, w - 2 * pad)
    ih = max(8.0, h - header_h - 2 * pad)

    _render_standard_two_part(
        c,
        ix,
        iy,
        iw,
        ih,
        config,
        font_reg,
        font_bold,
        accent,
        img_data,
        eyebrow=None,
        show_divider=True,
    )


def _render_signature_focus(
    c: Canvas,
    w: float,
    h: float,
    config: StampConfig,
    font_reg: str,
    font_bold: str,
    font_italic: str,
    accent: tuple[float, float, float],
    img_data: tuple[ImageReader, float, float] | None,
) -> None:
    """Emphasizes the handwritten signature or large italic name with compact footer."""
    c.saveState()
    if config.show_border:
        c.setFillColorRGB(0.99, 0.99, 0.995)
        c.setStrokeColorRGB(*accent)
        c.setLineWidth(0.75)
        c.roundRect(0.6, 0.6, max(1.0, w - 1.2), max(1.0, h - 1.2), min(3.5, h * 0.1), stroke=1, fill=1)
    c.restoreState()

    pad = max(3.0, min(8.0, min(w, h) * 0.07))
    ix, iy = pad, pad
    iw = max(8.0, w - 2 * pad)
    ih = max(8.0, h - 2 * pad)

    # Top ~62% for signature image or big stylized signer name; bottom ~38% for footer
    gap = max(2.5, min(6.0, ih * 0.05))
    top_h = max(8.0, (ih - gap) * 0.60)
    bot_h = max(8.0, ih - gap - top_h)
    top_y = iy + bot_h + gap

    if img_data is not None:
        img_reader, img_w, img_h = img_data
        _draw_fitted_image(c, img_reader, img_w, img_h, ix, top_y, iw, top_h)
    else:
        signer = config.signer_name.strip() or "Digital Signature"
        s_size, s_lines, _ = _fit_with_drop(
            [(signer, font_italic)], iw, top_h, min_size=5.0, max_size=26.0
        )
        _draw_centered_lines(
            c, s_lines, s_size, ix, top_y, iw, top_h, accent, align="center", line_factor=1.15
        )

    # Thin signature baseline
    c.saveState()
    c.setStrokeColorRGB(0.74, 0.78, 0.85)
    c.setLineWidth(0.55)
    line_y = iy + bot_h + gap * 0.45
    c.line(ix + iw * 0.06, line_y, ix + iw * 0.94, line_y)
    c.restoreState()

    footer_entries = _build_metadata_entries(
        config, font_reg, font_bold, include_signed_by_label=False
    )
    f_size, f_lines, _ = _fit_with_drop(
        footer_entries, iw, bot_h, min_size=4.0, max_size=9.5
    )
    _draw_centered_lines(
        c, f_lines, f_size, ix, iy, iw, bot_h, (0.24, 0.29, 0.36), align="center", line_factor=1.18
    )


def _render_classic_times(
    c: Canvas,
    w: float,
    h: float,
    config: StampConfig,
    accent: tuple[float, float, float],
    img_data: tuple[ImageReader, float, float] | None,
) -> None:
    """Formal Times New Roman document stamp with crisp single border and horizontal rule."""
    font_reg, font_bold, font_italic = register_font_family("times")

    c.saveState()
    c.setFillColorRGB(1.0, 1.0, 1.0)
    c.rect(0, 0, w, h, stroke=0, fill=1)
    if config.show_border:
        lw = max(0.55, min(1.0, min(w, h) * 0.015))
        c.setStrokeColorRGB(*accent)
        c.setLineWidth(lw)
        c.rect(lw / 2.0, lw / 2.0, max(1.0, w - lw), max(1.0, h - lw), stroke=1, fill=0)
    c.restoreState()

    pad = max(3.5, min(9.0, min(w, h) * 0.08))
    ix, iy = pad, pad
    iw = max(8.0, w - 2 * pad)
    ih = max(8.0, h - 2 * pad)

    text_dark = (0.08, 0.09, 0.12)
    text_muted = (0.20, 0.22, 0.27)
    signer = config.signer_name.strip() or "Digital Signature"

    # Very compact boxes: single fitted block in Times New Roman
    if ih < 30.0 or iw < 95.0:
        entries = _build_metadata_entries(
            config, font_reg, font_bold, include_signed_by_label=False
        )
        size, lines, _ = _fit_with_drop(entries, iw, ih, min_size=4.2, max_size=11.0)
        _draw_centered_lines(c, lines, size, ix, iy, iw, ih, text_dark)
        return

    # Top header band (signature image or bold Times New Roman name), thin rule, formal metadata
    top_ratio = 0.40 if img_data is not None else 0.34
    gap = max(3.5, min(7.0, ih * 0.06))
    top_h = max(9.0, (ih - gap) * top_ratio)
    bot_h = max(9.0, ih - gap - top_h)
    top_y = iy + bot_h + gap
    rule_y = iy + bot_h + gap * 0.5

    if img_data is not None:
        img_reader, img_w, img_h = img_data
        _draw_fitted_image(c, img_reader, img_w, img_h, ix, top_y, iw, top_h)
    else:
        n_size, n_lines, _ = _fit_with_drop(
            [(signer, font_bold)], iw, top_h, min_size=4.5, max_size=18.0
        )
        _draw_centered_lines(
            c, n_lines, n_size, ix, top_y, iw, top_h, text_dark, align="left", line_factor=1.15
        )

    c.saveState()
    c.setStrokeColorRGB(*accent)
    c.setLineWidth(0.55)
    c.line(ix, rule_y, ix + iw, rule_y)
    c.restoreState()

    meta_entries: list[tuple[str, str]] = [
        (f"Digitally signed by {signer}", font_italic),
    ]
    if config.show_date and config.date_str.strip():
        meta_entries.append((f"Date: {config.date_str.strip()}", font_reg))
    if config.show_reason and config.reason.strip():
        meta_entries.append((f"Reason: {config.reason.strip()}", font_reg))
    if config.show_location and config.location.strip():
        meta_entries.append((f"Location: {config.location.strip()}", font_reg))

    m_size, m_lines, _ = _fit_with_drop(
        meta_entries, iw, bot_h, min_size=4.2, max_size=12.5
    )
    _draw_centered_lines(
        c, m_lines, m_size, ix, iy, iw, bot_h, text_muted, align="left", line_factor=1.20
    )


def _first_existing_path(candidates: Sequence[str]) -> str | None:
    for p in candidates:
        if Path(p).is_file():
            return p
    return None


def _wrap_pymupdf_text(
    text: str,
    font_obj: pymupdf.Font,
    size: float,
    max_w: float,
    char_widths_1pt: dict[str, float] | None = None,
) -> list[str]:
    if max_w <= 2 or not text:
        return [text] if text else []
    words = text.split()
    if not words:
        return []

    cw = char_widths_1pt if char_widths_1pt is not None else {}

    def _measure(s: str) -> float:
        total = 0.0
        for ch in s:
            w1 = cw.get(ch)
            if w1 is None:
                w1 = float(font_obj.text_length(ch, fontsize=1.0))
                cw[ch] = w1
            total += w1
        return total * size

    lines: list[str] = []
    cur = ""
    for word in words:
        cand = word if not cur else f"{cur} {word}"
        if _measure(cand) <= max_w:
            cur = cand
            continue
        if cur:
            lines.append(cur)
            cur = ""
        if _measure(word) <= max_w:
            cur = word
        else:
            chunk = ""
            for ch in word:
                if _measure(chunk + ch) <= max_w:
                    chunk += ch
                else:
                    if chunk:
                        lines.append(chunk)
                    chunk = ch
            cur = chunk
    if cur:
        lines.append(cur)
    return lines


def _fit_pymupdf_entries(
    entries: Sequence[str],
    font_obj: pymupdf.Font,
    max_w: float,
    max_h: float,
    min_size: float = 4.2,
    max_size: float = 34.0,
    line_factor: float = 1.18,
) -> tuple[float, list[str], float] | None:
    clean = [e.strip() for e in entries if e and e.strip()]
    if not clean or max_w <= 4 or max_h <= 4:
        return None

    char_widths_1pt: dict[str, float] = {}

    def _layout(sz: float) -> tuple[list[str], float]:
        out: list[str] = []
        for entry in clean:
            out.extend(
                _wrap_pymupdf_text(
                    entry, font_obj, sz, max_w, char_widths_1pt=char_widths_1pt
                )
            )
        return out, len(out) * sz * line_factor

    lines_min, h_min = _layout(min_size)
    if h_min > max_h:
        return None
    best_sz, best_lines, best_h = min_size, lines_min, h_min
    lo, hi = min_size, max_size
    for _ in range(16):
        mid = (lo + hi) / 2.0
        lines_m, h_m = _layout(mid)
        if lines_m and h_m <= max_h:
            best_sz, best_lines, best_h = mid, lines_m, h_m
            lo = mid
        else:
            hi = mid
    return best_sz, best_lines, best_h


def _draw_ink_flourish(
    page: pymupdf.Page,
    x0: float,
    x1: float,
    base_y: float,
    depth: float,
    color: tuple[float, float, float],
) -> None:
    """Draw a flowing calligraphic fountain-pen tail flourish under the signature."""
    span = x1 - x0
    if span < 12.0 or depth < 2.0:
        return
    shape = page.new_shape()
    # Main sweeping calligraphic stroke
    p0 = pymupdf.Point(x0, base_y + depth * 0.20)
    p1 = pymupdf.Point(x0 + span * 0.30, base_y + depth * 0.72)
    p2 = pymupdf.Point(x0 + span * 0.72, base_y - depth * 0.12)
    p3 = pymupdf.Point(x1, base_y + depth * 0.16)
    shape.draw_bezier(p0, p1, p2, p3)
    shape.finish(
        color=color,
        width=max(0.75, min(2.1, depth * 0.17)),
        lineCap=1,
        lineJoin=1,
    )
    shape.commit()

    # Delicate fine nib return tail
    if span >= 28.0 and depth >= 4.0:
        tail = page.new_shape()
        t0 = p3
        t1 = pymupdf.Point(x1 - span * 0.16, base_y + depth * 0.88)
        t2 = pymupdf.Point(x0 + span * 0.44, base_y + depth * 0.78)
        t3 = pymupdf.Point(x0 + span * 0.24, base_y + depth * 0.56)
        tail.draw_bezier(t0, t1, t2, t3)
        tail.finish(
            color=color,
            width=max(0.45, min(1.1, depth * 0.09)),
            lineCap=1,
            lineJoin=1,
        )
        tail.commit()


def _load_png_bytes(image_path: str | None) -> bytes | None:
    if not image_path:
        return None
    p = Path(image_path)
    if not p.is_file():
        return None
    try:
        with Image.open(p) as im:
            buf = BytesIO()
            im.convert("RGBA").save(buf, format="PNG")
            return buf.getvalue()
    except Exception:
        return None


def _generate_calligraphy_stamp_pdf(
    width_pt: float, height_pt: float, config: StampConfig
) -> bytes:
    """Generate a single-page calligraphic fountain-pen stamp PDF using PyMuPDF."""
    w = max(float(width_pt), 24.0)
    h = max(float(height_pt), 14.0)
    accent = config.accent_color if config.accent_color is not None else config.border_color
    soft_divider = (
        accent[0] * 0.38 + 0.62,
        accent[1] * 0.38 + 0.62,
        accent[2] * 0.38 + 0.62,
    )

    if config.font_family == "calligraphy_baroque":
        cal_candidates = _CALLIGRAPHY_BAROQUE_FONT_CANDIDATES
    elif config.font_family == "calligraphy_brush":
        cal_candidates = _CALLIGRAPHY_BRUSH_FONT_CANDIDATES
    else:
        cal_candidates = _CALLIGRAPHY_FONT_CANDIDATES
    cal_path = _first_existing_path(cal_candidates)
    meta_path = _first_existing_path(_CALLIGRAPHY_META_FONT_CANDIDATES)
    cal_font = pymupdf.Font(fontfile=cal_path) if cal_path else pymupdf.Font("tiit")
    meta_font = pymupdf.Font(fontfile=meta_path) if meta_path else pymupdf.Font("tiit")
    cal_alias = "CalInk" if cal_path else "tiit"
    meta_alias = "CalMeta" if meta_path else "tiit"

    signer_raw = config.signer_name.strip() or "Signer"
    name_part, id_part = _split_calligraphy_name_and_id(signer_raw)
    signer_text = name_part or id_part or _format_calligraphy_name(signer_raw)
    meta_lines: list[str] = ["Digitally signed"]
    if config.show_date and config.date_str.strip():
        meta_lines.append(config.date_str.strip())
    if config.show_reason and config.reason.strip():
        meta_lines.append(f"Reason: {config.reason.strip()}")
    if config.show_location and config.location.strip():
        meta_lines.append(f"Location: {config.location.strip()}")

    img_png = _load_png_bytes(config.image_path)

    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)

    if config.show_border:
        bg = page.new_shape()
        inset = 0.65
        bg.draw_rect(pymupdf.Rect(inset, inset, max(2.0, w - inset), max(2.0, h - inset)))
        bg.finish(
            color=accent,
            fill=(0.992, 0.990, 0.982),
            width=max(0.6, min(1.2, min(w, h) * 0.015)),
        )
        bg.commit()

    pad = max(3.5, min(9.0, min(w, h) * 0.08))
    ix, iy = pad, pad
    iw = max(10.0, w - 2.0 * pad)
    ih = max(8.0, h - 2.0 * pad)

    def _paint_signature_block(bx: float, by: float, bw: float, bh: float) -> None:
        text_x, text_w = bx, bw
        if img_png is not None and bw >= 40.0 and bh >= 22.0:
            img_w = min(bw * 0.34, bh * 1.1)
            page.insert_image(
                pymupdf.Rect(bx, by + 1.0, bx + img_w, by + bh - 1.0),
                stream=img_png,
                keep_proportion=True,
            )
            gap = min(6.0, bw * 0.05)
            text_x = bx + img_w + gap
            text_w = max(10.0, bw - img_w - gap)

        if not name_part and id_part:
            id_fit = _fit_pymupdf_entries(
                [id_part],
                meta_font,
                text_w,
                bh,
                min_size=4.5,
                max_size=min(16.0, max(7.0, bh * 0.42)),
                line_factor=1.18,
            )
            if id_fit is None:
                return
            isz, ilines, itot = id_fit
            ilh = isz * 1.18
            isy = by + max(0.0, (bh - itot) * 0.5) + isz * 0.82
            for idx, iline in enumerate(ilines):
                ilw = meta_font.text_length(iline, fontsize=isz)
                ilx = text_x + max(0.0, (text_w - ilw) * 0.5)
                ikw: dict[str, object] = {
                    "fontsize": isz,
                    "color": (0.24, 0.27, 0.34),
                    "fontname": meta_alias,
                }
                if meta_path:
                    ikw["fontfile"] = meta_path
                page.insert_text(pymupdf.Point(ilx, isy + idx * ilh), iline, **ikw)  # type: ignore[arg-type]
            return

        id_reserved_h = min(13.0, max(7.0, bh * 0.22)) if (id_part and bh >= 24.0) else 0.0
        flourish_h = max(3.0, min(9.0, (bh - id_reserved_h) * 0.20))
        name_max_h = max(6.0, bh - flourish_h - id_reserved_h)
        is_baroque = config.font_family == "calligraphy_baroque"
        line_fac = 1.22 if is_baroque else 1.15
        fit = _fit_pymupdf_entries(
            [signer_text],
            cal_font,
            text_w,
            name_max_h,
            min_size=5.0,
            max_size=min(36.0, max(11.0, bh * 0.65)) if is_baroque else min(32.0, max(10.0, bh * 0.60)),
            line_factor=line_fac,
        )
        if fit is None:
            return
        sz, lines, _tot_h = fit
        line_h = sz * line_fac
        total_block_h = len(lines) * line_h + flourish_h * 0.8 + id_reserved_h
        start_y = by + max(0.0, (bh - total_block_h) * 0.5) + sz * 0.82
        max_line_w = 0.0
        for idx, line in enumerate(lines):
            lw_pt = cal_font.text_length(line, fontsize=sz)
            max_line_w = max(max_line_w, lw_pt)
            lx = text_x + max(0.0, (text_w - lw_pt) * 0.5)
            ly = start_y + idx * line_h
            kwargs: dict[str, object] = {
                "fontsize": sz,
                "color": accent,
                "fontname": cal_alias,
            }
            if cal_path:
                kwargs["fontfile"] = cal_path
            page.insert_text(pymupdf.Point(lx, ly), line, **kwargs)  # type: ignore[arg-type]

        fl_w = max(min(text_w * 0.88, max_line_w * 1.06), min(text_w, 24.0))
        fl_x0 = text_x + max(0.0, (text_w - fl_w) * 0.5)
        fl_base_y = start_y + (len(lines) - 1) * line_h + max(1.5, sz * 0.14)
        _draw_ink_flourish(page, fl_x0, fl_x0 + fl_w, fl_base_y, flourish_h * 0.8, accent)

        if id_part and id_reserved_h > 0.0:
            id_fit = _fit_pymupdf_entries(
                [id_part],
                meta_font,
                text_w,
                id_reserved_h,
                min_size=4.5,
                max_size=min(9.5, max(5.5, id_reserved_h * 0.72)),
                line_factor=1.15,
            )
            if id_fit is not None:
                isz, ilines, _itot = id_fit
                id_y = fl_base_y + flourish_h * 0.45 + isz * 0.92
                id_line = ilines[0]
                ilw = meta_font.text_length(id_line, fontsize=isz)
                ilx = text_x + max(0.0, (text_w - ilw) * 0.5)
                ikw2: dict[str, object] = {
                    "fontsize": isz,
                    "color": (0.24, 0.27, 0.34),
                    "fontname": meta_alias,
                }
                if meta_path:
                    ikw2["fontfile"] = meta_path
                page.insert_text(pymupdf.Point(ilx, id_y), id_line, **ikw2)  # type: ignore[arg-type]

    def _paint_meta_block(bx: float, by: float, bw: float, bh: float) -> None:
        fit = _fit_pymupdf_entries(
            meta_lines,
            meta_font,
            bw,
            bh,
            min_size=4.2,
            max_size=min(10.5, max(5.5, bh * 0.24)),
            line_factor=1.22,
        )
        if fit is None:
            return
        sz, lines, tot_h = fit
        line_h = sz * 1.22
        start_y = by + max(0.0, (bh - tot_h) * 0.5) + sz * 0.82
        for idx, line in enumerate(lines):
            ly = start_y + idx * line_h
            kwargs: dict[str, object] = {
                "fontsize": sz,
                "color": (0.24, 0.27, 0.34),
                "fontname": meta_alias,
            }
            if meta_path:
                kwargs["fontfile"] = meta_path
            page.insert_text(pymupdf.Point(bx, ly), line, **kwargs)  # type: ignore[arg-type]

    if ih <= 30.0:
        _paint_signature_block(ix, iy, iw, ih)
    elif iw >= ih * 1.85:
        gap = min(9.0, iw * 0.04)
        left_w = iw * 0.55
        right_x = ix + left_w + gap
        right_w = max(10.0, iw - left_w - gap)
        _paint_signature_block(ix, iy, left_w, ih)

        div_x = ix + left_w + gap * 0.5
        div = page.new_shape()
        div.draw_line(pymupdf.Point(div_x, iy + 2.0), pymupdf.Point(div_x, iy + ih - 2.0))
        div.finish(color=soft_divider, width=0.65)
        div.commit()

        _paint_meta_block(right_x, iy, right_w, ih)
    else:
        gap = min(7.0, ih * 0.06)
        top_h = ih * 0.54
        bot_y = iy + top_h + gap
        bot_h = max(8.0, ih - top_h - gap)
        _paint_signature_block(ix, iy, iw, top_h)

        div_y = iy + top_h + gap * 0.5
        div = page.new_shape()
        div.draw_line(pymupdf.Point(ix + 2.0, div_y), pymupdf.Point(ix + iw - 2.0, div_y))
        div.finish(color=soft_divider, width=0.65)
        div.commit()

        _paint_meta_block(ix, bot_y, iw, bot_h)

    try:
        doc.subset_fonts()
    except Exception:
        pass
    out_bytes = doc.tobytes(deflate=True)
    doc.close()
    return out_bytes


def generate_stamp_pdf(width_pt: float, height_pt: float, config: StampConfig) -> bytes:
    """Generate a single-page vector PDF stamp sized to (width_pt, height_pt)."""
    style = config.style if config.style in STYLE_PRESETS else "classic"
    if style == "calligraphy":
        return _generate_calligraphy_stamp_pdf(width_pt, height_pt, config)

    w = max(float(width_pt), 24.0)
    h = max(float(height_pt), 14.0)
    font_reg, font_bold, font_italic = register_font_family(config.font_family)
    accent = config.accent_color if config.accent_color is not None else config.border_color
    img_data = _load_image_reader(config.image_path) if config.image_path else None

    buf = BytesIO()
    c = Canvas(buf, pagesize=(w, h))

    if style == "classic_times":
        _render_classic_times(c, w, h, config, accent, img_data)
    elif style == "official":
        _render_official_seal(c, w, h, config, font_reg, font_bold, accent, img_data)
    elif style == "banner":
        _render_modern_banner(c, w, h, config, font_reg, font_bold, accent, img_data)
    elif style == "signature_focus":
        _render_signature_focus(
            c, w, h, config, font_reg, font_bold, font_italic, accent, img_data
        )
    elif style == "minimal":
        # Transparent background + crisp colored left accent bar
        c.saveState()
        if config.show_border:
            c.setStrokeColorRGB(*accent)
            c.setLineWidth(0.75)
            c.rect(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0), stroke=1, fill=0)
        bar_w = max(2.2, min(4.2, w * 0.025))
        c.setFillColorRGB(*accent)
        c.rect(0, 0, bar_w, h, stroke=0, fill=1)
        c.restoreState()

        pad = max(3.5, min(8.0, min(w, h) * 0.07))
        ix = bar_w + pad
        iy = pad
        iw = max(8.0, w - ix - pad)
        ih = max(8.0, h - 2 * pad)
        _render_standard_two_part(
            c, ix, iy, iw, ih, config, font_reg, font_bold, accent, img_data,
            eyebrow=None, show_divider=False,
        )
    else:
        # Classic (Adobe-style)
        radius = min(4.0, w * 0.05, h * 0.12)
        c.saveState()
        c.setFillColorRGB(0.975, 0.982, 0.992)
        if config.show_border:
            c.setStrokeColorRGB(*accent)
            c.setLineWidth(max(0.6, min(1.3, min(w, h) * 0.015)))
            inset = 0.6
            c.roundRect(
                inset,
                inset,
                max(1.0, w - 2 * inset),
                max(1.0, h - 2 * inset),
                radius,
                stroke=1,
                fill=1,
            )
        else:
            c.roundRect(0, 0, w, h, radius, stroke=0, fill=1)
        c.restoreState()

        pad = max(3.0, min(8.0, min(w, h) * 0.07))
        ix, iy = pad, pad
        iw = max(8.0, w - 2 * pad)
        ih = max(8.0, h - 2 * pad)
        _render_standard_two_part(
            c, ix, iy, iw, ih, config, font_reg, font_bold, accent, img_data,
            eyebrow="DIGITALLY SIGNED", show_divider=True,
        )

    c.showPage()
    c.save()
    return buf.getvalue()
