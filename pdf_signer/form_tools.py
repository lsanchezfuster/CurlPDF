"""PDF AcroForm filling, free-text/mark overlays, markups, shapes, inks, images, and incremental saves."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
import tempfile
from typing import Sequence

import pymupdf

from .fonts import resolve_ttf_font_path
from .page_ops import has_existing_signatures

TEXT_COLORS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "black": ("Black", (0.06, 0.07, 0.10)),
    "blue": ("Dark Blue", (0.08, 0.22, 0.55)),
    "red": ("Red", (0.72, 0.12, 0.15)),
}

HIGHLIGHT_COLORS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "yellow": ("Yellow", (1.0, 0.92, 0.25)),
    "green": ("Green", (0.45, 0.92, 0.55)),
    "pink": ("Pink", (1.0, 0.62, 0.78)),
    "blue": ("Sky Blue", (0.50, 0.80, 1.0)),
}

UNDERLINE_COLORS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "red": ("Red", (0.82, 0.14, 0.18)),
    "blue": ("Blue", (0.10, 0.32, 0.78)),
    "black": ("Black", (0.08, 0.10, 0.14)),
    "green": ("Green", (0.10, 0.55, 0.30)),
}

STRIKEOUT_COLORS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "red": ("Red", (0.84, 0.14, 0.18)),
    "black": ("Black", (0.10, 0.12, 0.16)),
    "blue": ("Blue", (0.12, 0.35, 0.82)),
    "orange": ("Orange", (0.90, 0.42, 0.08)),
}

SHAPE_COLORS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "red": ("Red", (0.85, 0.16, 0.20)),
    "blue": ("Blue", (0.14, 0.39, 0.92)),
    "green": ("Green", (0.09, 0.58, 0.32)),
    "orange": ("Orange", (0.92, 0.44, 0.08)),
    "black": ("Black", (0.10, 0.12, 0.16)),
}

INK_COLORS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "navy": ("Navy", (0.09, 0.21, 0.48)),
    "black": ("Black", (0.08, 0.10, 0.14)),
    "red": ("Red", (0.82, 0.15, 0.18)),
    "blue": ("Blue", (0.14, 0.39, 0.92)),
    "green": ("Green", (0.09, 0.55, 0.30)),
}

COMMENT_COLORS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "yellow": ("Yellow", (0.98, 0.82, 0.18)),
    "blue": ("Blue", (0.23, 0.51, 0.96)),
    "green": ("Green", (0.13, 0.72, 0.42)),
    "pink": ("Pink", (0.92, 0.34, 0.62)),
    "orange": ("Orange", (0.96, 0.50, 0.14)),
}

_FALLBACK_BASE14: dict[str, str] = {
    "sans": "helv",
    "times": "tiro",
    "serif": "tiro",
    "calligraphy": "tiit",
    "mono": "cour",
}


@dataclass
class TextOverlay:
    """A free-text, checkmark, or cross mark placed on a PDF page."""

    id: str
    page_index: int
    x_pt: float
    y_pt: float
    text: str
    font_family: str = "sans"
    font_size: float = 11.0
    color_rgb: tuple[float, float, float] = (0.06, 0.07, 0.10)
    kind: str = "text"  # "text" | "check" | "cross"


@dataclass
class CommentReply:
    """A threaded reply attached to a comment or commented markup."""

    id: str
    text: str
    author: str = ""
    created_at: str = ""
    source_xref: int | None = None


def is_external_author(author: str, current_author: str) -> bool:
    """Return True when an explicit author exists and differs from current_author."""
    a = (author or "").strip()
    if not a:
        return False
    cur = (current_author or "").strip()
    if not cur:
        return True
    return a.casefold() != cur.casefold()


@dataclass
class MarkupAnnotation:
    """A colored highlight, underline, or strikethrough markup on a PDF page."""

    id: str
    page_index: int
    kind: str  # "highlight" | "underline" | "strikeout"
    x0_pt: float
    y0_pt: float
    x1_pt: float
    y1_pt: float
    color_rgb: tuple[float, float, float] = (1.0, 0.92, 0.25)
    opacity: float = 0.35
    line_width: float = 1.6
    comment: str = ""
    quoted_text: str = ""
    source_xref: int | None = None
    author: str = ""
    created_at: str = ""
    resolved: bool = False
    replies: list[CommentReply] = field(default_factory=list)
    rects_pt: list[tuple[float, float, float, float]] = field(default_factory=list)

    def all_rects(self) -> list[tuple[float, float, float, float]]:
        """Return every line rect belonging to this markup as one logical element."""
        if self.rects_pt:
            return list(self.rects_pt)
        return [(self.x0_pt, self.y0_pt, self.x1_pt, self.y1_pt)]

    def sync_bounds_from_rects(self) -> None:
        """Update outer union bounding box (x0_pt..y1_pt) from rects_pt."""
        if not self.rects_pt:
            return
        self.x0_pt = min(min(r[0], r[2]) for r in self.rects_pt)
        self.y0_pt = min(min(r[1], r[3]) for r in self.rects_pt)
        self.x1_pt = max(max(r[0], r[2]) for r in self.rects_pt)
        self.y1_pt = max(max(r[1], r[3]) for r in self.rects_pt)


@dataclass
class ShapeAnnotation:
    """A vector rectangle, ellipse, or arrow annotation drawn on a PDF page."""

    id: str
    page_index: int
    kind: str  # "rect" | "ellipse" | "arrow"
    x0_pt: float
    y0_pt: float
    x1_pt: float
    y1_pt: float
    color_rgb: tuple[float, float, float] = (0.85, 0.16, 0.20)
    line_width: float = 2.0
    source_xref: int | None = None


@dataclass
class InkAnnotation:
    """A freehand multi-stroke ink drawing annotation on a PDF page."""

    id: str
    page_index: int
    strokes: list[list[tuple[float, float]]] = field(default_factory=list)
    color_rgb: tuple[float, float, float] = (0.09, 0.21, 0.48)
    line_width: float = 2.2
    opacity: float = 1.0
    source_xref: int | None = None


@dataclass
class ImageAnnotation:
    """An image placed anywhere on a PDF page."""

    id: str
    page_index: int
    x0_pt: float
    y0_pt: float
    x1_pt: float
    y1_pt: float
    image_path: str = ""
    image_bytes: bytes = b""


@dataclass
class CommentAnnotation:
    """A sticky-note comment placed on a PDF page."""

    id: str
    page_index: int
    x_pt: float
    y_pt: float
    text: str
    color_rgb: tuple[float, float, float] = (0.98, 0.82, 0.18)
    source_xref: int | None = None
    author: str = ""
    created_at: str = ""
    resolved: bool = False
    replies: list[CommentReply] = field(default_factory=list)


@dataclass(frozen=True)
class FormFieldInfo:
    """Metadata for a fillable AcroForm widget on a PDF page."""

    xref: int
    page_index: int
    field_name: str
    field_type: int
    field_type_string: str
    rect_pt: tuple[float, float, float, float]
    value: object
    choices: list[str]
    text_font: str = "Helv"
    text_fontsize: float = 0.0
    is_multiline: bool = False


@dataclass(frozen=True)
class SigFieldInfo:
    """Metadata for a prescribed PDF signature widget on a page."""

    xref: int
    page_index: int
    field_name: str
    rect_pt: tuple[float, float, float, float]
    is_signed: bool = False


def _normalize_choices(raw_choices: object) -> list[str]:
    if not raw_choices:
        return []
    out: list[str] = []
    for item in raw_choices:  # type: ignore[union-attr]
        if isinstance(item, (tuple, list)) and len(item) >= 1:
            out.append(str(item[-1]))
        else:
            out.append(str(item))
    return out


def list_page_form_fields(
    page: pymupdf.Page, page_index: int
) -> list[FormFieldInfo]:
    """List fillable AcroForm widgets on a page, skipping signatures and push buttons."""
    fields: list[FormFieldInfo] = []
    rot_m = page.rotation_matrix
    for widget in page.widgets():
        ftype = int(widget.field_type)
        if ftype in (
            pymupdf.PDF_WIDGET_TYPE_SIGNATURE,
            pymupdf.PDF_WIDGET_TYPE_BUTTON,
        ):
            continue
        r = widget.rect * rot_m
        fields.append(
            FormFieldInfo(
                xref=int(widget.xref),
                page_index=page_index,
                field_name=str(widget.field_name or f"Field_{widget.xref}"),
                field_type=ftype,
                field_type_string=str(widget.field_type_string or ""),
                rect_pt=(float(r.x0), float(r.y0), float(r.x1), float(r.y1)),
                value=widget.field_value,
                choices=_normalize_choices(getattr(widget, "choice_values", None)),
                text_font=str(getattr(widget, "text_font", "") or "Helv"),
                text_fontsize=float(getattr(widget, "text_fontsize", 0.0) or 0.0),
                is_multiline=bool(
                    int(getattr(widget, "field_flags", 0) or 0)
                    & pymupdf.PDF_TX_FIELD_IS_MULTILINE
                ),
            )
        )
    return fields


def list_page_sig_fields(
    page: pymupdf.Page,
    page_index: int,
    include_signed: bool = False,
) -> list[SigFieldInfo]:
    """List prescribed PDF signature widgets on a page (unsigned only by default)."""
    sig_fields: list[SigFieldInfo] = []
    rot_m = page.rotation_matrix
    for widget in page.widgets():
        if int(widget.field_type) != pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
            continue
        signed = bool(getattr(widget, "is_signed", False))
        if signed and not include_signed:
            continue
        r = widget.rect * rot_m
        if r.width < 4.0 or r.height < 4.0:
            continue
        sig_fields.append(
            SigFieldInfo(
                xref=int(widget.xref),
                page_index=page_index,
                field_name=str(widget.field_name or f"Signature_{widget.xref}"),
                rect_pt=(float(r.x0), float(r.y0), float(r.x1), float(r.y1)),
                is_signed=signed,
            )
        )
    return sig_fields


def _extract_annot_rgb(
    annot: pymupdf.Annot,
    default: tuple[float, float, float] = (0.98, 0.82, 0.18),
) -> tuple[float, float, float]:
    """Return clamped (r, g, b) color tuple from a PyMuPDF annotation."""
    colors = annot.colors or {}
    stroke = colors.get("stroke")
    fill = colors.get("fill")
    if isinstance(stroke, (list, tuple)) and len(stroke) == 3:
        raw_col = stroke
    elif isinstance(fill, (list, tuple)) and len(fill) == 3:
        raw_col = fill
    else:
        raw_col = default
    return (
        max(0.0, min(1.0, float(raw_col[0]))),
        max(0.0, min(1.0, float(raw_col[1]))),
        max(0.0, min(1.0, float(raw_col[2]))),
    )


def _annot_irt_xref(doc: pymupdf.Document | None, xref: int) -> int | None:
    """Return the referenced parent annotation xref when annot is a reply (/IRT)."""
    if doc is None:
        return None
    try:
        rt_kind, rt_val = doc.xref_get_key(xref, "RT")
        if rt_kind == "name" and rt_val and rt_val != "/R":
            return None
        kind, val = doc.xref_get_key(xref, "IRT")
    except Exception:
        return None
    if kind != "xref" or not val:
        return None
    parts = val.strip().split()
    if parts and parts[0].isdigit():
        return int(parts[0])
    return None


def _annot_is_resolved(doc: pymupdf.Document | None, xref: int) -> bool:
    """Return True if PDF annotation carries /State (Completed)."""
    if doc is None:
        return False
    try:
        _kind, val = doc.xref_get_key(xref, "State")
    except Exception:
        return False
    cleaned = str(val or "").strip().strip("()").strip().casefold()
    return cleaned == "completed"


def _collect_page_replies(
    page: pymupdf.Page,
    page_index: int,
) -> tuple[set[int], dict[int, list[CommentReply]]]:
    """Collect reply annotations grouped by their root parent annotation xref."""
    doc = page.parent
    annots = list(page.annots() or ())
    parent_map: dict[int, int] = {}
    reply_data: list[tuple[int, CommentReply]] = []
    for annot in annots:
        xref = int(annot.xref)
        irt_xref = _annot_irt_xref(doc, xref)
        if irt_xref is None:
            continue
        parent_map[xref] = irt_xref
        info = annot.info or {}
        text = str(info.get("content") or "").strip()
        if not text:
            continue
        author = str(info.get("title") or "").strip()
        created_at = str(info.get("creationDate") or info.get("modDate") or "").strip()
        reply_data.append(
            (
                xref,
                CommentReply(
                    id=f"pdf_rp_{page_index}_{xref}",
                    text=text,
                    author=author,
                    created_at=created_at,
                    source_xref=xref,
                ),
            )
        )
    reply_xrefs = set(parent_map.keys())
    by_root: dict[int, list[CommentReply]] = {}
    for xref, rep in reply_data:
        root = parent_map[xref]
        seen = {xref}
        while root in parent_map and root not in seen:
            seen.add(root)
            root = parent_map[root]
        by_root.setdefault(root, []).append(rep)
    return reply_xrefs, by_root


def list_page_comments(
    page: pymupdf.Page,
    page_index: int,
) -> list[CommentAnnotation]:
    """List existing PDF sticky-note (Text) annotations and their threaded replies."""
    items: list[CommentAnnotation] = []
    doc = page.parent
    reply_xrefs, replies_by_root = _collect_page_replies(page, page_index)
    for annot in page.annots() or ():
        if annot.type[0] != pymupdf.PDF_ANNOT_TEXT:
            continue
        xref = int(annot.xref)
        if xref in reply_xrefs:
            continue
        info = annot.info or {}
        text = str(info.get("content") or "").strip()
        replies = list(replies_by_root.get(xref, ()))
        if not text and not replies:
            continue
        rect = annot.rect
        color_rgb = _extract_annot_rgb(annot)
        author = str(info.get("title") or "").strip()
        created_at = str(info.get("creationDate") or info.get("modDate") or "").strip()
        items.append(
            CommentAnnotation(
                id=f"pdf_cm_{page_index}_{xref}",
                page_index=page_index,
                x_pt=float(rect.x0),
                y_pt=float(rect.y0),
                text=text,
                color_rgb=color_rgb,
                source_xref=xref,
                author=author,
                created_at=created_at,
                resolved=_annot_is_resolved(doc, xref),
                replies=replies,
            )
        )
    return items


def list_page_markup_comments(
    page: pymupdf.Page,
    page_index: int,
) -> list[MarkupAnnotation]:
    """List PDF Highlight/Underline/StrikeOut annotations (commented, plus re-editable StrikeOut)."""
    items: list[MarkupAnnotation] = []
    doc = page.parent
    _reply_xrefs, replies_by_root = _collect_page_replies(page, page_index)
    for annot in page.annots() or ():
        atype = int(annot.type[0])
        if atype not in (
            pymupdf.PDF_ANNOT_HIGHLIGHT,
            pymupdf.PDF_ANNOT_UNDERLINE,
            pymupdf.PDF_ANNOT_STRIKE_OUT,
        ):
            continue
        xref = int(annot.xref)
        info = annot.info or {}
        comment = str(info.get("content") or "").strip()
        replies = list(replies_by_root.get(xref, ()))
        subject = str(info.get("subject") or "").strip()
        is_own_strikeout = (
            atype == pymupdf.PDF_ANNOT_STRIKE_OUT and subject == "PDFSigner:strikeout"
        )
        if not comment and not replies and not is_own_strikeout:
            continue
        if atype == pymupdf.PDF_ANNOT_HIGHLIGHT:
            kind = "highlight"
            default_col = HIGHLIGHT_COLORS["yellow"][1]
        elif atype == pymupdf.PDF_ANNOT_UNDERLINE:
            kind = "underline"
            default_col = UNDERLINE_COLORS["red"][1]
        else:
            kind = "strikeout"
            default_col = STRIKEOUT_COLORS["red"][1]

        verts = getattr(annot, "vertices", None) or ()
        sub_rects: list[tuple[float, float, float, float]] = []
        if len(verts) >= 4:
            for qi in range(0, len(verts) - 3, 4):
                qpts = [pymupdf.Point(v) for v in verts[qi : qi + 4]]
                sub_rects.append(
                    (
                        float(min(p.x for p in qpts)),
                        float(min(p.y for p in qpts)),
                        float(max(p.x for p in qpts)),
                        float(max(p.y for p in qpts)),
                    )
                )
            rect = pymupdf.Rect(
                min(r[0] for r in sub_rects),
                min(r[1] for r in sub_rects),
                max(r[2] for r in sub_rects),
                max(r[3] for r in sub_rects),
            )
        else:
            rect = annot.rect
            sub_rects.append(
                (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
            )
        color_rgb = _extract_annot_rgb(annot, default=default_col)
        try:
            quoted_parts = [
                " ".join(page.get_text("text", clip=pymupdf.Rect(*sr)).split()).strip()
                for sr in sub_rects
            ]
            quoted = " ".join(qp for qp in quoted_parts if qp).strip()
        except Exception:
            quoted = ""
        raw_op = getattr(annot, "opacity", None)
        opacity = (
            max(0.1, min(1.0, float(raw_op)))
            if isinstance(raw_op, (int, float)) and raw_op > 0
            else 0.35
        )
        author = str(info.get("title") or "").strip()
        created_at = str(info.get("creationDate") or info.get("modDate") or "").strip()
        items.append(
            MarkupAnnotation(
                id=f"pdf_mk_{page_index}_{xref}",
                page_index=page_index,
                kind=kind,
                x0_pt=float(rect.x0),
                y0_pt=float(rect.y0),
                x1_pt=float(rect.x1),
                y1_pt=float(rect.y1),
                color_rgb=color_rgb,
                opacity=opacity,
                comment=comment,
                quoted_text=quoted,
                source_xref=xref,
                author=author,
                created_at=created_at,
                resolved=_annot_is_resolved(doc, xref),
                replies=replies,
                rects_pt=sub_rects,
            )
        )
    return items


def list_page_shapes(
    page: pymupdf.Page,
    page_index: int,
) -> list[ShapeAnnotation]:
    """List re-editable PDF Square, Circle, and Arrow Line annotations on a page."""
    items: list[ShapeAnnotation] = []
    for annot in page.annots() or ():
        atype = int(annot.type[0])
        if atype not in (
            pymupdf.PDF_ANNOT_SQUARE,
            pymupdf.PDF_ANNOT_CIRCLE,
            pymupdf.PDF_ANNOT_LINE,
        ):
            continue
        info = annot.info or {}
        subject = str(info.get("subject") or "").strip()
        if not subject.startswith("PDFSigner:shape"):
            continue
        xref = int(annot.xref)
        border = annot.border or {}
        lw = float(border.get("width") or 2.0)
        color_rgb = _extract_annot_rgb(annot, default=SHAPE_COLORS["red"][1])
        if atype == pymupdf.PDF_ANNOT_LINE:
            verts = getattr(annot, "vertices", None) or ()
            if len(verts) >= 2:
                p0 = pymupdf.Point(verts[0])
                p1 = pymupdf.Point(verts[1])
                x0, y0, x1, y1 = float(p0.x), float(p0.y), float(p1.x), float(p1.y)
            else:
                r = annot.rect
                x0, y0, x1, y1 = float(r.x0), float(r.y0), float(r.x1), float(r.y1)
            kind = "arrow"
        else:
            r = annot.rect
            x0, y0, x1, y1 = float(r.x0), float(r.y0), float(r.x1), float(r.y1)
            kind = "rect" if atype == pymupdf.PDF_ANNOT_SQUARE else "ellipse"
        items.append(
            ShapeAnnotation(
                id=f"pdf_sh_{page_index}_{xref}",
                page_index=page_index,
                kind=kind,
                x0_pt=x0,
                y0_pt=y0,
                x1_pt=x1,
                y1_pt=y1,
                color_rgb=color_rgb,
                line_width=max(0.8, lw),
                source_xref=xref,
            )
        )
    return items


def list_page_inks(
    page: pymupdf.Page,
    page_index: int,
) -> list[InkAnnotation]:
    """List PDF Ink (freehand drawing) annotations on a page."""
    items: list[InkAnnotation] = []
    for annot in page.annots() or ():
        if int(annot.type[0]) != pymupdf.PDF_ANNOT_INK:
            continue
        xref = int(annot.xref)
        raw_verts = getattr(annot, "vertices", None) or ()
        strokes: list[list[tuple[float, float]]] = []
        for stroke in raw_verts:
            pts: list[tuple[float, float]] = []
            for pt in stroke:
                rp = pymupdf.Point(pt)
                pts.append((float(rp.x), float(rp.y)))
            if len(pts) >= 2:
                strokes.append(pts)
        if not strokes:
            continue
        border = annot.border or {}
        lw = float(border.get("width") or 2.2)
        color_rgb = _extract_annot_rgb(annot, default=INK_COLORS["navy"][1])
        raw_op = getattr(annot, "opacity", None)
        opacity = (
            max(0.1, min(1.0, float(raw_op)))
            if isinstance(raw_op, (int, float)) and raw_op > 0
            else 1.0
        )
        items.append(
            InkAnnotation(
                id=f"pdf_ink_{page_index}_{xref}",
                page_index=page_index,
                strokes=strokes,
                color_rgb=color_rgb,
                line_width=max(0.8, lw),
                opacity=opacity,
                source_xref=xref,
            )
        )
    return items


def point_over_text(words: Sequence[tuple], x_pt: float, y_pt: float) -> bool:
    """Return True if (x_pt, y_pt) lies over or immediately adjacent to a PDF word."""
    for w in words:
        x0, y0, x1, y1 = float(w[0]), float(w[1]), float(w[2]), float(w[3])
        if (x0 - 3.0) <= x_pt <= (x1 + 3.0) and (y0 - 3.0) <= y_pt <= (y1 + 3.0):
            return True
    return False


def _closest_word_index(
    words: Sequence[tuple], x_pt: float, y_pt: float
) -> int | None:
    best_idx: int | None = None
    best_dist = float("inf")
    for idx, w in enumerate(words):
        x0, y0, x1, y1 = float(w[0]), float(w[1]), float(w[2]), float(w[3])
        if x0 <= x_pt <= x1 and y0 <= y_pt <= y1:
            return idx
        dx = max(x0 - x_pt, 0.0, x_pt - x1)
        dy = max(y0 - y_pt, 0.0, y_pt - y1)
        if dy <= 10.0 and dx <= 36.0:
            dist = dy * 4.0 + dx
            if dist < best_dist:
                best_dist = dist
                best_idx = idx
    return best_idx


def select_text_with_string(
    words: Sequence[tuple],
    start_pt: tuple[float, float],
    end_pt: tuple[float, float],
) -> tuple[list[tuple[float, float, float, float]], str]:
    """Select PDF words between start_pt and end_pt and return (line_rects, text)."""
    if not words:
        return [], ""

    sx, sy = start_pt
    ex, ey = end_pt
    idx_a = _closest_word_index(words, sx, sy)
    idx_b = _closest_word_index(words, ex, ey)

    selected: list[tuple] = []
    if idx_a is not None and idx_b is not None:
        lo, hi = min(idx_a, idx_b), max(idx_a, idx_b)
        selected = list(words[lo : hi + 1])
    else:
        rx0, rx1 = min(sx, ex), max(sx, ex)
        ry0, ry1 = min(sy, ey), max(sy, ey)
        for w in words:
            wx0, wy0, wx1, wy1 = float(w[0]), float(w[1]), float(w[2]), float(w[3])
            if wx1 >= rx0 and wx0 <= rx1 and wy1 >= ry0 and wy0 <= ry1:
                selected.append(w)

    if not selected:
        return [], ""

    lines: dict[tuple[int, int], list[tuple[float, float, float, float, str]]] = {}
    order: list[tuple[int, int]] = []
    for w in selected:
        key = (int(w[5]), int(w[6]))
        if key not in lines:
            lines[key] = []
            order.append(key)
        lines[key].append((float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4])))

    merged: list[tuple[float, float, float, float]] = []
    text_lines: list[str] = []
    for key in order:
        items = lines[key]
        merged.append(
            (
                min(r[0] for r in items),
                min(r[1] for r in items),
                max(r[2] for r in items),
                max(r[3] for r in items),
            )
        )
        text_lines.append(" ".join(r[4] for r in items))
    return merged, "\n".join(text_lines)


def select_text_line_rects(
    words: Sequence[tuple],
    start_pt: tuple[float, float],
    end_pt: tuple[float, float],
) -> list[tuple[float, float, float, float]]:
    """Select PDF words between start_pt and end_pt and return merged per-line rects."""
    rects, _text = select_text_with_string(words, start_pt, end_pt)
    return rects


def _set_checkbox_cross_appearance(
    doc: pymupdf.Document, widget: pymupdf.Widget
) -> None:
    """Replace the checked AP stream with a crisp, neutral vector 'X'."""
    candidates: list[str] = []
    try:
        on_val = widget.on_state()
        if on_val and str(on_val) not in ("None", "False", "Off"):
            candidates.append(str(on_val))
    except Exception:
        pass
    for fallback in ("Yes", "On", "1"):
        if fallback not in candidates:
            candidates.append(fallback)

    ap_xref: int | None = None
    for state_name in candidates:
        ktype, kval = doc.xref_get_key(widget.xref, f"AP/N/{state_name}")
        if ktype == "xref":
            try:
                ap_xref = int(kval.split()[0])
                break
            except Exception:
                pass
    if ap_xref is None:
        return

    w = max(4.0, float(widget.rect.width))
    h = max(4.0, float(widget.rect.height))
    try:
        btype, bval = doc.xref_get_key(ap_xref, "BBox")
        if btype == "array":
            parts = [float(p) for p in bval.strip("[] ").split()]
            if len(parts) == 4:
                bw = abs(parts[2] - parts[0])
                bh = abs(parts[3] - parts[1])
                if bw >= 4.0 and bh >= 4.0:
                    w, h = bw, bh
    except Exception:
        pass

    pad = max(1.8, min(w, h) * 0.22)
    lw = max(1.2, min(w, h) * 0.11)
    stream = (
        f"q\n0.12 0.14 0.18 RG\n{lw:.2f} w\n1 J\n"
        f"{pad:.2f} {pad:.2f} m {w - pad:.2f} {h - pad:.2f} l S\n"
        f"{pad:.2f} {h - pad:.2f} m {w - pad:.2f} {pad:.2f} l S\nQ\n"
    ).encode("ascii")
    doc.update_stream(ap_xref, stream)


def set_widget_value(
    doc: pymupdf.Document, widget: pymupdf.Widget, value: object
) -> None:
    """Update an AcroForm widget value, properly clearing empty text values in PyMuPDF."""
    ftype = int(widget.field_type)
    if ftype in (
        pymupdf.PDF_WIDGET_TYPE_CHECKBOX,
        pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON,
    ):
        is_on = bool(value) and str(value).lower() not in ("off", "false", "no", "0", "")
        widget.field_value = is_on
        widget.update()
        if is_on:
            _set_checkbox_cross_appearance(doc, widget)
        return

    text_val = "" if value is None else str(value)
    if text_val == "":
        widget.field_value = " "
        widget.update()
        try:
            ktype, kval = doc.xref_get_key(widget.xref, "Parent")
            target_xref = int(kval.split()[0]) if ktype == "xref" else widget.xref
            doc.xref_set_key(target_xref, "V", "null")
        except Exception:
            pass
        return
    if int(widget.field_type) == pymupdf.PDF_WIDGET_TYPE_TEXT and not getattr(
        widget, "text_fontsize", 0
    ):
        widget.text_fontsize = min(11.0, max(8.5, round(widget.rect.height * 0.6, 1)))
    widget.field_value = text_val
    widget.update()


def _apply_comment_meta_and_replies(
    doc: pymupdf.Document,
    page: pymupdf.Page,
    parent_annot: pymupdf.Annot,
    *,
    content: str | None = None,
    author: str = "",
    subject: str | None = None,
    resolved: bool = False,
    replies: Sequence[CommentReply] = (),
    reply_anchor_page_pt: pymupdf.Point,
    color_rgb: tuple[float, float, float],
) -> None:
    """Persist PDF author (/T), optional subject, resolved (/State), and /IRT replies."""
    info_kwargs: dict[str, str] = {"title": (author or "").strip()}
    if content is not None:
        info_kwargs["content"] = content
    if subject is not None:
        info_kwargs["subject"] = subject
    parent_annot.set_info(**info_kwargs)
    parent_annot.update()
    if resolved:
        doc.xref_set_key(parent_annot.xref, "State", "(Completed)")
        doc.xref_set_key(parent_annot.xref, "StateModel", "(Review)")
    for rep in replies:
        rep_text = (rep.text or "").strip()
        if not rep_text:
            continue
        rep_annot = page.add_text_annot(
            reply_anchor_page_pt,
            rep_text,
            icon="Comment",
        )
        rep_annot.set_info(title=(rep.author or "").strip(), subject="Reply")
        rep_annot.set_colors(stroke=color_rgb)
        rep_annot.update()
        doc.xref_set_key(rep_annot.xref, "IRT", f"{parent_annot.xref} 0 R")
        doc.xref_set_key(rep_annot.xref, "RT", "/R")


def _delete_annots_by_xref(
    doc: pymupdf.Document,
    page_xref_pairs: Sequence[tuple[int, int]],
    annot_types: tuple[int, ...],
) -> None:
    """Remove loaded annotations matching (page_index, xref) and cascade replies."""
    if not page_xref_pairs:
        return
    xrefs_by_page: dict[int, set[int]] = {}
    for p_idx, xref in page_xref_pairs:
        xrefs_by_page.setdefault(p_idx, set()).add(int(xref))
    for p_idx, xrefs in xrefs_by_page.items():
        if not (0 <= p_idx < len(doc)):
            continue
        page = doc[p_idx]
        all_annots = list(page.annots() or ())
        explicit = set(xrefs)
        cascade: set[int] = set()
        deleted_roots = set(explicit)
        changed = True
        while changed:
            changed = False
            for a in all_annots:
                ax = int(a.xref)
                if ax in deleted_roots:
                    continue
                irt = _annot_irt_xref(doc, ax)
                if irt is not None and irt in deleted_roots:
                    deleted_roots.add(ax)
                    cascade.add(ax)
                    changed = True
        while True:
            victim = None
            for a in page.annots() or ():
                ax = int(a.xref)
                if (ax in explicit and int(a.type[0]) in annot_types) or (
                    ax in cascade and int(a.type[0]) == pymupdf.PDF_ANNOT_TEXT
                ):
                    victim = a
                    break
            if victim is None:
                break
            page.delete_annot(victim)


def _apply_edits_to_open_doc(
    doc: pymupdf.Document,
    form_values: dict[tuple[int, int], object],
    overlays: Sequence[TextOverlay],
    markups: Sequence[MarkupAnnotation],
    shapes: Sequence[ShapeAnnotation],
    comments: Sequence[CommentAnnotation],
    inks: Sequence[InkAnnotation],
    images: Sequence[ImageAnnotation],
    page_rotations: dict[int, int] | None,
    replace_comment_xrefs: Sequence[tuple[int, int]],
    replace_markup_xrefs: Sequence[tuple[int, int]],
    replace_shape_xrefs: Sequence[tuple[int, int]],
    replace_ink_xrefs: Sequence[tuple[int, int]],
    toc_entries: Sequence[Sequence[object]] | None = None,
    wrap_contents: bool = True,
) -> None:
    """Mutate an opened PyMuPDF Document in-place with all pending edits."""
    wrapped_pages: set[int] = set()

    def _ensure_wrapped(p_idx: int, page: pymupdf.Page) -> None:
        if wrap_contents and p_idx not in wrapped_pages:
            wrapped_pages.add(p_idx)
            try:
                page.wrap_contents()
            except Exception:
                pass

    # 0. Apply user-requested page rotations first so visual coordinates align
    if page_rotations:
        for p_idx, deg in page_rotations.items():
            if 0 <= p_idx < len(doc):
                doc[p_idx].set_rotation(int(deg) % 360)
    if toc_entries is not None:
        doc.set_toc([list(e) for e in toc_entries])

    # 1. Apply AcroForm values grouped by page
    if form_values:
        by_page: dict[int, dict[int, object]] = {}
        for (p_idx, xref), val in form_values.items():
            by_page.setdefault(p_idx, {})[xref] = val

        for p_idx, xref_map in by_page.items():
            if 0 <= p_idx < len(doc):
                page = doc[p_idx]
                for widget in page.widgets():
                    if int(widget.xref) in xref_map:
                        set_widget_value(doc, widget, xref_map[int(widget.xref)])

    # 2. Replace loaded markups, then apply highlight, underline, and strikethrough markups
    _delete_annots_by_xref(
        doc,
        replace_markup_xrefs,
        (
            pymupdf.PDF_ANNOT_HIGHLIGHT,
            pymupdf.PDF_ANNOT_UNDERLINE,
            pymupdf.PDF_ANNOT_STRIKE_OUT,
        ),
    )
    markups_by_page: dict[int, list[MarkupAnnotation]] = {}
    for m in markups:
        markups_by_page.setdefault(m.page_index, []).append(m)

    for p_idx, m_items in markups_by_page.items():
        if not (0 <= p_idx < len(doc)):
            continue
        page = doc[p_idx]
        for m in m_items:
            sub_rects = m.all_rects()
            note = m.comment.strip()
            if m.kind == "strikeout" or note or m.replies:
                quads = []
                anchor_pt = None
                for rx0, ry0, rx1, ry1 in sub_rects:
                    ax0 = min(rx0, rx1)
                    ax1 = max(ax0 + 4.0, max(rx0, rx1))
                    y0 = min(ry0, ry1)
                    y1 = max(ry0, ry1)
                    ay0 = (
                        y0
                        if (m.kind == "highlight" or (y1 - y0) >= 4.0)
                        else max(0.0, y1 - 11.0)
                    )
                    ay1 = max(ay0 + 4.0, y1)
                    quads.append(pymupdf.Rect(ax0, ay0, ax1, ay1).quad)
                    if anchor_pt is None:
                        anchor_pt = pymupdf.Point(ax1, ay0)
                if not quads:
                    continue
                if m.kind == "highlight":
                    annot = page.add_highlight_annot(quads)
                    subj = None
                elif m.kind == "strikeout":
                    annot = page.add_strikeout_annot(quads)
                    subj = "PDFSigner:strikeout"
                else:
                    annot = page.add_underline_annot(quads)
                    subj = None
                annot.set_colors(stroke=m.color_rgb)
                if m.kind == "highlight":
                    annot.set_opacity(max(0.1, min(1.0, float(m.opacity))))
                _apply_comment_meta_and_replies(
                    doc,
                    page,
                    annot,
                    content=note,
                    author=m.author,
                    subject=subj,
                    resolved=m.resolved,
                    replies=m.replies,
                    reply_anchor_page_pt=anchor_pt or pymupdf.Point(0, 0),
                    color_rgb=m.color_rgb,
                )
            else:
                _ensure_wrapped(p_idx, page)
                shape = page.new_shape()
                if m.kind == "highlight":
                    for rx0, ry0, rx1, ry1 in sub_rects:
                        shape.draw_rect(
                            pymupdf.Rect(
                                min(rx0, rx1),
                                min(ry0, ry1),
                                max(rx0, rx1),
                                max(ry0, ry1),
                            )
                        )
                    shape.finish(
                        color=None,
                        fill=m.color_rgb,
                        fill_opacity=m.opacity,
                    )
                    shape.commit(overlay=False)
                elif m.kind == "underline":
                    for rx0, ry0, rx1, ry1 in sub_rects:
                        y_line = max(ry0, ry1)
                        shape.draw_line(
                            pymupdf.Point(min(rx0, rx1), y_line),
                            pymupdf.Point(max(rx0, rx1), y_line),
                        )
                    shape.finish(
                        color=m.color_rgb,
                        width=m.line_width,
                        lineCap=1,
                    )
                    shape.commit(overlay=True)

    # 3. Apply free-text, checkmark, and cross overlays grouped by page
    overlays_by_page: dict[int, list[TextOverlay]] = {}
    for ov in overlays:
        overlays_by_page.setdefault(ov.page_index, []).append(ov)

    for p_idx, items in overlays_by_page.items():
        if not (0 <= p_idx < len(doc)):
            continue
        page = doc[p_idx]
        _ensure_wrapped(p_idx, page)

        font_alias_map: dict[str, tuple[str, str | None]] = {}
        for ov in items:
            if ov.kind != "text":
                continue
            if ov.font_family not in font_alias_map:
                ttf = resolve_ttf_font_path(ov.font_family)
                if ttf:
                    alias = f"SignerOv_{ov.font_family}"
                    font_alias_map[ov.font_family] = (alias, ttf)
                else:
                    base = _FALLBACK_BASE14.get(ov.font_family, "helv")
                    font_alias_map[ov.font_family] = (base, None)

        for ov in items:
            if ov.kind == "text":
                if not ov.text.strip():
                    continue
                fontname, fontfile = font_alias_map[ov.font_family]
                baseline_y = ov.y_pt + ov.font_size * 0.85
                kwargs: dict[str, object] = {
                    "fontsize": ov.font_size,
                    "color": ov.color_rgb,
                    "fontname": fontname,
                }
                if fontfile is not None:
                    kwargs["fontfile"] = fontfile
                lines = ov.text.splitlines() or [ov.text]
                line_step = ov.font_size * 1.25
                for l_idx, line_str in enumerate(lines):
                    if not line_str:
                        continue
                    page.insert_text(
                        pymupdf.Point(ov.x_pt, baseline_y + l_idx * line_step),
                        line_str,
                        **kwargs,  # type: ignore[arg-type]
                    )
            elif ov.kind == "check":
                s = max(8.0, float(ov.font_size))
                x, y = ov.x_pt, ov.y_pt
                shape = page.new_shape()
                shape.draw_polyline(
                    [
                        pymupdf.Point(x + s * 0.14, y + s * 0.54),
                        pymupdf.Point(x + s * 0.42, y + s * 0.82),
                        pymupdf.Point(x + s * 0.88, y + s * 0.18),
                    ]
                )
                shape.finish(
                    color=ov.color_rgb,
                    width=max(1.2, s * 0.14),
                    lineCap=1,
                    lineJoin=1,
                )
                shape.commit()
            elif ov.kind == "cross":
                s = max(8.0, float(ov.font_size))
                x, y = ov.x_pt, ov.y_pt
                shape = page.new_shape()
                shape.draw_line(
                    pymupdf.Point(x + s * 0.18, y + s * 0.18),
                    pymupdf.Point(x + s * 0.82, y + s * 0.82),
                )
                shape.draw_line(
                    pymupdf.Point(x + s * 0.82, y + s * 0.18),
                    pymupdf.Point(x + s * 0.18, y + s * 0.82),
                )
                shape.finish(
                    color=ov.color_rgb,
                    width=max(1.2, s * 0.14),
                    lineCap=1,
                    lineJoin=1,
                )
                shape.commit()

    # 4. Replace loaded shapes, then write vector shapes as standard re-editable PDF annotations
    _delete_annots_by_xref(
        doc,
        replace_shape_xrefs,
        (
            pymupdf.PDF_ANNOT_SQUARE,
            pymupdf.PDF_ANNOT_CIRCLE,
            pymupdf.PDF_ANNOT_LINE,
        ),
    )
    shapes_by_page: dict[int, list[ShapeAnnotation]] = {}
    for sh in shapes:
        shapes_by_page.setdefault(sh.page_index, []).append(sh)

    for p_idx, s_items in shapes_by_page.items():
        if not (0 <= p_idx < len(doc)):
            continue
        page = doc[p_idx]
        for sh in s_items:
            lw = max(0.8, float(sh.line_width))
            if sh.kind == "rect":
                rect = pymupdf.Rect(
                    min(sh.x0_pt, sh.x1_pt),
                    min(sh.y0_pt, sh.y1_pt),
                    max(sh.x0_pt, sh.x1_pt),
                    max(sh.y0_pt, sh.y1_pt),
                )
                annot = page.add_rect_annot(rect)
            elif sh.kind == "ellipse":
                rect = pymupdf.Rect(
                    min(sh.x0_pt, sh.x1_pt),
                    min(sh.y0_pt, sh.y1_pt),
                    max(sh.x0_pt, sh.x1_pt),
                    max(sh.y0_pt, sh.y1_pt),
                )
                annot = page.add_circle_annot(rect)
            elif sh.kind == "arrow":
                p0 = pymupdf.Point(sh.x0_pt, sh.y0_pt)
                p1 = pymupdf.Point(sh.x1_pt, sh.y1_pt)
                annot = page.add_line_annot(p0, p1)
                annot.set_line_ends(
                    pymupdf.PDF_ANNOT_LE_NONE,
                    pymupdf.PDF_ANNOT_LE_OPEN_ARROW,
                )
            else:
                continue
            annot.set_colors(stroke=sh.color_rgb)
            annot.set_border(width=lw)
            annot.set_info(subject=f"PDFSigner:shape:{sh.kind}")
            annot.update()

    # 5. Replace loaded inks, then write freehand Ink annotations
    _delete_annots_by_xref(doc, replace_ink_xrefs, (pymupdf.PDF_ANNOT_INK,))
    for ink in inks:
        if not (0 <= ink.page_index < len(doc)) or not ink.strokes:
            continue
        page = doc[ink.page_index]
        pdf_strokes: list[list[tuple[float, float]]] = []
        for st in ink.strokes:
            pts = [(float(px), float(py)) for px, py in st]
            if len(pts) >= 2:
                pdf_strokes.append(pts)
        if not pdf_strokes:
            continue
        annot = page.add_ink_annot(pdf_strokes)
        annot.set_colors(stroke=ink.color_rgb)
        annot.set_border(width=max(0.8, float(ink.line_width)))
        annot.set_opacity(max(0.1, min(1.0, float(ink.opacity))))
        annot.set_info(subject="PDFSigner:ink")
        annot.update()

    # 6. Place inserted images
    for im in images:
        if not (0 <= im.page_index < len(doc)):
            continue
        raw_img = im.image_bytes
        if not raw_img and im.image_path and Path(im.image_path).is_file():
            raw_img = Path(im.image_path).read_bytes()
        if not raw_img:
            continue
        page = doc[im.page_index]
        _ensure_wrapped(im.page_index, page)
        rect = pymupdf.Rect(
            min(im.x0_pt, im.x1_pt),
            min(im.y0_pt, im.y1_pt),
            max(im.x0_pt, im.x1_pt),
            max(im.y0_pt, im.y1_pt),
        )
        if rect.width >= 2.0 and rect.height >= 2.0:
            page.insert_image(rect, stream=raw_img, keep_proportion=False)

    # 7. Replace loaded sticky-note annotations, then write active comments
    _delete_annots_by_xref(doc, replace_comment_xrefs, (pymupdf.PDF_ANNOT_TEXT,))
    for c in comments:
        if not (0 <= c.page_index < len(doc)):
            continue
        page = doc[c.page_index]
        anchor_pt = pymupdf.Point(c.x_pt, c.y_pt)
        annot = page.add_text_annot(
            anchor_pt,
            c.text,
            icon="Comment",
        )
        annot.set_colors(stroke=c.color_rgb)
        _apply_comment_meta_and_replies(
            doc,
            page,
            annot,
            content=None,
            author=c.author,
            resolved=c.resolved,
            replies=c.replies,
            reply_anchor_page_pt=anchor_pt,
            color_rgb=c.color_rgb,
        )


def apply_form_and_overlays_to_pdf(
    input_pdf_path: str,
    output_pdf_path: str,
    form_values: dict[tuple[int, int], object],
    overlays: Sequence[TextOverlay],
    markups: Sequence[MarkupAnnotation] = (),
    shapes: Sequence[ShapeAnnotation] = (),
    comments: Sequence[CommentAnnotation] = (),
    page_rotations: dict[int, int] | None = None,
    replace_comment_xrefs: Sequence[tuple[int, int]] = (),
    replace_markup_xrefs: Sequence[tuple[int, int]] = (),
    *,
    inks: Sequence[InkAnnotation] = (),
    images: Sequence[ImageAnnotation] = (),
    replace_shape_xrefs: Sequence[tuple[int, int]] = (),
    replace_ink_xrefs: Sequence[tuple[int, int]] = (),
    password: str = "",
    preserve_signatures: bool | None = None,
    toc_entries: Sequence[Sequence[object]] | None = None,
) -> bool:
    """Write rotations, AcroForm values, markups, shapes, inks, images, comments, and overlays into a PDF.

    Automatically performs an incremental save when the input PDF already carries
    digital signatures (so prior cryptographic signatures stay intact!).

    Returns:
        True if saved incrementally (preserving existing signatures), False otherwise.
    """
    in_path = Path(input_pdf_path)
    out_path = Path(output_pdf_path)
    if not in_path.is_file():
        raise FileNotFoundError(f"Input PDF not found: {input_pdf_path}")

    raw_bytes = in_path.read_bytes()
    has_sigs = (
        preserve_signatures
        if preserve_signatures is not None
        else has_existing_signatures(raw_bytes, password=password)
    )
    use_incremental = bool(has_sigs and not page_rotations and toc_entries is None)

    if use_incremental:
        with tempfile.TemporaryDirectory(prefix="pdf-incr-") as tmp_dir:
            work_path = Path(tmp_dir) / "work.pdf"
            work_path.write_bytes(raw_bytes)
            with pymupdf.open(str(work_path)) as doc:
                if doc.needs_pass:
                    if not password or not doc.authenticate(password):
                        raise ValueError("PDF is password-protected; valid password required.")
                _apply_edits_to_open_doc(
                    doc,
                    form_values=form_values,
                    overlays=overlays,
                    markups=markups,
                    shapes=shapes,
                    comments=comments,
                    inks=inks,
                    images=images,
                    page_rotations=None,
                    replace_comment_xrefs=replace_comment_xrefs,
                    replace_markup_xrefs=replace_markup_xrefs,
                    replace_shape_xrefs=replace_shape_xrefs,
                    replace_ink_xrefs=replace_ink_xrefs,
                    wrap_contents=False,
                )
                doc.saveIncr()
            out_path.write_bytes(work_path.read_bytes())
        return True

    with pymupdf.open(stream=raw_bytes, filetype="pdf") as doc:
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                raise ValueError("PDF is password-protected; valid password required.")
        _apply_edits_to_open_doc(
            doc,
            form_values=form_values,
            overlays=overlays,
            markups=markups,
            shapes=shapes,
            comments=comments,
            inks=inks,
            images=images,
            page_rotations=page_rotations,
            replace_comment_xrefs=replace_comment_xrefs,
            replace_markup_xrefs=replace_markup_xrefs,
            replace_shape_xrefs=replace_shape_xrefs,
            replace_ink_xrefs=replace_ink_xrefs,
            toc_entries=toc_entries,
        )
        enc = pymupdf.PDF_ENCRYPT_KEEP if doc.is_encrypted else pymupdf.PDF_ENCRYPT_NONE
        out_path.write_bytes(doc.tobytes(deflate=True, encryption=enc))
    return False
