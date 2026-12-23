"""Interactive Qt6 PDF page canvas for fill-by-default, markups, and signing."""

from __future__ import annotations

import math
import time
import uuid
from typing import Optional, Sequence

import pymupdf
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QFont,
    QFontMetricsF,
    QImage,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from .fonts import qt_font_family
from .form_tools import (
    CommentAnnotation,
    CommentReply,
    FormFieldInfo,
    ImageAnnotation,
    InkAnnotation,
    MarkupAnnotation,
    ShapeAnnotation,
    SigFieldInfo,
    TextOverlay,
    is_external_author,
    point_over_text,
    select_text_line_rects,
    select_text_with_string,
)
from .stamp import StampConfig, generate_stamp_pdf
from .theme_widgets import apply_combo_delegate

MIN_BOX_W_PT = 30.0
MIN_BOX_H_PT = 18.0
HANDLE_SIZE_PX = 10.0

_QT_FONT_FAMILY_MAP = {
    "sans": qt_font_family("sans"),
    "times": qt_font_family("times"),
    "serif": qt_font_family("serif"),
    "calligraphy": qt_font_family("calligraphy"),
    "calligraphy_brush": qt_font_family("calligraphy_brush"),
    "calligraphy_baroque": qt_font_family("calligraphy_baroque"),
    "mono": qt_font_family("mono"),
}


def _fitz_pixmap_to_qpixmap(pix: pymupdf.Pixmap, dpr: float) -> QPixmap:
    """Convert a PyMuPDF Pixmap (RGB or RGBA) to a HiDPI QPixmap."""
    fmt = (
        QImage.Format.Format_RGBA8888
        if pix.alpha
        else QImage.Format.Format_RGB888
    )
    qimg = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()
    qpix = QPixmap.fromImage(qimg)
    qpix.setDevicePixelRatio(dpr)
    return qpix


class _InlineLineEdit(QLineEdit):
    """Floating inline text box that cancels on Escape and commits on Enter/FocusOut."""

    committed = Signal(str)
    cancelled = Signal()
    tabPressed = Signal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._done = False
        self.returnPressed.connect(self._commit)

    def _commit(self) -> None:
        if self._done:
            return
        self._done = True
        self.committed.emit(self.text())

    def _cancel(self) -> None:
        if self._done:
            return
        self._done = True
        self.cancelled.emit()

    def event(self, ev: QEvent) -> bool:  # noqa: N802
        if ev.type() == QEvent.Type.KeyPress and isinstance(ev, QKeyEvent):
            if ev.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                direction = (
                    -1
                    if (
                        ev.key() == Qt.Key.Key_Backtab
                        or bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                    )
                    else 1
                )
                self._commit()
                self.tabPressed.emit(direction)
                ev.accept()
                return True
        return super().event(ev)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self._commit()


class _InlinePlainTextEdit(QPlainTextEdit):
    """Floating inline multi-line text box committing on Ctrl+Enter or focus loss."""

    committed = Signal(str)
    cancelled = Signal()
    tabPressed = Signal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._done = False

    def _commit(self) -> None:
        if self._done:
            return
        self._done = True
        self.committed.emit(self.toPlainText())

    def _cancel(self) -> None:
        if self._done:
            return
        self._done = True
        self.cancelled.emit()

    def event(self, ev: QEvent) -> bool:  # noqa: N802
        if ev.type() == QEvent.Type.KeyPress and isinstance(ev, QKeyEvent):
            if ev.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                direction = (
                    -1
                    if (
                        ev.key() == Qt.Key.Key_Backtab
                        or bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                    )
                    else 1
                )
                self._commit()
                self.tabPressed.emit(direction)
                ev.accept()
                return True
        return super().event(ev)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            return
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            self._commit()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self._commit()


class PdfPageCanvas(QWidget):
    """Displays one PDF page with fill-by-default, highlight/underline, and sign tools."""

    rectChanged = Signal(object)
    prescribedSigClicked = Signal(object)
    overlaysChanged = Signal()
    markupsChanged = Signal()
    shapesChanged = Signal()
    inksChanged = Signal()
    imagesChanged = Signal()
    commentsChanged = Signal()
    selectionChanged = Signal(object)
    elementClicked = Signal(object, QPoint)
    itemPropertiesRequested = Signal(object)
    formFieldChanged = Signal(int, object)
    formTabRequested = Signal(int, int)
    linkActivated = Signal(object)
    activated = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._page: Optional[pymupdf.Page] = None
        self._page_index: int = 0
        self._zoom: float = 1.25
        self._page_w_pt: float = 0.0
        self._page_h_pt: float = 0.0
        self._page_pixmap: Optional[QPixmap] = None
        self._rendered_zoom: float = 0.0

        self._mode: str = "select"  # "select" | "text" | "check" | "cross" | "highlight" | "underline" | "sign"

        # Signature box state
        self._sig_rect_pt: Optional[QRectF] = None
        self._stamp_config: Optional[StampConfig] = None
        self._stamp_pixmap: Optional[QPixmap] = None
        self._last_preview_ts: float = 0.0

        # Overlays, markups, shapes, inks, images, comments & form fields on current page
        self._overlays: list[TextOverlay] = []
        self._markups: list[MarkupAnnotation] = []
        self._shapes: list[ShapeAnnotation] = []
        self._inks: list[InkAnnotation] = []
        self._images: list[ImageAnnotation] = []
        self._comments: list[CommentAnnotation] = []
        self._image_pixmap_cache: dict[str, QPixmap] = {}
        self._pending_image_path: str = ""
        self._pending_image_bytes: bytes = b""
        self._pending_image_aspect: float = 1.5
        self._selected_item_id: Optional[str] = None
        self._selected_item_ids: set[str] = set()
        self._marquee_start_pt: Optional[QPointF] = None
        self._marquee_cur_pt: Optional[QPointF] = None
        self._marquee_base_ids: set[str] = set()
        self._multi_drag_orig: dict[str, tuple] = {}
        self._hovered_comment_id: Optional[str] = None
        self._hovered_markup_id: Optional[str] = None
        self._last_hover_ts: float = 0.0
        self._last_hover_pos: Optional[QPointF] = None
        self._form_fields: list[FormFieldInfo] = []
        self._sig_fields: list[SigFieldInfo] = []
        self._active_sig_field_name: Optional[str] = None
        self._dark_mode: bool = False
        self._page_words: Optional[list[tuple]] = None
        self._page_links: Optional[list[dict]] = None
        self._text_selection_rects: list[tuple[float, float, float, float]] = []
        self._text_selection_str: str = ""
        self._search_rects: list[tuple[float, float, float, float]] = []
        self._active_search_idx: int = -1

        # Default styles for newly created items
        self._text_font_family: str = "sans"
        self._text_font_size: float = 11.0
        self._text_color_rgb: tuple[float, float, float] = (0.06, 0.07, 0.10)
        self._mark_size_pt: float = 14.0
        self._mark_color_rgb: tuple[float, float, float] = (0.06, 0.07, 0.10)
        self._highlight_color_rgb: tuple[float, float, float] = (1.0, 0.92, 0.25)
        self._highlight_opacity: float = 0.35
        self._underline_color_rgb: tuple[float, float, float] = (0.82, 0.14, 0.18)
        self._strikeout_color_rgb: tuple[float, float, float] = (0.84, 0.14, 0.18)
        self._shape_kind: str = "rect"
        self._shape_color_rgb: tuple[float, float, float] = (0.85, 0.16, 0.20)
        self._shape_line_width: float = 2.0
        self._ink_color_rgb: tuple[float, float, float] = (0.09, 0.21, 0.48)
        self._ink_line_width: float = 2.2
        self._ink_opacity: float = 1.0
        self._comment_color_rgb: tuple[float, float, float] = (0.98, 0.82, 0.18)
        self._comment_author: str = ""

        self._inline_editor: Optional[QWidget] = None

        # Drag state
        self._drag_mode: Optional[str] = None
        self._drag_start_pt: Optional[QPointF] = None
        self._drag_cur_pt: Optional[QPointF] = None
        self._orig_rect_pt: Optional[QRectF] = None
        self._orig_ov_pos: Optional[tuple[float, float]] = None
        self._last_press_pt: Optional[QPointF] = None
        self._last_press_obj: object = None
        self._orig_shape_pts: Optional[tuple[float, float, float, float]] = None
        self._orig_ink_strokes: Optional[list[list[tuple[float, float]]]] = None
        self._image_resize_handle: Optional[str] = None
        self._active_ink_pts: list[tuple[float, float]] = []
        self._shape_shift: bool = False

    @property
    def page_index(self) -> int:
        return self._page_index

    @property
    def page_width_pt(self) -> float:
        return self._page_w_pt

    @property
    def page_height_pt(self) -> float:
        return self._page_h_pt

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        """Set active canvas interaction mode."""
        self._close_inline_editor()
        self._text_selection_rects = []
        self._text_selection_str = ""
        self._mode = mode
        if mode in ("sign", "check", "cross", "highlight", "underline", "strikeout", "shape", "ink", "image", "comment"):
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif mode == "text":
            self.setCursor(Qt.CursorShape.IBeamCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def set_text_style(
        self,
        font_family: str,
        font_size: float,
        color_rgb: tuple[float, float, float],
        apply_to_selected: bool = False,
    ) -> None:
        """Set default font/size/color for new overlays (and optionally update selected)."""
        self._text_font_family = font_family
        self._text_font_size = float(font_size)
        self._text_color_rgb = color_rgb
        if apply_to_selected and self._selected_item_id is not None:
            ov = self._find_overlay(self._selected_item_id)
            if ov is not None and ov.kind == "text":
                ov.font_family = font_family
                ov.font_size = float(font_size)
                ov.color_rgb = color_rgb
                self.overlaysChanged.emit()
        self.update()

    def set_mark_style(
        self,
        size_pt: float,
        color_rgb: tuple[float, float, float],
        apply_to_selected: bool = False,
    ) -> None:
        """Set default size and color for check/cross marks (and optionally update selected mark)."""
        self._mark_size_pt = float(size_pt)
        self._mark_color_rgb = color_rgb
        if apply_to_selected and self._selected_item_id is not None:
            ov = self._find_overlay(self._selected_item_id)
            if ov is not None and ov.kind in ("check", "cross"):
                ov.font_size = float(size_pt)
                ov.color_rgb = color_rgb
                self.overlaysChanged.emit()
        self.update()

    def set_markup_colors(
        self,
        highlight_rgb: tuple[float, float, float],
        underline_rgb: tuple[float, float, float],
        apply_to_selected: bool = False,
        strikeout_rgb: Optional[tuple[float, float, float]] = None,
    ) -> None:
        """Set highlight, underline, and strikethrough colors (optionally updating selected)."""
        self._highlight_color_rgb = highlight_rgb
        self._underline_color_rgb = underline_rgb
        if strikeout_rgb is not None:
            self._strikeout_color_rgb = strikeout_rgb
        if apply_to_selected and self._selected_item_id is not None:
            mk = self._find_markup(self._selected_item_id)
            if mk is not None and not self.is_markup_readonly(mk):
                if mk.kind == "highlight":
                    mk.color_rgb = highlight_rgb
                elif mk.kind == "strikeout":
                    mk.color_rgb = self._strikeout_color_rgb
                else:
                    mk.color_rgb = underline_rgb
                self.markupsChanged.emit()
        self.update()

    def set_highlight_opacity(
        self,
        opacity: float,
        apply_to_selected: bool = False,
    ) -> None:
        """Set default highlight opacity (0.10..0.90) and optionally update selected highlight."""
        op = max(0.10, min(0.90, float(opacity)))
        self._highlight_opacity = op
        if apply_to_selected and self._selected_item_id is not None:
            mk = self._find_markup(self._selected_item_id)
            if (
                mk is not None
                and mk.kind == "highlight"
                and not self.is_markup_readonly(mk)
            ):
                mk.opacity = op
                self.markupsChanged.emit()
        self.update()

    def set_ink_style(
        self,
        color_rgb: tuple[float, float, float],
        line_width: float,
        apply_to_selected: bool = False,
    ) -> None:
        """Set default ink pen color & width (optionally updating selected ink)."""
        self._ink_color_rgb = color_rgb
        self._ink_line_width = max(0.8, float(line_width))
        if apply_to_selected and self._selected_item_id is not None:
            ink = self._find_ink(self._selected_item_id)
            if ink is not None:
                ink.color_rgb = color_rgb
                ink.line_width = self._ink_line_width
                self.inksChanged.emit()
        self.update()

    def set_ink_opacity(
        self,
        opacity: float,
        apply_to_selected: bool = False,
    ) -> None:
        """Set default freehand ink opacity (0.10..1.0) and optionally update selected ink."""
        op = max(0.10, min(1.0, float(opacity)))
        self._ink_opacity = op
        if apply_to_selected and self._selected_item_id is not None:
            ink = self._find_ink(self._selected_item_id)
            if ink is not None:
                ink.opacity = op
                self.inksChanged.emit()
        self.update()

    def set_pending_image(
        self,
        image_path: str,
        image_bytes: bytes,
        aspect: float = 1.5,
    ) -> None:
        """Configure the image to be placed when clicking/dragging in 'image' mode."""
        self._pending_image_path = image_path
        self._pending_image_bytes = image_bytes
        self._pending_image_aspect = max(0.1, float(aspect))

    def set_page_overlays(self, overlays: list[TextOverlay]) -> None:
        """Bind the mutable list of TextOverlay objects for the active page."""
        self._overlays = overlays
        self.update()

    def set_page_markups(self, markups: list[MarkupAnnotation]) -> None:
        """Bind the mutable list of MarkupAnnotation objects for the active page."""
        self._markups = markups
        self.update()

    def set_page_shapes(self, shapes: list[ShapeAnnotation]) -> None:
        """Bind the mutable list of ShapeAnnotation objects for the active page."""
        self._shapes = shapes
        self.update()

    def set_page_inks(self, inks: list[InkAnnotation]) -> None:
        """Bind the mutable list of InkAnnotation objects for the active page."""
        self._inks = inks
        self.update()

    def set_page_images(self, images: list[ImageAnnotation]) -> None:
        """Bind the mutable list of ImageAnnotation objects for the active page."""
        self._images = images
        self.update()

    def set_page_comments(self, comments: list[CommentAnnotation]) -> None:
        """Bind the mutable list of CommentAnnotation objects for the active page."""
        self._comments = comments
        self.update()

    def set_shape_style(
        self,
        kind: str,
        color_rgb: tuple[float, float, float],
        line_width: float,
        apply_to_selected: bool = False,
    ) -> None:
        """Set default shape style (and optionally update selected shape)."""
        self._shape_kind = kind
        self._shape_color_rgb = color_rgb
        self._shape_line_width = float(line_width)
        if apply_to_selected and self._selected_item_id is not None:
            sh = self._find_shape(self._selected_item_id)
            if sh is not None:
                sh.color_rgb = color_rgb
                sh.line_width = float(line_width)
                self.shapesChanged.emit()
        self.update()

    def set_comment_author(self, author: str) -> None:
        """Set active reviewer username for comment authorship and read-only checks."""
        self._comment_author = (author or "").strip()
        self.update()

    def is_comment_readonly(self, cm: CommentAnnotation) -> bool:
        """Return True when a sticky-note comment belongs to another author."""
        return is_external_author(cm.author, self._comment_author)

    def is_markup_readonly(self, mk: MarkupAnnotation) -> bool:
        """Return True when a commented markup belongs to another author."""
        if not (mk.comment.strip() or mk.replies):
            return False
        return is_external_author(mk.author, self._comment_author)

    def reply_to_comment_by_id(self, item_id: str) -> bool:
        """Open a reply dialog for a sticky-note comment by ID."""
        cm = self._find_comment(item_id)
        if cm is None:
            return False
        return self._prompt_reply_to_comment(cm)

    def reply_to_markup_by_id(self, item_id: str) -> bool:
        """Open a reply dialog for a commented markup by ID."""
        mk = self._find_markup(item_id)
        if mk is None:
            return False
        return self._prompt_reply_to_markup(mk)

    def toggle_comment_resolved_by_id(self, item_id: str) -> bool:
        """Toggle resolved state on a sticky-note comment by ID."""
        cm = self._find_comment(item_id)
        if cm is None:
            return False
        cm.resolved = not cm.resolved
        self._selected_item_id = cm.id
        self.selectionChanged.emit(cm)
        self.commentsChanged.emit()
        self.update()
        return True

    def toggle_markup_resolved_by_id(self, item_id: str) -> bool:
        """Toggle resolved state on a commented markup by ID."""
        mk = self._find_markup(item_id)
        if mk is None:
            return False
        mk.resolved = not mk.resolved
        self._selected_item_id = mk.id
        self.selectionChanged.emit(mk)
        self.markupsChanged.emit()
        self.update()
        return True

    def set_comment_color(
        self,
        color_rgb: tuple[float, float, float],
        apply_to_selected: bool = False,
    ) -> None:
        """Set default sticky-note color (and optionally update selected comment)."""
        self._comment_color_rgb = color_rgb
        if apply_to_selected and self._selected_item_id is not None:
            cm = self._find_comment(self._selected_item_id)
            if cm is not None and not self.is_comment_readonly(cm):
                cm.color_rgb = color_rgb
                self.commentsChanged.emit()
        self.update()

    def set_search_highlights(
        self,
        rects: list[tuple[float, float, float, float]],
        active_index: int = -1,
    ) -> None:
        """Set text-search match highlights on this page."""
        self._search_rects = list(rects)
        self._active_search_idx = int(active_index)
        self.update()

    def get_page_overlays(self) -> list[TextOverlay]:
        return self._overlays

    def get_page_markups(self) -> list[MarkupAnnotation]:
        return self._markups

    def set_form_fields(self, fields: list[FormFieldInfo]) -> None:
        """Set detected AcroForm fields on the active page."""
        self._form_fields = fields
        self.update()

    def set_sig_fields(self, sig_fields: list[SigFieldInfo]) -> None:
        """Set detected unsigned prescribed signature fields on the active page."""
        self._sig_fields = sig_fields
        self.update()

    def get_active_sig_field_name(self) -> Optional[str]:
        """Return the prescribed signature field name if a prescribed box is active."""
        return self._active_sig_field_name

    def set_prescribed_sig_field(self, sf: SigFieldInfo) -> None:
        """Snap signature box cleanly to a prescribed signature field and preview it."""
        if self._page is None:
            return
        x0, y0, x1, y1 = sf.rect_pt
        qrect = QRectF(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
        self._active_sig_field_name = sf.field_name
        self._sig_rect_pt = self._clamp_rect(qrect)
        self._refresh_stamp_preview(force=True)
        self.rectChanged.emit(self.get_signature_rect_pt())
        self.update()

    def set_dark_mode(self, dark: bool) -> None:
        """Update canvas popup control theme (e.g. inline dropdown menus)."""
        self._dark_mode = bool(dark)

    def _sorted_text_form_fields(self) -> list[FormFieldInfo]:
        text_fields = [
            fld
            for fld in self._form_fields
            if fld.field_type == pymupdf.PDF_WIDGET_TYPE_TEXT
        ]
        return sorted(
            text_fields,
            key=lambda f: (round(f.rect_pt[1] / 12.0), f.rect_pt[0]),
        )

    def open_text_form_field_at(self, index: int = 0) -> bool:
        """Open the N-th sorted text form field on this page (supports -1 for last)."""
        sorted_fields = self._sorted_text_form_fields()
        if not sorted_fields:
            return False
        pos = len(sorted_fields) - 1 if index < 0 else min(index, len(sorted_fields) - 1)
        self._open_form_editor(sorted_fields[pos])
        return True

    def _navigate_form_field(self, current_xref: int, direction: int) -> None:
        sorted_fields = self._sorted_text_form_fields()
        cur_idx: Optional[int] = None
        for idx, fld in enumerate(sorted_fields):
            if fld.xref == current_xref:
                cur_idx = idx
                break
        if cur_idx is not None:
            nxt = cur_idx + direction
            if 0 <= nxt < len(sorted_fields):
                self._open_form_editor(sorted_fields[nxt])
                return
        self.formTabRequested.emit(self._page_index, direction)

    def _find_any_item(self, item_id: str) -> Optional[object]:
        return (
            self._find_overlay(item_id)
            or self._find_markup(item_id)
            or self._find_shape(item_id)
            or self._find_ink(item_id)
            or self._find_image(item_id)
            or self._find_comment(item_id)
        )

    def _set_single_selected_id(self, item_id: Optional[str]) -> None:
        self._selected_item_id = item_id
        self._selected_item_ids = {item_id} if item_id else set()

    def _all_selectable_items(self) -> list[object]:
        items: list[object] = []
        items.extend(self._overlays)
        items.extend(self._shapes)
        items.extend(self._inks)
        items.extend(self._images)
        items.extend(self._comments)
        items.extend(self._markups)
        return items

    def _item_bbox_pt(self, obj: object) -> Optional[QRectF]:
        if isinstance(obj, TextOverlay):
            return self._overlay_rect_pt(obj)
        if isinstance(obj, ShapeAnnotation):
            return self._shape_rect_pt(obj)
        if isinstance(obj, InkAnnotation):
            return self._ink_rect_pt(obj)
        if isinstance(obj, ImageAnnotation):
            return self._image_rect_pt(obj)
        if isinstance(obj, CommentAnnotation):
            return self._comment_rect_pt(obj)
        if isinstance(obj, MarkupAnnotation):
            return self._markup_rect_pt(obj)
        return None

    def _hit_test_top_item(self, pos_pt: QPointF) -> Optional[object]:
        return (
            self._hit_test_overlay(pos_pt)
            or self._hit_test_comment(pos_pt)
            or self._hit_test_shape(pos_pt)
            or self._hit_test_ink(pos_pt)
            or self._hit_test_image(pos_pt)
            or self._hit_test_markup(pos_pt)
        )

    def _items_in_rect_pt(self, rect_pt: QRectF) -> list[object]:
        norm = rect_pt.normalized()
        matched: list[object] = []
        for obj in self._all_selectable_items():
            bbox = self._item_bbox_pt(obj)
            if bbox is not None and norm.intersects(bbox):
                matched.append(obj)
        return matched

    def select_item(self, item_id: Optional[str]) -> None:
        """Select a page annotation by ID (or clear selection with None)."""
        self._set_single_selected_id(item_id)
        found: object = self._find_any_item(item_id) if item_id else None
        self.selectionChanged.emit(found)
        self.update()

    def delete_selected_item(self) -> bool:
        """Remove all currently selected overlays, markups, shapes, inks, images, or comments."""
        target_ids = set(self._selected_item_ids)
        if self._selected_item_id:
            target_ids.add(self._selected_item_id)
        if not target_ids:
            return False

        deleted = False

        before_ov = len(self._overlays)
        self._overlays[:] = [ov for ov in self._overlays if ov.id not in target_ids]
        if len(self._overlays) < before_ov:
            deleted = True
            self.overlaysChanged.emit()

        before_mk = len(self._markups)
        self._markups[:] = [
            mk
            for mk in self._markups
            if mk.id not in target_ids or self.is_markup_readonly(mk)
        ]
        if len(self._markups) < before_mk:
            deleted = True
            self.markupsChanged.emit()

        before_sh = len(self._shapes)
        self._shapes[:] = [sh for sh in self._shapes if sh.id not in target_ids]
        if len(self._shapes) < before_sh:
            deleted = True
            self.shapesChanged.emit()

        before_ink = len(self._inks)
        self._inks[:] = [ik for ik in self._inks if ik.id not in target_ids]
        if len(self._inks) < before_ink:
            deleted = True
            self.inksChanged.emit()

        removed_imgs = [im.id for im in self._images if im.id in target_ids]
        if removed_imgs:
            self._images[:] = [im for im in self._images if im.id not in target_ids]
            for img_id in removed_imgs:
                self._image_pixmap_cache.pop(img_id, None)
            deleted = True
            self.imagesChanged.emit()

        before_cm = len(self._comments)
        self._comments[:] = [
            cm
            for cm in self._comments
            if cm.id not in target_ids or self.is_comment_readonly(cm)
        ]
        if len(self._comments) < before_cm:
            deleted = True
            self.commentsChanged.emit()

        if deleted:
            self._set_single_selected_id(None)
            self.selectionChanged.emit(None)
            self.update()
        return deleted

    def delete_selected_overlay(self) -> bool:
        """Backward-compatible alias for delete_selected_item."""
        return self.delete_selected_item()

    def add_overlay(self, overlay: TextOverlay) -> None:
        """Programmatically append a TextOverlay to the active page and select it."""
        self._overlays.append(overlay)
        self._set_single_selected_id(overlay.id)
        self.selectionChanged.emit(overlay)
        self.overlaysChanged.emit()
        self.update()

    def add_markup(self, markup: MarkupAnnotation) -> None:
        """Programmatically append a MarkupAnnotation to the active page and select it."""
        self._markups.append(markup)
        self._set_single_selected_id(markup.id)
        self.selectionChanged.emit(markup)
        self.markupsChanged.emit()
        self.update()

    def add_shape(self, shape: ShapeAnnotation) -> None:
        """Programmatically append a ShapeAnnotation to the active page and select it."""
        self._shapes.append(shape)
        self._set_single_selected_id(shape.id)
        self.selectionChanged.emit(shape)
        self.shapesChanged.emit()
        self.update()

    def add_ink(self, ink: InkAnnotation) -> None:
        """Programmatically append an InkAnnotation to the active page and select it."""
        self._inks.append(ink)
        self._set_single_selected_id(ink.id)
        self.selectionChanged.emit(ink)
        self.inksChanged.emit()
        self.update()

    def add_image(self, image: ImageAnnotation) -> None:
        """Programmatically append an ImageAnnotation to the active page and select it."""
        self._images.append(image)
        self._set_single_selected_id(image.id)
        self.selectionChanged.emit(image)
        self.imagesChanged.emit()
        self.update()

    def add_comment(self, comment: CommentAnnotation) -> None:
        """Programmatically append a CommentAnnotation to the active page and select it."""
        self._comments.append(comment)
        self._set_single_selected_id(comment.id)
        self.selectionChanged.emit(comment)
        self.commentsChanged.emit()
        self.update()

    def select_comment(self, comment_id: str) -> Optional[CommentAnnotation]:
        """Select a comment on this page, emit selectionChanged, and repaint."""
        cm = self._find_comment(comment_id)
        if cm is None:
            return None
        self._close_inline_editor()
        self._text_selection_rects = []
        self._text_selection_str = ""
        self._set_single_selected_id(cm.id)
        self.selectionChanged.emit(cm)
        self.update()
        return cm

    def edit_comment_by_id(self, comment_id: str) -> None:
        """Open the edit dialog for a comment on this page."""
        cm = self._find_comment(comment_id)
        if cm is not None:
            self._prompt_edit_comment(cm)

    def select_markup(self, markup_id: str) -> Optional[MarkupAnnotation]:
        """Select a highlight/underline markup on this page, emit selectionChanged, and repaint."""
        mk = self._find_markup(markup_id)
        if mk is None:
            return None
        self._close_inline_editor()
        self._text_selection_rects = []
        self._text_selection_str = ""
        self._set_single_selected_id(mk.id)
        self.selectionChanged.emit(mk)
        self.update()
        return mk

    def edit_markup_comment_by_id(self, markup_id: str) -> None:
        """Open the comment dialog for a highlight or underline markup."""
        mk = self._find_markup(markup_id)
        if mk is not None:
            self._prompt_edit_markup_comment(mk)

    def ensure_rendered(self) -> None:
        """Rasterize the PDF page pixmap if not yet rendered at the current zoom."""
        if self._page is None:
            return
        if self._page_pixmap is None or abs(self._rendered_zoom - self._zoom) > 1e-4:
            self._render_page_pixmap()
            self.update()

    def refresh_page_render(self) -> None:
        """Force re-render of the current PyMuPDF page pixmap (e.g., after form edit)."""
        if self._page is not None:
            rect = self._page.rect
            self._page_w_pt = float(rect.width)
            self._page_h_pt = float(rect.height)
            self._page_words = None
            self._page_links = None
            self._render_page_pixmap()
            self.update()

    def set_page(
        self,
        page: Optional[pymupdf.Page],
        clear_box: bool = True,
        page_index: int = 0,
        render_now: bool = True,
    ) -> None:
        """Set the active PyMuPDF page and optionally defer rasterization."""
        self._close_inline_editor()
        self._page = page
        self._page_index = page_index
        self._set_single_selected_id(None)
        self._marquee_start_pt = None
        self._marquee_cur_pt = None
        self._marquee_base_ids.clear()
        self._multi_drag_orig.clear()
        self._page_words = None
        self._page_links = None
        self._text_selection_rects = []
        self._text_selection_str = ""
        if page is None:
            self._page_w_pt = 0.0
            self._page_h_pt = 0.0
            self._page_pixmap = None
            self._rendered_zoom = 0.0
            self._sig_rect_pt = None
            self._stamp_pixmap = None
            self._form_fields = []
            self._sig_fields = []
            self._active_sig_field_name = None
            self._search_rects = []
            self._active_search_idx = -1
            self.setFixedSize(400, 300)
            self.update()
            self.rectChanged.emit(None)
            return

        rect = page.rect
        self._page_w_pt = float(rect.width)
        self._page_h_pt = float(rect.height)
        self._page_pixmap = None
        self._rendered_zoom = 0.0
        self.setFixedSize(
            max(1, round(self._page_w_pt * self._zoom)),
            max(1, round(self._page_h_pt * self._zoom)),
        )

        if clear_box:
            self._sig_rect_pt = None
            self._stamp_pixmap = None
            self._active_sig_field_name = None
            self.rectChanged.emit(None)
        elif self._sig_rect_pt is not None:
            self._sig_rect_pt = self._clamp_rect(self._sig_rect_pt)

        if render_now:
            self._render_page_pixmap()
        self._refresh_stamp_preview(force=True)
        self.update()

    def release_pixmap(self) -> None:
        """Release the cached page pixmap cleanly without forcing an immediate repaint."""
        if self._page_pixmap is not None:
            self._page_pixmap = None
            self._rendered_zoom = 0.0

    def set_zoom(self, zoom: float, render_now: bool = True) -> None:
        """Set zoom factor (1.0 = 72 DPI / 100%) and resize immediately."""
        self._close_inline_editor()
        self._zoom = max(0.35, min(12.0, float(zoom)))
        if self._page is not None:
            self.setFixedSize(
                max(1, round(self._page_w_pt * self._zoom)),
                max(1, round(self._page_h_pt * self._zoom)),
            )
            if render_now:
                self._page_pixmap = None
                self._rendered_zoom = 0.0
                self._render_page_pixmap()
            self._refresh_stamp_preview(force=True)
            self.update()

    def set_stamp_config(self, config: Optional[StampConfig]) -> None:
        """Update stamp appearance settings and refresh live WYSIWYG preview."""
        self._stamp_config = config
        self._refresh_stamp_preview(force=True)
        self.update()

    def set_signature_rect_pt(
        self, rect: tuple[float, float, float, float] | None
    ) -> None:
        """Programmatically set the signature box in PDF points (visual top-left origin)."""
        if rect is None or self._page is None:
            self._sig_rect_pt = None
            self._stamp_pixmap = None
            self._active_sig_field_name = None
            self.rectChanged.emit(None)
            self.update()
            return

        x0, y0, x1, y1 = rect
        qrect = QRectF(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
        self._active_sig_field_name = None
        self._sig_rect_pt = self._clamp_rect(qrect)
        self._refresh_stamp_preview(force=True)
        self.rectChanged.emit(self.get_signature_rect_pt())
        self.update()

    def get_signature_rect_pt(self) -> tuple[float, float, float, float] | None:
        """Return the current signature rectangle in visual PDF points, or None."""
        if self._sig_rect_pt is None:
            return None
        r = self._sig_rect_pt
        if r.width() < MIN_BOX_W_PT or r.height() < MIN_BOX_H_PT:
            return None
        return (r.left(), r.top(), r.right(), r.bottom())

    # -------------------------------------------------------- Coordinate & Hit Helpers
    def _px_to_pt(self, val_px: float) -> float:
        return val_px / self._zoom

    def _rect_pt_to_px(self, r: QRectF) -> QRectF:
        return QRectF(
            r.left() * self._zoom,
            r.top() * self._zoom,
            r.width() * self._zoom,
            r.height() * self._zoom,
        )

    def _clamp_rect(self, r: QRectF) -> QRectF:
        w = max(MIN_BOX_W_PT, min(r.width(), self._page_w_pt))
        h = max(MIN_BOX_H_PT, min(r.height(), self._page_h_pt))
        x = max(0.0, min(r.left(), max(0.0, self._page_w_pt - w)))
        y = max(0.0, min(r.top(), max(0.0, self._page_h_pt - h)))
        return QRectF(x, y, w, h)

    def _overlay_qfont(self, ov: TextOverlay, scaled: bool = True) -> QFont:
        family = _QT_FONT_FAMILY_MAP.get(ov.font_family, _QT_FONT_FAMILY_MAP["sans"])
        font = QFont(family)
        font.setPixelSize(max(6, round(ov.font_size * (self._zoom if scaled else 1.0))))
        return font

    def _pdf_widget_qfont(self, fld: FormFieldInfo) -> QFont:
        tf = (fld.text_font or "Helv").lower()
        if "ti" in tf or "serif" in tf or "times" in tf:
            family = _QT_FONT_FAMILY_MAP["times"]
        elif "cour" in tf or "mono" in tf:
            family = _QT_FONT_FAMILY_MAP["mono"]
        else:
            family = _QT_FONT_FAMILY_MAP["sans"]
        eff_pt = (
            fld.text_fontsize
            if fld.text_fontsize > 0
            else min(11.0, max(8.5, (fld.rect_pt[3] - fld.rect_pt[1]) * 0.6))
        )
        font = QFont(family)
        font.setPixelSize(max(9, round(eff_pt * self._zoom)))
        return font

    def _overlay_rect_pt(self, ov: TextOverlay) -> QRectF:
        if ov.kind in ("check", "cross"):
            s = max(8.0, float(ov.font_size))
            return QRectF(ov.x_pt, ov.y_pt, s, s)
        font = self._overlay_qfont(ov, scaled=False)
        fm = QFontMetricsF(font)
        w = max(14.0, fm.horizontalAdvance(ov.text) + 4.0)
        h = max(ov.font_size * 1.25, fm.height())
        return QRectF(ov.x_pt, ov.y_pt, w, h)

    @staticmethod
    def _markup_rect_pt(mk: MarkupAnnotation) -> QRectF:
        x0 = min(mk.x0_pt, mk.x1_pt)
        x1 = max(mk.x0_pt, mk.x1_pt)
        if mk.kind == "underline":
            return QRectF(x0, mk.y1_pt - 6.0, max(6.0, x1 - x0), 10.0)
        y0 = min(mk.y0_pt, mk.y1_pt)
        y1 = max(mk.y0_pt, mk.y1_pt)
        return QRectF(x0, y0, max(6.0, x1 - x0), max(6.0, y1 - y0))

    def _find_overlay(self, item_id: str) -> Optional[TextOverlay]:
        for ov in self._overlays:
            if ov.id == item_id:
                return ov
        return None

    def _find_markup(self, item_id: str) -> Optional[MarkupAnnotation]:
        for mk in self._markups:
            if mk.id == item_id:
                return mk
        return None

    def _find_shape(self, item_id: str) -> Optional[ShapeAnnotation]:
        for sh in self._shapes:
            if sh.id == item_id:
                return sh
        return None

    def _find_ink(self, item_id: str) -> Optional[InkAnnotation]:
        for ik in self._inks:
            if ik.id == item_id:
                return ik
        return None

    def _find_image(self, item_id: str) -> Optional[ImageAnnotation]:
        for im in self._images:
            if im.id == item_id:
                return im
        return None

    def _find_comment(self, item_id: str) -> Optional[CommentAnnotation]:
        for cm in self._comments:
            if cm.id == item_id:
                return cm
        return None

    @staticmethod
    def _shape_rect_pt(sh: ShapeAnnotation) -> QRectF:
        x0 = min(sh.x0_pt, sh.x1_pt)
        x1 = max(sh.x0_pt, sh.x1_pt)
        y0 = min(sh.y0_pt, sh.y1_pt)
        y1 = max(sh.y0_pt, sh.y1_pt)
        return QRectF(x0, y0, max(6.0, x1 - x0), max(6.0, y1 - y0))

    @staticmethod
    def _ink_rect_pt(ink: InkAnnotation) -> QRectF:
        xs = [p[0] for st in ink.strokes for p in st]
        ys = [p[1] for st in ink.strokes for p in st]
        if not xs or not ys:
            return QRectF(0.0, 0.0, 8.0, 8.0)
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        return QRectF(x0, y0, max(8.0, x1 - x0), max(8.0, y1 - y0))

    @staticmethod
    def _image_rect_pt(im: ImageAnnotation) -> QRectF:
        x0 = min(im.x0_pt, im.x1_pt)
        x1 = max(im.x0_pt, im.x1_pt)
        y0 = min(im.y0_pt, im.y1_pt)
        y1 = max(im.y0_pt, im.y1_pt)
        return QRectF(x0, y0, max(12.0, x1 - x0), max(12.0, y1 - y0))

    @staticmethod
    def _comment_rect_pt(cm: CommentAnnotation) -> QRectF:
        return QRectF(cm.x_pt, cm.y_pt, 18.0, 18.0)

    def _get_page_words(self) -> list[tuple]:
        if self._page is None:
            return []
        if self._page_words is None:
            try:
                self._page_words = list(self._page.get_text("words"))
            except Exception:
                self._page_words = []
        return self._page_words

    def _get_page_links(self) -> list[dict]:
        if self._page is None:
            return []
        if self._page_links is None:
            try:
                self._page_links = list(self._page.get_links())
            except Exception:
                self._page_links = []
        return self._page_links

    def _hit_test_overlay(self, pos_pt: QPointF) -> Optional[TextOverlay]:
        for ov in reversed(self._overlays):
            if self._overlay_rect_pt(ov).adjusted(-3, -3, 3, 3).contains(pos_pt):
                return ov
        return None

    def _hit_test_markup(self, pos_pt: QPointF) -> Optional[MarkupAnnotation]:
        for mk in reversed(self._markups):
            for rx0, ry0, rx1, ry1 in mk.all_rects():
                r_x0, r_x1 = min(rx0, rx1), max(rx0, rx1)
                r_y0, r_y1 = min(ry0, ry1), max(ry0, ry1)
                if mk.kind == "underline":
                    rect = QRectF(r_x0, r_y1 - 5.0, max(1.0, r_x1 - r_x0), 9.0)
                elif mk.kind == "strikeout":
                    y_mid = (r_y0 + r_y1) * 0.5
                    rect = QRectF(r_x0, y_mid - 5.0, max(1.0, r_x1 - r_x0), 10.0)
                else:
                    rect = QRectF(r_x0, r_y0, max(1.0, r_x1 - r_x0), max(6.0, r_y1 - r_y0))
                if rect.adjusted(-2.0, -2.0, 2.0, 2.0).contains(pos_pt):
                    return mk
        return None

    def _hit_test_shape(self, pos_pt: QPointF) -> Optional[ShapeAnnotation]:
        for sh in reversed(self._shapes):
            if self._shape_rect_pt(sh).adjusted(-4, -4, 4, 4).contains(pos_pt):
                return sh
        return None

    def _hit_test_ink(self, pos_pt: QPointF) -> Optional[InkAnnotation]:
        for ik in reversed(self._inks):
            if self._ink_rect_pt(ik).adjusted(-4, -4, 4, 4).contains(pos_pt):
                return ik
        return None

    def _hit_test_image(self, pos_pt: QPointF) -> Optional[ImageAnnotation]:
        for im in reversed(self._images):
            if self._image_rect_pt(im).adjusted(-3, -3, 3, 3).contains(pos_pt):
                return im
        return None

    def _hit_test_comment(self, pos_pt: QPointF) -> Optional[CommentAnnotation]:
        for cm in reversed(self._comments):
            if self._comment_rect_pt(cm).adjusted(-3, -3, 3, 3).contains(pos_pt):
                return cm
        return None

    def _hit_test_link(self, pos_pt: QPointF) -> Optional[dict]:
        for lnk in self._get_page_links():
            fr = lnk.get("from")
            if fr is None:
                continue
            r = pymupdf.Rect(fr)
            if QRectF(r.x0, r.y0, r.width, r.height).contains(pos_pt):
                return lnk
        return None

    def _hit_test_form_field(self, pos_pt: QPointF) -> Optional[FormFieldInfo]:
        for fld in self._form_fields:
            x0, y0, x1, y1 = fld.rect_pt
            if QRectF(x0, y0, x1 - x0, y1 - y0).contains(pos_pt):
                return fld
        return None

    def _hit_test_sig_field(self, pos_pt: QPointF) -> Optional[SigFieldInfo]:
        for sf in self._sig_fields:
            if sf.is_signed:
                continue
            x0, y0, x1, y1 = sf.rect_pt
            if QRectF(x0, y0, x1 - x0, y1 - y0).contains(pos_pt):
                return sf
        return None

    # -------------------------------------------------------- Inline Editors
    def _close_inline_editor(self) -> None:
        if self._inline_editor is not None:
            ed = self._inline_editor
            self._inline_editor = None
            if hasattr(ed, "_done"):
                setattr(ed, "_done", True)
            ed.hide()
            ed.deleteLater()

    def commit_active_editors(self) -> None:
        """Commit any open inline text or form editor before saving or signing."""
        ed = self._inline_editor
        if ed is not None and hasattr(ed, "_commit"):
            try:
                ed._commit()
            except Exception:
                pass
        self._close_inline_editor()

    def _open_text_editor(
        self,
        pos_pt: QPointF,
        existing: Optional[TextOverlay] = None,
    ) -> None:
        self._close_inline_editor()
        ed = _InlineLineEdit(self)
        if existing is not None:
            font = self._overlay_qfont(existing, scaled=True)
        else:
            family = _QT_FONT_FAMILY_MAP.get(self._text_font_family, "Liberation Sans")
            font = QFont(family)
            font.setPixelSize(max(6, round(self._text_font_size * self._zoom)))
        ed.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        ed.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,240); border: 1.5px solid #2563eb; "
            "border-radius: 3px; padding: 0px 2px; color: #0f172a; }"
        )
        ed.setFont(font)
        fm = QFontMetricsF(font)
        x_px = round(pos_pt.x() * self._zoom) - 2
        y_px = round(pos_pt.y() * self._zoom) - 1
        w_px = max(140, min(300, self.width() - x_px - 6))
        h_px = max(18, round(fm.height()) + 4)
        ed.setGeometry(
            max(2, min(x_px, max(2, self.width() - w_px))),
            max(2, min(y_px, max(2, self.height() - h_px))),
            w_px,
            h_px,
        )

        if existing is not None:
            ed.setText(existing.text)
            ed.selectAll()

        def on_commit(val: str) -> None:
            clean = val.strip()
            self._close_inline_editor()
            if existing is not None:
                if clean:
                    existing.text = clean
                    self._selected_item_id = existing.id
                    self.selectionChanged.emit(existing)
                    self.overlaysChanged.emit()
                else:
                    self._overlays[:] = [o for o in self._overlays if o.id != existing.id]
                    self._selected_item_id = None
                    self.selectionChanged.emit(None)
                    self.overlaysChanged.emit()
            elif clean:
                ov = TextOverlay(
                    id=uuid.uuid4().hex[:10],
                    page_index=self._page_index,
                    x_pt=pos_pt.x(),
                    y_pt=pos_pt.y(),
                    text=clean,
                    font_family=self._text_font_family,
                    font_size=self._text_font_size,
                    color_rgb=self._text_color_rgb,
                    kind="text",
                )
                self.add_overlay(ov)
            self.update()

        ed.committed.connect(on_commit)
        ed.cancelled.connect(self._close_inline_editor)
        self._inline_editor = ed
        ed.show()
        ed.setFocus()

    def _open_form_editor(self, fld: FormFieldInfo) -> None:
        self._close_inline_editor()
        x0, y0, x1, y1 = fld.rect_pt
        box_px = self._rect_pt_to_px(QRectF(x0, y0, x1 - x0, y1 - y0)).toRect()

        if fld.field_type in (
            pymupdf.PDF_WIDGET_TYPE_CHECKBOX,
            pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON,
        ):
            cur = fld.value
            is_checked = bool(cur) and str(cur).lower() not in ("off", "false", "no", "0", "")
            self.formFieldChanged.emit(fld.xref, not is_checked)
            return

        if fld.field_type in (
            pymupdf.PDF_WIDGET_TYPE_COMBOBOX,
            pymupdf.PDF_WIDGET_TYPE_LISTBOX,
        ) and fld.choices:
            combo = QComboBox(self)
            apply_combo_delegate(combo, self._dark_mode)
            combo.addItems(fld.choices)
            if fld.value is not None and str(fld.value) in fld.choices:
                combo.setCurrentText(str(fld.value))
            combo.setGeometry(box_px.adjusted(-1, -1, 1, 1))

            def on_choice(text: str) -> None:
                self._close_inline_editor()
                self.formFieldChanged.emit(fld.xref, text)

            combo.textActivated.connect(on_choice)
            self._inline_editor = combo
            combo.show()
            combo.setFocus()
            combo.showPopup()
            return

        font = self._pdf_widget_qfont(fld)
        if fld.is_multiline or (y1 - y0) > 36.0:
            ed_multi = _InlinePlainTextEdit(self)
            ed_multi.setStyleSheet(
                "QPlainTextEdit { background: #ffffff; border: 1.5px solid #2563eb; "
                "padding: 2px 3px; color: #0f172a; }"
            )
            ed_multi.setFont(font)
            ed_multi.setGeometry(
                box_px.x(),
                box_px.y(),
                max(80, box_px.width()),
                max(40, box_px.height()),
            )
            if fld.value is not None:
                ed_multi.setPlainText(str(fld.value))

            def on_commit_multi(val: str) -> None:
                self._close_inline_editor()
                self.formFieldChanged.emit(fld.xref, val)

            ed_multi.committed.connect(on_commit_multi)
            ed_multi.cancelled.connect(self._close_inline_editor)
            ed_multi.tabPressed.connect(
                lambda d, xr=fld.xref: self._navigate_form_field(xr, d)
            )
            self._inline_editor = ed_multi
            ed_multi.show()
            ed_multi.setFocus()
            return

        ed = _InlineLineEdit(self)
        ed.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        ed.setStyleSheet(
            "QLineEdit { background: #ffffff; border: 1.5px solid #2563eb; "
            "padding: 1px 3px; color: #0f172a; }"
        )
        ed.setFont(font)
        ed.setGeometry(
            box_px.x(),
            box_px.y(),
            max(60, box_px.width()),
            max(22, box_px.height()),
        )
        if fld.value is not None:
            ed.setText(str(fld.value))
            ed.selectAll()

        def on_commit(val: str) -> None:
            self._close_inline_editor()
            self.formFieldChanged.emit(fld.xref, val)

        ed.committed.connect(on_commit)
        ed.cancelled.connect(self._close_inline_editor)
        ed.tabPressed.connect(lambda d, xr=fld.xref: self._navigate_form_field(xr, d))
        self._inline_editor = ed
        ed.show()
        ed.setFocus()

    # -------------------------------------------------------- Rendering
    def _render_page_pixmap(self) -> None:
        if self._page is None:
            return
        dpr = max(1.0, float(self.devicePixelRatioF()))
        scale = self._zoom * dpr
        max_dim_pt = max(1.0, float(self._page_w_pt), float(self._page_h_pt))
        if max_dim_pt * scale > 8192.0:
            scale = 8192.0 / max_dim_pt
        pix = self._page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        widget_w = max(1, round(self._page_w_pt * self._zoom))
        widget_h = max(1, round(self._page_h_pt * self._zoom))
        eff_dpr = max(0.25, float(pix.width) / max(1.0, float(widget_w)))
        self._page_pixmap = _fitz_pixmap_to_qpixmap(pix, eff_dpr)
        self._rendered_zoom = self._zoom

        self.setFixedSize(widget_w, widget_h)

    def _refresh_stamp_preview(self, force: bool = False) -> None:
        if (
            self._sig_rect_pt is None
            or self._stamp_config is None
            or self._sig_rect_pt.width() < MIN_BOX_W_PT
            or self._sig_rect_pt.height() < MIN_BOX_H_PT
        ):
            self._stamp_pixmap = None
            return

        now = time.monotonic()
        if not force and (now - self._last_preview_ts) < 0.035:
            return
        self._last_preview_ts = now

        w_pt = self._sig_rect_pt.width()
        h_pt = self._sig_rect_pt.height()
        stamp_bytes = generate_stamp_pdf(w_pt, h_pt, self._stamp_config)

        dpr = max(1.0, float(self.devicePixelRatioF()))
        scale = self._zoom * dpr
        with pymupdf.open(stream=stamp_bytes, filetype="pdf") as stamp_doc:
            pix = stamp_doc[0].get_pixmap(
                matrix=pymupdf.Matrix(scale, scale), alpha=True
            )
            self._stamp_pixmap = _fitz_pixmap_to_qpixmap(pix, dpr)

    def _handle_rect_px(self, box_px: QRectF) -> QRectF:
        return QRectF(
            box_px.right() - HANDLE_SIZE_PX,
            box_px.bottom() - HANDLE_SIZE_PX,
            HANDLE_SIZE_PX,
            HANDLE_SIZE_PX,
        )

    @staticmethod
    def _image_handle_rects_px(box_px: QRectF) -> dict[str, QRectF]:
        """Return 8 handle rects (4 corners + 4 edge midpoints) around an image box."""
        hs = 8.0
        half = hs * 0.5
        l, t, r, b = box_px.left(), box_px.top(), box_px.right(), box_px.bottom()
        cx = (l + r) * 0.5
        cy = (t + b) * 0.5
        return {
            "nw": QRectF(l - half, t - half, hs, hs),
            "n": QRectF(cx - half, t - half, hs, hs),
            "ne": QRectF(r - half, t - half, hs, hs),
            "e": QRectF(r - half, cy - half, hs, hs),
            "se": QRectF(r - half, b - half, hs, hs),
            "s": QRectF(cx - half, b - half, hs, hs),
            "sw": QRectF(l - half, b - half, hs, hs),
            "w": QRectF(l - half, cy - half, hs, hs),
        }

    def _hit_test_image_handle(
        self, im: ImageAnnotation, pos_px: QPointF
    ) -> Optional[str]:
        """Return handle name ('nw','n','ne','e','se','s','sw','w') under pos_px, or None."""
        box_px = self._rect_pt_to_px(self._image_rect_pt(im))
        for name, hrect in self._image_handle_rects_px(box_px).items():
            if hrect.adjusted(-4, -4, 4, 4).contains(pos_px):
                return name
        return None

    @staticmethod
    def _cursor_for_image_handle(handle: str) -> Qt.CursorShape:
        if handle in ("nw", "se"):
            return Qt.CursorShape.SizeFDiagCursor
        if handle in ("ne", "sw"):
            return Qt.CursorShape.SizeBDiagCursor
        if handle in ("n", "s"):
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.SizeHorCursor

    def _compute_resized_image_rect(
        self,
        orig_pts: tuple[float, float, float, float],
        handle: str,
        pos_pt: QPointF,
        free_aspect: bool = False,
    ) -> tuple[float, float, float, float]:
        """Compute new (x0, y0, x1, y1) for 8-handle image scaling.

        - Edge handles ('n','s','w','e'): scale vertically or horizontally only.
        - Corner handles ('nw','ne','sw','se'): scale proportionally by default,
          or freely diagonally when free_aspect=True (Shift held).
        """
        ox0, oy0, ox1, oy1 = orig_pts
        l, r = min(ox0, ox1), max(ox0, ox1)
        t, b = min(oy0, oy1), max(oy0, oy1)
        ow = max(12.0, r - l)
        oh = max(12.0, b - t)
        min_s = 16.0

        if handle == "n":
            nt = max(0.0, min(pos_pt.y(), b - min_s))
            return (l, nt, r, b)
        if handle == "s":
            nb = min(self._page_h_pt, max(pos_pt.y(), t + min_s))
            return (l, t, r, nb)
        if handle == "w":
            nl = max(0.0, min(pos_pt.x(), r - min_s))
            return (nl, t, r, b)
        if handle == "e":
            nr = min(self._page_w_pt, max(pos_pt.x(), l + min_s))
            return (l, t, nr, b)

        # Corner handles
        if handle == "se":
            ax, ay, sx, sy = l, t, 1.0, 1.0
            max_w, max_h = max(min_s, self._page_w_pt - l), max(min_s, self._page_h_pt - t)
        elif handle == "sw":
            ax, ay, sx, sy = r, t, -1.0, 1.0
            max_w, max_h = max(min_s, r), max(min_s, self._page_h_pt - t)
        elif handle == "ne":
            ax, ay, sx, sy = l, b, 1.0, -1.0
            max_w, max_h = max(min_s, self._page_w_pt - l), max(min_s, b)
        else:  # "nw"
            ax, ay, sx, sy = r, b, -1.0, -1.0
            max_w, max_h = max(min_s, r), max(min_s, b)

        dw = max(min_s, (pos_pt.x() - ax) * sx)
        dh = max(min_s, (pos_pt.y() - ay) * sy)
        if free_aspect:
            nw = min(max_w, dw)
            nh = min(max_h, dh)
        else:
            # Project drag delta onto aspect diagonal for smooth proportional scaling
            scale = (dw * ow + dh * oh) / (ow * ow + oh * oh)
            min_scale = max(min_s / ow, min_s / oh)
            max_scale = min(max_w / ow, max_h / oh)
            scale = max(min_scale, min(scale, max_scale))
            nw = ow * scale
            nh = oh * scale

        x_end = ax + sx * nw
        y_end = ay + sy * nh
        return (min(ax, x_end), min(ay, y_end), max(ax, x_end), max(ay, y_end))

    # -------------------------------------------------------- Input Events
    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if self._inline_editor is None:
            if event.matches(QKeySequence.StandardKey.Copy) and self._text_selection_str:
                QApplication.clipboard().setText(self._text_selection_str)
                return
            if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                if self.delete_selected_item():
                    event.accept()
                    return
                if self._sig_rect_pt is not None:
                    self.set_signature_rect_pt(None)
                    event.accept()
                    return
        super().keyPressEvent(event)

    def _build_context_menu(self) -> QMenu:
        """Build an explicitly themed QMenu that never inherits transparent parent backgrounds."""
        menu = QMenu(self)
        if self._dark_mode:
            bg, fg, border, sel = "#1e1e20", "#e4e4e7", "#3f3f46", "#3b82f6"
        else:
            bg, fg, border, sel = "#ffffff", "#0f172a", "#cbd5e1", "#2563eb"
        menu.setStyleSheet(
            f"QMenu {{ background-color: {bg}; color: {fg}; border: 1px solid {border}; padding: 4px; }} "
            f"QMenu::item {{ padding: 5px 14px; border-radius: 5px; background-color: transparent; color: {fg}; }} "
            f"QMenu::item:selected {{ background-color: {sel}; color: #ffffff; }} "
            f"QMenu::separator {{ height: 1px; background: {border}; margin: 4px 8px; }}"
        )
        return menu

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._page is None or event.button() != Qt.MouseButton.LeftButton:
            return
        pos_px = event.position()
        pos_pt = QPointF(self._px_to_pt(pos_px.x()), self._px_to_pt(pos_px.y()))
        cm = self._hit_test_comment(pos_pt)
        if cm is not None:
            self._selected_item_id = cm.id
            self.selectionChanged.emit(cm)
            self._prompt_edit_comment(cm)
            return
        ov = self._hit_test_overlay(pos_pt)
        if ov is not None:
            self._selected_item_id = ov.id
            self.selectionChanged.emit(ov)
            self.itemPropertiesRequested.emit(ov)
            self.update()
            if ov.kind == "text":
                self._open_text_editor(QPointF(ov.x_pt, ov.y_pt), existing=ov)
            return
        sh = self._hit_test_shape(pos_pt)
        if sh is not None:
            self._selected_item_id = sh.id
            self.selectionChanged.emit(sh)
            self.itemPropertiesRequested.emit(sh)
            self.update()
            return
        ik = self._hit_test_ink(pos_pt)
        if ik is not None:
            self._selected_item_id = ik.id
            self.selectionChanged.emit(ik)
            self.itemPropertiesRequested.emit(ik)
            self.update()
            return
        mk = self._hit_test_markup(pos_pt)
        if mk is not None:
            self._selected_item_id = mk.id
            self.selectionChanged.emit(mk)
            if self.is_markup_readonly(mk):
                self._prompt_reply_to_markup(mk)
                return
            self.itemPropertiesRequested.emit(mk)
            self.update()
            return

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802
        if self._page is None:
            return
        pos_px = event.position() if hasattr(event, "position") else event.pos()
        pos_pt = QPointF(self._px_to_pt(pos_px.x()), self._px_to_pt(pos_px.y()))
        cm = self._hit_test_comment(pos_pt)
        if cm is not None:
            self._selected_item_id = cm.id
            self.selectionChanged.emit(cm)
            self.update()
            menu = self._build_context_menu()
            readonly = self.is_comment_readonly(cm)
            if readonly:
                act_ro = menu.addAction(f"Read-only ({cm.author})")
                act_ro.setEnabled(False)
                menu.addSeparator()
            act_edit = None if readonly else menu.addAction("Edit Comment...")
            act_reply = menu.addAction("Reply...")
            act_resolve = menu.addAction("Reopen" if cm.resolved else "Mark Resolved")
            act_copy = menu.addAction("Copy Text")
            act_style = None if readonly else menu.addAction("Style / Color...")
            act_del = None
            if not readonly:
                menu.addSeparator()
                act_del = menu.addAction("Delete Comment")
            chosen = menu.exec(event.globalPos())
            if chosen is not None:
                if act_edit is not None and chosen is act_edit:
                    self._prompt_edit_comment(cm)
                elif chosen is act_reply:
                    self._prompt_reply_to_comment(cm)
                elif chosen is act_resolve:
                    self.toggle_comment_resolved_by_id(cm.id)
                elif chosen is act_copy:
                    QApplication.clipboard().setText(cm.text)
                elif act_style is not None and chosen is act_style:
                    self.itemPropertiesRequested.emit(cm)
                elif act_del is not None and chosen is act_del:
                    self._comments[:] = [c for c in self._comments if c.id != cm.id]
                    self._selected_item_id = None
                    self.selectionChanged.emit(None)
                    self.commentsChanged.emit()
                    self.update()
            event.accept()
            return
        ov = self._hit_test_overlay(pos_pt)
        if ov is not None:
            self._selected_item_id = ov.id
            self.selectionChanged.emit(ov)
            self.update()
            menu = self._build_context_menu()
            act_edit_txt = menu.addAction("Edit Text...") if ov.kind == "text" else None
            act_style = menu.addAction("Style / Properties...")
            menu.addSeparator()
            del_lbl = {
                "text": "Delete Text",
                "check": "Delete Checkmark",
                "cross": "Delete Cross",
            }.get(ov.kind, "Delete Mark")
            act_del = menu.addAction(del_lbl)
            chosen = menu.exec(event.globalPos())
            if act_edit_txt is not None and chosen is act_edit_txt:
                self._open_text_editor(QPointF(ov.x_pt, ov.y_pt), existing=ov)
            elif chosen is act_style:
                self.itemPropertiesRequested.emit(ov)
            elif chosen is act_del:
                self._overlays[:] = [o for o in self._overlays if o.id != ov.id]
                self._selected_item_id = None
                self.selectionChanged.emit(None)
                self.overlaysChanged.emit()
                self.update()
            event.accept()
            return
        sh = self._hit_test_shape(pos_pt)
        if sh is not None:
            self._selected_item_id = sh.id
            self.selectionChanged.emit(sh)
            self.update()
            menu = self._build_context_menu()
            act_style = menu.addAction("Style / Color...")
            menu.addSeparator()
            act_del = menu.addAction("Delete Shape")
            chosen = menu.exec(event.globalPos())
            if chosen is act_style:
                self.itemPropertiesRequested.emit(sh)
            elif chosen is act_del:
                self._shapes[:] = [s for s in self._shapes if s.id != sh.id]
                self._selected_item_id = None
                self.selectionChanged.emit(None)
                self.shapesChanged.emit()
                self.update()
            event.accept()
            return
        ik = self._hit_test_ink(pos_pt)
        if ik is not None:
            self._selected_item_id = ik.id
            self.selectionChanged.emit(ik)
            self.update()
            menu = self._build_context_menu()
            act_style = menu.addAction("Style / Color...")
            menu.addSeparator()
            act_del = menu.addAction("Delete Ink Drawing")
            chosen = menu.exec(event.globalPos())
            if chosen is act_style:
                self.itemPropertiesRequested.emit(ik)
            elif chosen is act_del:
                self._inks[:] = [x for x in self._inks if x.id != ik.id]
                self._selected_item_id = None
                self.selectionChanged.emit(None)
                self.inksChanged.emit()
                self.update()
            event.accept()
            return
        im = self._hit_test_image(pos_pt)
        if im is not None:
            self._selected_item_id = im.id
            self.selectionChanged.emit(im)
            self.update()
            menu = self._build_context_menu()
            act_del = menu.addAction("Delete Image")
            chosen = menu.exec(event.globalPos())
            if chosen is act_del:
                self._images[:] = [x for x in self._images if x.id != im.id]
                self._image_pixmap_cache.pop(im.id, None)
                self._selected_item_id = None
                self.selectionChanged.emit(None)
                self.imagesChanged.emit()
                self.update()
            event.accept()
            return
        mk = self._hit_test_markup(pos_pt)
        if mk is not None:
            self._selected_item_id = mk.id
            self.selectionChanged.emit(mk)
            self.update()
            menu = self._build_context_menu()
            has_note = bool(mk.comment.strip() or mk.replies)
            readonly = self.is_markup_readonly(mk)
            if readonly:
                act_ro = menu.addAction(f"Read-only ({mk.author})")
                act_ro.setEnabled(False)
                menu.addSeparator()
            act_edit = (
                None
                if readonly
                else menu.addAction("Edit Comment..." if has_note else "Add Comment...")
            )
            act_reply = menu.addAction("Reply...") if has_note else None
            act_resolve = (
                menu.addAction("Reopen" if mk.resolved else "Mark Resolved")
                if has_note
                else None
            )
            act_copy = menu.addAction("Copy Text") if (has_note and mk.comment.strip()) else None
            act_remove_note = (
                menu.addAction("Remove Comment")
                if (has_note and not readonly)
                else None
            )
            act_style = None if readonly else menu.addAction("Style / Color...")
            act_del = None
            if not readonly:
                menu.addSeparator()
                del_mk_lbl = {
                    "highlight": "Delete Highlight",
                    "underline": "Delete Underline",
                    "strikeout": "Delete Strikethrough",
                }.get(mk.kind, "Delete Markup")
                act_del = menu.addAction(del_mk_lbl)
            chosen = menu.exec(event.globalPos())
            if chosen is not None:
                if act_edit is not None and chosen is act_edit:
                    self._prompt_edit_markup_comment(mk)
                elif act_reply is not None and chosen is act_reply:
                    self._prompt_reply_to_markup(mk)
                elif act_resolve is not None and chosen is act_resolve:
                    self.toggle_markup_resolved_by_id(mk.id)
                elif act_copy is not None and chosen is act_copy:
                    QApplication.clipboard().setText(mk.comment)
                elif act_remove_note is not None and chosen is act_remove_note:
                    mk.comment = ""
                    mk.author = ""
                    mk.resolved = False
                    mk.replies.clear()
                    self.selectionChanged.emit(mk)
                    self.markupsChanged.emit()
                    self.update()
                elif act_style is not None and chosen is act_style:
                    self.itemPropertiesRequested.emit(mk)
                elif act_del is not None and chosen is act_del:
                    self._markups[:] = [m for m in self._markups if m.id != mk.id]
                    self._selected_item_id = None
                    self.selectionChanged.emit(None)
                    self.markupsChanged.emit()
                    self.update()
            event.accept()
            return
        super().contextMenuEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        if self._hovered_comment_id is not None or self._hovered_markup_id is not None:
            self._hovered_comment_id = None
            self._hovered_markup_id = None
            self.update()
        super().leaveEvent(event)

    def _build_comment_dialog(
        self, title: str, initial_text: str = "", quote_preview: str = ""
    ) -> tuple[QDialog, QPlainTextEdit]:
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        quote_lbl: Optional[QLabel] = None
        clean_quote = " ".join(quote_preview.split()).strip()
        if clean_quote:
            if len(clean_quote) > 140:
                clean_quote = clean_quote[:137] + "..."
            quote_lbl = QLabel(f'“{clean_quote}”')
            quote_lbl.setWordWrap(True)
            lay.addWidget(quote_lbl)

        lbl = QLabel("Comment note:")
        lay.addWidget(lbl)

        editor = QPlainTextEdit(dlg)
        editor.setPlainText(initial_text)
        editor.setMinimumSize(360, 130)
        lay.addWidget(editor, stretch=1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dlg,
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)

        if self._dark_mode:
            win_bg, inp_bg, fg, border, focus, q_fg = (
                "#141416",
                "#1e1e20",
                "#e4e4e7",
                "#3f3f46",
                "#3b82f6",
                "#a1a1aa",
            )
        else:
            win_bg, inp_bg, fg, border, focus, q_fg = (
                "#f8fafc",
                "#ffffff",
                "#0f172a",
                "#cbd5e1",
                "#2563eb",
                "#475569",
            )
        if quote_lbl is not None:
            quote_lbl.setStyleSheet(
                f"color: {q_fg}; font-style: italic; background: transparent; padding: 2px 0px;"
            )
        dlg.setStyleSheet(
            f"QDialog {{ background-color: {win_bg}; color: {fg}; }} "
            f"QLabel {{ color: {fg}; background: transparent; }} "
            f"QPushButton {{ background-color: {inp_bg}; color: {fg}; border: 1px solid {border}; "
            f"border-radius: 6px; padding: 5px 12px; min-width: 72px; }} "
            f"QPushButton:hover {{ border-color: {focus}; }}"
        )
        editor.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {inp_bg}; color: {fg}; "
            f"border: 1px solid {border}; border-radius: 6px; padding: 6px; "
            f"selection-background-color: {focus}; selection-color: #ffffff; }}"
        )
        dlg.resize(400, 250 if quote_lbl is not None else 230)
        editor.setFocus()
        return dlg, editor

    def _run_comment_dialog(
        self, title: str, initial_text: str = "", quote_preview: str = ""
    ) -> tuple[str, bool]:
        dlg, editor = self._build_comment_dialog(title, initial_text, quote_preview=quote_preview)
        ok = dlg.exec() == QDialog.DialogCode.Accepted
        return editor.toPlainText(), ok

    def _prompt_new_comment(self, pos_pt: QPointF) -> None:
        text, ok = self._run_comment_dialog("Add Comment")
        clean = text.strip()
        if ok and clean:
            cm = CommentAnnotation(
                id=uuid.uuid4().hex[:10],
                page_index=self._page_index,
                x_pt=max(0.0, min(pos_pt.x() - 9.0, max(0.0, self._page_w_pt - 18.0))),
                y_pt=max(0.0, min(pos_pt.y() - 9.0, max(0.0, self._page_h_pt - 18.0))),
                text=clean,
                color_rgb=self._comment_color_rgb,
                author=self._comment_author,
            )
            self.add_comment(cm)

    def _prompt_edit_comment(self, cm: CommentAnnotation) -> None:
        if self.is_comment_readonly(cm):
            self._prompt_reply_to_comment(cm)
            return
        text, ok = self._run_comment_dialog("Edit Comment", cm.text)
        if not ok:
            return
        clean = text.strip()
        if clean:
            cm.text = clean
            if not cm.author and self._comment_author:
                cm.author = self._comment_author
            self._selected_item_id = cm.id
            self.selectionChanged.emit(cm)
            self.commentsChanged.emit()
            self.update()
        else:
            self._comments[:] = [c for c in self._comments if c.id != cm.id]
            self._selected_item_id = None
            self.selectionChanged.emit(None)
            self.commentsChanged.emit()
            self.update()

    def _prompt_edit_markup_comment(self, mk: MarkupAnnotation) -> None:
        if self.is_markup_readonly(mk):
            self._prompt_reply_to_markup(mk)
            return
        title = (
            "Edit Highlight / Underline Comment"
            if mk.comment.strip()
            else "Add Comment to Highlight / Underline"
        )
        text, ok = self._run_comment_dialog(
            title, mk.comment, quote_preview=mk.quoted_text
        )
        if not ok:
            return
        mk.comment = text.strip()
        if mk.comment and not mk.author and self._comment_author:
            mk.author = self._comment_author
        elif not mk.comment and not mk.replies:
            mk.author = ""
            mk.resolved = False
        self._selected_item_id = mk.id
        self.selectionChanged.emit(mk)
        self.markupsChanged.emit()
        self.update()

    def _prompt_reply_to_comment(self, cm: CommentAnnotation) -> bool:
        who = cm.author.strip() or "Comment"
        preview = f"{who}: {cm.text.strip()}" if cm.text.strip() else who
        title = f"Reply to {cm.author}" if cm.author.strip() else "Reply to Comment"
        text, ok = self._run_comment_dialog(title, "", quote_preview=preview)
        clean = text.strip()
        if not (ok and clean):
            return False
        cm.replies.append(
            CommentReply(
                id=uuid.uuid4().hex[:10],
                text=clean,
                author=self._comment_author,
            )
        )
        self._selected_item_id = cm.id
        self.selectionChanged.emit(cm)
        self.commentsChanged.emit()
        self.update()
        return True

    def _prompt_reply_to_markup(self, mk: MarkupAnnotation) -> bool:
        who = mk.author.strip() or "Comment"
        base = mk.comment.strip() or mk.quoted_text.strip()
        preview = f"{who}: {base}" if base else who
        title = f"Reply to {mk.author}" if mk.author.strip() else "Reply to Highlight Comment"
        text, ok = self._run_comment_dialog(title, "", quote_preview=preview)
        clean = text.strip()
        if not (ok and clean):
            return False
        mk.replies.append(
            CommentReply(
                id=uuid.uuid4().hex[:10],
                text=clean,
                author=self._comment_author,
            )
        )
        self._selected_item_id = mk.id
        self.selectionChanged.emit(mk)
        self.markupsChanged.emit()
        self.update()
        return True

    @staticmethod
    def _constrained_shape_end(
        start: QPointF, end: QPointF, kind: str, constrain: bool
    ) -> QPointF:
        if not constrain or kind not in ("rect", "ellipse"):
            return end
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        side = max(abs(dx), abs(dy))
        sx = 1.0 if dx >= 0 else -1.0
        sy = 1.0 if dy >= 0 else -1.0
        return QPointF(start.x() + sx * side, start.y() + sy * side)

    def _begin_multi_move(self, pos_pt: QPointF) -> None:
        self._multi_drag_orig.clear()
        for item_id in self._selected_item_ids:
            ov = self._find_overlay(item_id)
            if ov is not None:
                self._multi_drag_orig[item_id] = ("overlay", ov.x_pt, ov.y_pt)
                continue
            cm = self._find_comment(item_id)
            if cm is not None and not self.is_comment_readonly(cm):
                self._multi_drag_orig[item_id] = ("comment", cm.x_pt, cm.y_pt)
                continue
            sh = self._find_shape(item_id)
            if sh is not None:
                self._multi_drag_orig[item_id] = (
                    "shape",
                    sh.x0_pt,
                    sh.y0_pt,
                    sh.x1_pt,
                    sh.y1_pt,
                )
                continue
            ik = self._find_ink(item_id)
            if ik is not None:
                self._multi_drag_orig[item_id] = (
                    "ink",
                    [[(px, py) for px, py in st] for st in ik.strokes],
                )
                continue
            im = self._find_image(item_id)
            if im is not None:
                self._multi_drag_orig[item_id] = (
                    "image",
                    im.x0_pt,
                    im.y0_pt,
                    im.x1_pt,
                    im.y1_pt,
                )
        self._drag_start_pt = pos_pt
        self._drag_mode = "move_multi"

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._page is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus()
        self.activated.emit(self._page_index)

        pos_px = event.position()
        pos_pt = QPointF(
            max(0.0, min(self._px_to_pt(pos_px.x()), self._page_w_pt)),
            max(0.0, min(self._px_to_pt(pos_px.y()), self._page_h_pt)),
        )

        # Default "select" mode (Adobe-style pointer):
        # 0. Shift + Click/Drag -> marquee selection rectangle / toggle multi-selection
        # 1. AcroForm field -> edit inline
        # 2. Existing overlay -> select / drag (or collective move_multi when multiple selected)
        # 3. Existing markup -> select
        # 4. Drag over PDF text -> select text for Ctrl+C; click empty -> clear selection
        if self._mode == "select":
            shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if shift_held:
                self._close_inline_editor()
                self._text_selection_rects = []
                self._text_selection_str = ""
                self._marquee_base_ids = set(self._selected_item_ids)
                self._marquee_start_pt = pos_pt
                self._marquee_cur_pt = pos_pt
                self._drag_start_pt = pos_pt
                self._drag_mode = "marquee_select"
                self.update()
                return

            if len(self._selected_item_ids) > 1:
                hit_multi = self._hit_test_top_item(pos_pt)
                if hit_multi is not None and hit_multi.id in self._selected_item_ids:  # type: ignore[attr-defined]
                    self._close_inline_editor()
                    self._text_selection_rects = []
                    self._text_selection_str = ""
                    self._begin_multi_move(pos_pt)
                    self.update()
                    return

            sf = self._hit_test_sig_field(pos_pt)
            if sf is not None:
                self._close_inline_editor()
                self._text_selection_rects = []
                self._text_selection_str = ""
                self.set_prescribed_sig_field(sf)
                self.prescribedSigClicked.emit(sf)
                return

            fld = self._hit_test_form_field(pos_pt)
            if fld is not None:
                self._text_selection_rects = []
                self._text_selection_str = ""
                self._open_form_editor(fld)
                return

            ov = self._hit_test_overlay(pos_pt)
            if ov is not None:
                self._close_inline_editor()
                self._text_selection_rects = []
                self._text_selection_str = ""
                self._set_single_selected_id(ov.id)
                self.selectionChanged.emit(ov)
                self._drag_mode = "move_overlay"
                self._drag_start_pt = pos_pt
                self._orig_ov_pos = (ov.x_pt, ov.y_pt)
                self._last_press_pt = pos_pt
                self._last_press_obj = ov
                self.update()
                return

            cm = self._hit_test_comment(pos_pt)
            if cm is not None:
                self._close_inline_editor()
                self._text_selection_rects = []
                self._text_selection_str = ""
                self._set_single_selected_id(cm.id)
                self.selectionChanged.emit(cm)
                if not self.is_comment_readonly(cm):
                    self._drag_mode = "move_comment"
                    self._drag_start_pt = pos_pt
                    self._orig_ov_pos = (cm.x_pt, cm.y_pt)
                self._last_press_pt = pos_pt
                self._last_press_obj = cm
                self.update()
                return

            sh = self._hit_test_shape(pos_pt)
            if sh is not None:
                self._close_inline_editor()
                self._text_selection_rects = []
                self._text_selection_str = ""
                self._set_single_selected_id(sh.id)
                self.selectionChanged.emit(sh)
                self._drag_mode = "move_shape"
                self._drag_start_pt = pos_pt
                self._orig_shape_pts = (sh.x0_pt, sh.y0_pt, sh.x1_pt, sh.y1_pt)
                self._last_press_pt = pos_pt
                self._last_press_obj = sh
                self.update()
                return

            ik = self._hit_test_ink(pos_pt)
            if ik is not None:
                self._close_inline_editor()
                self._text_selection_rects = []
                self._text_selection_str = ""
                self._set_single_selected_id(ik.id)
                self.selectionChanged.emit(ik)
                self._drag_mode = "move_ink"
                self._drag_start_pt = pos_pt
                self._orig_ink_strokes = [[(px, py) for px, py in st] for st in ik.strokes]
                self._last_press_pt = pos_pt
                self._last_press_obj = ik
                self.update()
                return

            # Check 8-handle resize on currently selected image first (handles extend slightly outside box)
            sel_im = (
                self._find_image(self._selected_item_id)
                if self._selected_item_id
                else None
            )
            if sel_im is not None:
                h_name = self._hit_test_image_handle(sel_im, pos_px)
                if h_name is not None:
                    self._close_inline_editor()
                    self._text_selection_rects = []
                    self._text_selection_str = ""
                    self._drag_start_pt = pos_pt
                    self._orig_shape_pts = (
                        sel_im.x0_pt,
                        sel_im.y0_pt,
                        sel_im.x1_pt,
                        sel_im.y1_pt,
                    )
                    self._image_resize_handle = h_name
                    self._drag_mode = "resize_image"
                    self.update()
                    return

            im = self._hit_test_image(pos_pt)
            if im is not None:
                self._close_inline_editor()
                self._text_selection_rects = []
                self._text_selection_str = ""
                self._set_single_selected_id(im.id)
                self.selectionChanged.emit(im)
                h_name = self._hit_test_image_handle(im, pos_px)
                self._drag_start_pt = pos_pt
                self._orig_shape_pts = (im.x0_pt, im.y0_pt, im.x1_pt, im.y1_pt)
                self._image_resize_handle = h_name
                self._drag_mode = "resize_image" if h_name is not None else "move_image"
                self.update()
                return

            mk = self._hit_test_markup(pos_pt)
            if mk is not None:
                self._close_inline_editor()
                self._text_selection_rects = []
                self._text_selection_str = ""
                self._set_single_selected_id(mk.id)
                self.selectionChanged.emit(mk)
                self.elementClicked.emit(mk, self.mapToGlobal(event.position().toPoint()))
                self.update()
                return

            self._close_inline_editor()
            self._set_single_selected_id(None)
            self.selectionChanged.emit(None)
            self._text_selection_rects = []
            self._text_selection_str = ""
            self._drag_mode = "select_text"
            self._drag_start_pt = pos_pt
            self._drag_cur_pt = pos_pt
            self.update()
            return

        # Explicit "text" mode: click any empty gap to spawn a free-text box
        if self._mode == "text":
            fld = self._hit_test_form_field(pos_pt)
            if fld is not None:
                self._open_form_editor(fld)
                return

            ov = self._hit_test_overlay(pos_pt)
            if ov is not None:
                self._close_inline_editor()
                self._selected_item_id = ov.id
                self.selectionChanged.emit(ov)
                self._drag_mode = "move_overlay"
                self._drag_start_pt = pos_pt
                self._orig_ov_pos = (ov.x_pt, ov.y_pt)
                self.update()
                return

            mk = self._hit_test_markup(pos_pt)
            if mk is not None:
                self._close_inline_editor()
                self._selected_item_id = mk.id
                self.selectionChanged.emit(mk)
                self.update()
                return

            self._selected_item_id = None
            self.selectionChanged.emit(None)
            self._open_text_editor(pos_pt, existing=None)
            return

        if self._mode in ("check", "cross"):
            ov = self._hit_test_overlay(pos_pt)
            if ov is not None:
                self._selected_item_id = ov.id
                self.selectionChanged.emit(ov)
                self._drag_mode = "move_overlay"
                self._drag_start_pt = pos_pt
                self._orig_ov_pos = (ov.x_pt, ov.y_pt)
                self.update()
                return

            s = max(8.0, self._mark_size_pt)
            ov_new = TextOverlay(
                id=uuid.uuid4().hex[:10],
                page_index=self._page_index,
                x_pt=max(0.0, pos_pt.x() - s * 0.5),
                y_pt=max(0.0, pos_pt.y() - s * 0.5),
                text="✓" if self._mode == "check" else "✗",
                font_family="sans",
                font_size=self._mark_size_pt,
                color_rgb=self._mark_color_rgb,
                kind=self._mode,
            )
            self.add_overlay(ov_new)
            return

        if self._mode in ("highlight", "underline", "strikeout"):
            self._selected_item_id = None
            self.selectionChanged.emit(None)
            self._drag_mode = f"draw_{self._mode}"
            self._drag_start_pt = pos_pt
            self._drag_cur_pt = pos_pt
            self.update()
            return

        if self._mode == "ink":
            self._selected_item_id = None
            self.selectionChanged.emit(None)
            self._drag_mode = "draw_ink"
            self._drag_start_pt = pos_pt
            self._drag_cur_pt = pos_pt
            self._active_ink_pts = [(pos_pt.x(), pos_pt.y())]
            self.update()
            return

        if self._mode == "image":
            sel_im = (
                self._find_image(self._selected_item_id)
                if self._selected_item_id
                else None
            )
            if sel_im is not None:
                h_name = self._hit_test_image_handle(sel_im, pos_px)
                if h_name is not None:
                    self._drag_start_pt = pos_pt
                    self._orig_shape_pts = (
                        sel_im.x0_pt,
                        sel_im.y0_pt,
                        sel_im.x1_pt,
                        sel_im.y1_pt,
                    )
                    self._image_resize_handle = h_name
                    self._drag_mode = "resize_image"
                    self.update()
                    return
            im = self._hit_test_image(pos_pt)
            if im is not None:
                self._selected_item_id = im.id
                self.selectionChanged.emit(im)
                h_name = self._hit_test_image_handle(im, pos_px)
                self._drag_start_pt = pos_pt
                self._orig_shape_pts = (im.x0_pt, im.y0_pt, im.x1_pt, im.y1_pt)
                self._image_resize_handle = h_name
                self._drag_mode = "resize_image" if h_name is not None else "move_image"
                self.update()
                return
            if self._pending_image_bytes:
                self._selected_item_id = None
                self.selectionChanged.emit(None)
                self._drag_mode = "draw_image"
                self._drag_start_pt = pos_pt
                self._drag_cur_pt = pos_pt
                self.update()
            return

        if self._mode == "shape":
            sh = self._hit_test_shape(pos_pt)
            if sh is not None:
                self._selected_item_id = sh.id
                self.selectionChanged.emit(sh)
                self._drag_mode = "move_shape"
                self._drag_start_pt = pos_pt
                self._orig_shape_pts = (sh.x0_pt, sh.y0_pt, sh.x1_pt, sh.y1_pt)
                self.update()
                return
            self._selected_item_id = None
            self.selectionChanged.emit(None)
            self._drag_mode = "draw_shape"
            self._drag_start_pt = pos_pt
            self._drag_cur_pt = pos_pt
            self._shape_shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.update()
            return

        if self._mode == "comment":
            cm = self._hit_test_comment(pos_pt)
            if cm is not None:
                self._selected_item_id = cm.id
                self.selectionChanged.emit(cm)
                self._prompt_edit_comment(cm)
                return
            self._prompt_new_comment(pos_pt)
            return

        # "sign" mode
        if self._sig_rect_pt is not None:
            box_px = self._rect_pt_to_px(self._sig_rect_pt)
            handle_hit = self._handle_rect_px(box_px).adjusted(-4, -4, 4, 4)
            if handle_hit.contains(pos_px):
                self._active_sig_field_name = None
                self._drag_mode = "resize"
                self._drag_start_pt = pos_pt
                self._orig_rect_pt = QRectF(self._sig_rect_pt)
                return
            if box_px.contains(pos_px):
                self._active_sig_field_name = None
                self._drag_mode = "move"
                self._drag_start_pt = pos_pt
                self._orig_rect_pt = QRectF(self._sig_rect_pt)
                return

        sf = self._hit_test_sig_field(pos_pt)
        if sf is not None:
            self.set_prescribed_sig_field(sf)
            self.prescribedSigClicked.emit(sf)
            return

        self._active_sig_field_name = None
        self._drag_mode = "draw"
        self._drag_start_pt = pos_pt
        self._sig_rect_pt = QRectF(pos_pt.x(), pos_pt.y(), 1.0, 1.0)
        self._stamp_pixmap = None
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._page is None:
            return

        pos_px = event.position()
        pos_pt = QPointF(
            max(0.0, min(self._px_to_pt(pos_px.x()), self._page_w_pt)),
            max(0.0, min(self._px_to_pt(pos_px.y()), self._page_h_pt)),
        )

        if self._drag_mode is None:
            now_hover = time.monotonic()
            if (
                self._last_hover_pos is not None
                and (now_hover - self._last_hover_ts) < 0.025
                and math.hypot(
                    pos_px.x() - self._last_hover_pos.x(),
                    pos_px.y() - self._last_hover_pos.y(),
                )
                < 3.0
            ):
                return
            self._last_hover_ts = now_hover
            self._last_hover_pos = pos_px

            hovered_comment = self._hit_test_comment(pos_pt)
            hovered_markup = (
                None if hovered_comment is not None else self._hit_test_markup(pos_pt)
            )
            new_cm_id = (
                hovered_comment.id
                if (hovered_comment is not None and hovered_comment.text.strip())
                else None
            )
            new_mk_id = (
                hovered_markup.id
                if (hovered_markup is not None and hovered_markup.comment.strip())
                else None
            )
            if (
                new_cm_id != self._hovered_comment_id
                or new_mk_id != self._hovered_markup_id
            ):
                self._hovered_comment_id = new_cm_id
                self._hovered_markup_id = new_mk_id
                self.update()

            if self._mode == "select":
                sel_im_h = (
                    self._find_image(self._selected_item_id)
                    if self._selected_item_id
                    else None
                )
                sel_h_name = (
                    self._hit_test_image_handle(sel_im_h, pos_px)
                    if sel_im_h is not None
                    else None
                )
                if sel_h_name is not None:
                    self.setCursor(self._cursor_for_image_handle(sel_h_name))
                elif self._hit_test_sig_field(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                elif self._hit_test_form_field(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                elif hovered_comment is not None:
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                elif self._hit_test_shape(pos_pt) is not None or self._hit_test_ink(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                elif self._hit_test_image(pos_pt) is not None:
                    im_h = self._hit_test_image(pos_pt)
                    assert im_h is not None
                    h_name = self._hit_test_image_handle(im_h, pos_px)
                    if h_name is not None:
                        self.setCursor(self._cursor_for_image_handle(h_name))
                    else:
                        self.setCursor(Qt.CursorShape.SizeAllCursor)
                elif self._hit_test_overlay(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                elif self._hit_test_markup(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                elif self._hit_test_link(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                elif point_over_text(self._get_page_words(), pos_pt.x(), pos_pt.y()):
                    self.setCursor(Qt.CursorShape.IBeamCursor)
                else:
                    self.setCursor(Qt.CursorShape.ArrowCursor)
            elif self._mode == "shape":
                self.setCursor(
                    Qt.CursorShape.SizeAllCursor
                    if self._hit_test_shape(pos_pt) is not None
                    else Qt.CursorShape.CrossCursor
                )
            elif self._mode == "comment":
                self.setCursor(
                    Qt.CursorShape.PointingHandCursor
                    if hovered_comment is not None
                    else Qt.CursorShape.CrossCursor
                )
            elif self._mode == "text":
                if self._hit_test_form_field(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                elif self._hit_test_overlay(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                elif self._hit_test_markup(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                else:
                    self.setCursor(Qt.CursorShape.IBeamCursor)
            elif self._mode in ("check", "cross"):
                self.setCursor(
                    Qt.CursorShape.SizeAllCursor
                    if self._hit_test_overlay(pos_pt) is not None
                    else Qt.CursorShape.CrossCursor
                )
            elif self._mode in ("highlight", "underline", "strikeout"):
                if point_over_text(self._get_page_words(), pos_pt.x(), pos_pt.y()):
                    self.setCursor(Qt.CursorShape.IBeamCursor)
                elif self._hit_test_markup(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                else:
                    self.setCursor(Qt.CursorShape.CrossCursor)
            elif self._mode == "ink":
                self.setCursor(Qt.CursorShape.CrossCursor)
            elif self._mode == "image":
                sel_im_h = (
                    self._find_image(self._selected_item_id)
                    if self._selected_item_id
                    else None
                )
                sel_h_name = (
                    self._hit_test_image_handle(sel_im_h, pos_px)
                    if sel_im_h is not None
                    else None
                )
                if sel_h_name is not None:
                    self.setCursor(self._cursor_for_image_handle(sel_h_name))
                elif self._hit_test_image(pos_pt) is not None:
                    im_h = self._hit_test_image(pos_pt)
                    assert im_h is not None
                    h_name = self._hit_test_image_handle(im_h, pos_px)
                    self.setCursor(
                        self._cursor_for_image_handle(h_name)
                        if h_name is not None
                        else Qt.CursorShape.SizeAllCursor
                    )
                else:
                    self.setCursor(Qt.CursorShape.CrossCursor)
            elif self._sig_rect_pt is not None:
                box_px = self._rect_pt_to_px(self._sig_rect_pt)
                handle_hit = self._handle_rect_px(box_px).adjusted(-4, -4, 4, 4)
                if handle_hit.contains(pos_px):
                    self.setCursor(Qt.CursorShape.SizeFDiagCursor)
                elif box_px.contains(pos_px):
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                elif self._hit_test_sig_field(pos_pt) is not None:
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                else:
                    self.setCursor(Qt.CursorShape.CrossCursor)
            elif self._hit_test_sig_field(pos_pt) is not None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.setCursor(Qt.CursorShape.CrossCursor)
            return

        assert self._drag_start_pt is not None

        if self._drag_mode == "marquee_select":
            self._marquee_cur_pt = pos_pt
            if self._marquee_start_pt is not None:
                mrect = QRectF(self._marquee_start_pt, pos_pt).normalized()
                matched = self._items_in_rect_pt(mrect)
                self._selected_item_ids = set(self._marquee_base_ids) | {
                    obj.id for obj in matched  # type: ignore[attr-defined]
                }
                self._selected_item_id = (
                    matched[0].id  # type: ignore[attr-defined]
                    if matched
                    else next(iter(self._selected_item_ids), None)
                )
        elif self._drag_mode == "move_multi" and self._multi_drag_orig:
            dx = pos_pt.x() - self._drag_start_pt.x()
            dy = pos_pt.y() - self._drag_start_pt.y()
            for item_id, orig in self._multi_drag_orig.items():
                kind = orig[0]
                if kind == "overlay":
                    ov = self._find_overlay(item_id)
                    if ov is not None:
                        ov.x_pt = max(0.0, min(orig[1] + dx, self._page_w_pt - 8.0))
                        ov.y_pt = max(0.0, min(orig[2] + dy, self._page_h_pt - 8.0))
                elif kind == "comment":
                    cm = self._find_comment(item_id)
                    if cm is not None:
                        cm.x_pt = max(0.0, min(orig[1] + dx, self._page_w_pt - 18.0))
                        cm.y_pt = max(0.0, min(orig[2] + dy, self._page_h_pt - 18.0))
                elif kind == "shape":
                    sh = self._find_shape(item_id)
                    if sh is not None:
                        sh.x0_pt = max(0.0, min(orig[1] + dx, self._page_w_pt))
                        sh.y0_pt = max(0.0, min(orig[2] + dy, self._page_h_pt))
                        sh.x1_pt = max(0.0, min(orig[3] + dx, self._page_w_pt))
                        sh.y1_pt = max(0.0, min(orig[4] + dy, self._page_h_pt))
                elif kind == "ink":
                    ik = self._find_ink(item_id)
                    if ik is not None:
                        ik.strokes = [
                            [
                                (
                                    max(0.0, min(px + dx, self._page_w_pt)),
                                    max(0.0, min(py + dy, self._page_h_pt)),
                                )
                                for px, py in st
                            ]
                            for st in orig[1]
                        ]
                elif kind == "image":
                    im = self._find_image(item_id)
                    if im is not None:
                        ox0, oy0, ox1, oy1 = orig[1], orig[2], orig[3], orig[4]
                        w = max(12.0, abs(ox1 - ox0))
                        h = max(12.0, abs(oy1 - oy0))
                        nx0 = max(0.0, min(min(ox0, ox1) + dx, self._page_w_pt - w))
                        ny0 = max(0.0, min(min(oy0, oy1) + dy, self._page_h_pt - h))
                        im.x0_pt, im.y0_pt, im.x1_pt, im.y1_pt = nx0, ny0, nx0 + w, ny0 + h
        elif self._drag_mode == "select_text":
            self._drag_cur_pt = pos_pt
            dx = abs(pos_pt.x() - self._drag_start_pt.x())
            dy = abs(pos_pt.y() - self._drag_start_pt.y())
            if dx >= 3.0 or dy >= 3.0:
                rects, txt = select_text_with_string(
                    self._get_page_words(),
                    (self._drag_start_pt.x(), self._drag_start_pt.y()),
                    (pos_pt.x(), pos_pt.y()),
                )
                self._text_selection_rects = rects
                self._text_selection_str = txt
            else:
                self._text_selection_rects = []
                self._text_selection_str = ""
        elif self._drag_mode in ("draw_highlight", "draw_underline", "draw_strikeout"):
            self._drag_cur_pt = pos_pt
        elif self._drag_mode == "draw_ink":
            self._drag_cur_pt = pos_pt
            if not self._active_ink_pts or math.hypot(
                pos_pt.x() - self._active_ink_pts[-1][0],
                pos_pt.y() - self._active_ink_pts[-1][1],
            ) >= 1.2:
                self._active_ink_pts.append((pos_pt.x(), pos_pt.y()))
        elif self._drag_mode == "draw_image":
            self._drag_cur_pt = pos_pt
        elif self._drag_mode == "move_ink" and self._selected_item_id and self._orig_ink_strokes:
            ik = self._find_ink(self._selected_item_id)
            if ik is not None:
                dx = pos_pt.x() - self._drag_start_pt.x()
                dy = pos_pt.y() - self._drag_start_pt.y()
                ik.strokes = [
                    [
                        (
                            max(0.0, min(px + dx, self._page_w_pt)),
                            max(0.0, min(py + dy, self._page_h_pt)),
                        )
                        for px, py in st
                    ]
                    for st in self._orig_ink_strokes
                ]
        elif self._drag_mode == "move_image" and self._selected_item_id and self._orig_shape_pts:
            im = self._find_image(self._selected_item_id)
            if im is not None:
                dx = pos_pt.x() - self._drag_start_pt.x()
                dy = pos_pt.y() - self._drag_start_pt.y()
                ox0, oy0, ox1, oy1 = self._orig_shape_pts
                w = max(12.0, abs(ox1 - ox0))
                h = max(12.0, abs(oy1 - oy0))
                nx0 = max(0.0, min(min(ox0, ox1) + dx, self._page_w_pt - w))
                ny0 = max(0.0, min(min(oy0, oy1) + dy, self._page_h_pt - h))
                im.x0_pt, im.y0_pt, im.x1_pt, im.y1_pt = nx0, ny0, nx0 + w, ny0 + h
        elif self._drag_mode == "resize_image" and self._selected_item_id and self._orig_shape_pts:
            im = self._find_image(self._selected_item_id)
            if im is not None:
                handle = self._image_resize_handle or "se"
                free_aspect = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                im.x0_pt, im.y0_pt, im.x1_pt, im.y1_pt = self._compute_resized_image_rect(
                    self._orig_shape_pts, handle, pos_pt, free_aspect=free_aspect
                )
        elif self._drag_mode == "draw_shape":
            self._shape_shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._drag_cur_pt = self._constrained_shape_end(
                self._drag_start_pt, pos_pt, self._shape_kind, self._shape_shift
            )
        elif self._drag_mode == "move_comment" and self._selected_item_id and self._orig_ov_pos:
            cm = self._find_comment(self._selected_item_id)
            if cm is not None:
                dx = pos_pt.x() - self._drag_start_pt.x()
                dy = pos_pt.y() - self._drag_start_pt.y()
                cm.x_pt = max(0.0, min(self._orig_ov_pos[0] + dx, self._page_w_pt - 18.0))
                cm.y_pt = max(0.0, min(self._orig_ov_pos[1] + dy, self._page_h_pt - 18.0))
        elif self._drag_mode == "move_shape" and self._selected_item_id and self._orig_shape_pts:
            sh = self._find_shape(self._selected_item_id)
            if sh is not None:
                dx = pos_pt.x() - self._drag_start_pt.x()
                dy = pos_pt.y() - self._drag_start_pt.y()
                ox0, oy0, ox1, oy1 = self._orig_shape_pts
                sh.x0_pt = max(0.0, min(ox0 + dx, self._page_w_pt))
                sh.y0_pt = max(0.0, min(oy0 + dy, self._page_h_pt))
                sh.x1_pt = max(0.0, min(ox1 + dx, self._page_w_pt))
                sh.y1_pt = max(0.0, min(oy1 + dy, self._page_h_pt))
        elif self._drag_mode == "move_overlay" and self._selected_item_id and self._orig_ov_pos:
            ov = self._find_overlay(self._selected_item_id)
            if ov is not None:
                dx = pos_pt.x() - self._drag_start_pt.x()
                dy = pos_pt.y() - self._drag_start_pt.y()
                ov.x_pt = max(0.0, min(self._orig_ov_pos[0] + dx, self._page_w_pt - 8.0))
                ov.y_pt = max(0.0, min(self._orig_ov_pos[1] + dy, self._page_h_pt - 8.0))
        elif self._drag_mode == "draw":
            x0 = min(self._drag_start_pt.x(), pos_pt.x())
            y0 = min(self._drag_start_pt.y(), pos_pt.y())
            x1 = max(self._drag_start_pt.x(), pos_pt.x())
            y1 = max(self._drag_start_pt.y(), pos_pt.y())
            self._sig_rect_pt = QRectF(x0, y0, x1 - x0, y1 - y0)
            self._refresh_stamp_preview(force=False)
        elif self._drag_mode == "move" and self._orig_rect_pt is not None:
            dx = pos_pt.x() - self._drag_start_pt.x()
            dy = pos_pt.y() - self._drag_start_pt.y()
            moved = self._orig_rect_pt.translated(dx, dy)
            self._sig_rect_pt = self._clamp_rect(moved)
        elif self._drag_mode == "resize" and self._orig_rect_pt is not None:
            new_w = max(MIN_BOX_W_PT, pos_pt.x() - self._orig_rect_pt.left())
            new_h = max(MIN_BOX_H_PT, pos_pt.y() - self._orig_rect_pt.top())
            new_w = min(new_w, self._page_w_pt - self._orig_rect_pt.left())
            new_h = min(new_h, self._page_h_pt - self._orig_rect_pt.top())
            self._sig_rect_pt = QRectF(
                self._orig_rect_pt.left(),
                self._orig_rect_pt.top(),
                new_w,
                new_h,
            )
            self._refresh_stamp_preview(force=False)

        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_mode is None or event.button() != Qt.MouseButton.LeftButton:
            return
        pos_pt = self._px_to_pt(event.position())

        if self._drag_mode == "marquee_select":
            start = self._marquee_start_pt or self._drag_start_pt
            end = self._marquee_cur_pt or start
            self._drag_mode = None
            self._drag_start_pt = None
            self._drag_cur_pt = None
            self._marquee_start_pt = None
            self._marquee_cur_pt = None
            if start is not None and end is not None:
                if abs(end.x() - start.x()) < 4.0 and abs(end.y() - start.y()) < 4.0:
                    new_ids = set(self._marquee_base_ids)
                    hit = self._hit_test_top_item(end)
                    if hit is not None:
                        hid = hit.id  # type: ignore[attr-defined]
                        if hid in new_ids:
                            new_ids.remove(hid)
                        else:
                            new_ids.add(hid)
                    self._selected_item_ids = new_ids
                    self._selected_item_id = next(iter(new_ids), None)
                else:
                    matched = self._items_in_rect_pt(QRectF(start, end).normalized())
                    self._selected_item_ids = set(self._marquee_base_ids) | {
                        obj.id for obj in matched  # type: ignore[attr-defined]
                    }
                    self._selected_item_id = (
                        matched[0].id  # type: ignore[attr-defined]
                        if matched
                        else next(iter(self._selected_item_ids), None)
                    )
            self._marquee_base_ids.clear()
            primary = (
                self._find_any_item(self._selected_item_id)
                if self._selected_item_id
                else None
            )
            self.selectionChanged.emit(primary)
            self.update()
            return

        if self._drag_mode == "move_multi":
            moved_kinds = {orig[0] for orig in self._multi_drag_orig.values()}
            self._drag_mode = None
            self._drag_start_pt = None
            self._multi_drag_orig.clear()
            if "overlay" in moved_kinds:
                self.overlaysChanged.emit()
            if "comment" in moved_kinds:
                self.commentsChanged.emit()
            if "shape" in moved_kinds:
                self.shapesChanged.emit()
            if "ink" in moved_kinds:
                self.inksChanged.emit()
            if "image" in moved_kinds:
                self.imagesChanged.emit()
            self.update()
            return

        if self._drag_mode == "select_text":
            start = self._drag_start_pt
            end = self._drag_cur_pt or start
            self._drag_mode = None
            self._drag_start_pt = None
            self._drag_cur_pt = None
            if start is not None and end is not None:
                if abs(end.x() - start.x()) < 4.0 and abs(end.y() - start.y()) < 4.0:
                    lnk = self._hit_test_link(end)
                    if lnk is not None:
                        self.linkActivated.emit(lnk)
            self.update()
            return

        if self._drag_mode == "draw_shape":
            start = self._drag_start_pt
            end = self._drag_cur_pt
            self._drag_mode = None
            self._drag_start_pt = None
            self._drag_cur_pt = None
            if start is not None and end is not None:
                if math.hypot(end.x() - start.x(), end.y() - start.y()) >= 6.0:
                    sh = ShapeAnnotation(
                        id=uuid.uuid4().hex[:10],
                        page_index=self._page_index,
                        kind=self._shape_kind,
                        x0_pt=start.x(),
                        y0_pt=start.y(),
                        x1_pt=end.x(),
                        y1_pt=end.y(),
                        color_rgb=self._shape_color_rgb,
                        line_width=self._shape_line_width,
                    )
                    self.add_shape(sh)
            self.update()
            return

        if self._drag_mode == "move_shape":
            press_obj, press_pt = self._last_press_obj, self._last_press_pt
            self._last_press_obj, self._last_press_pt = None, None
            self._drag_mode = None
            self._drag_start_pt = None
            self._orig_shape_pts = None
            self.shapesChanged.emit()
            if (
                press_obj is not None
                and press_pt is not None
                and math.hypot(pos_pt.x() - press_pt.x(), pos_pt.y() - press_pt.y()) < 4.0
            ):
                self.elementClicked.emit(press_obj, self.mapToGlobal(event.position().toPoint()))
            self.update()
            return

        if self._drag_mode == "draw_ink":
            pts = list(self._active_ink_pts)
            self._drag_mode = None
            self._drag_start_pt = None
            self._drag_cur_pt = None
            self._active_ink_pts = []
            if len(pts) >= 2:
                ik = InkAnnotation(
                    id=uuid.uuid4().hex[:10],
                    page_index=self._page_index,
                    strokes=[pts],
                    color_rgb=self._ink_color_rgb,
                    line_width=self._ink_line_width,
                    opacity=self._ink_opacity,
                )
                self.add_ink(ik)
            self.update()
            return

        if self._drag_mode == "move_ink":
            press_obj, press_pt = self._last_press_obj, self._last_press_pt
            self._last_press_obj, self._last_press_pt = None, None
            self._drag_mode = None
            self._drag_start_pt = None
            self._orig_ink_strokes = None
            self.inksChanged.emit()
            if (
                press_obj is not None
                and press_pt is not None
                and math.hypot(pos_pt.x() - press_pt.x(), pos_pt.y() - press_pt.y()) < 4.0
            ):
                self.elementClicked.emit(press_obj, self.mapToGlobal(event.position().toPoint()))
            self.update()
            return

        if self._drag_mode == "draw_image":
            start = self._drag_start_pt
            end = self._drag_cur_pt or start
            self._drag_mode = None
            self._drag_start_pt = None
            self._drag_cur_pt = None
            if start is not None and end is not None and self._pending_image_bytes:
                dx = abs(end.x() - start.x())
                dy = abs(end.y() - start.y())
                free_aspect = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                if dx < 12.0 and dy < 12.0:
                    w = min(180.0, max(60.0, self._page_w_pt * 0.30))
                    h = max(24.0, w / self._pending_image_aspect)
                    x0 = max(0.0, min(start.x(), self._page_w_pt - w))
                    y0 = max(0.0, min(start.y(), self._page_h_pt - h))
                    x1, y1 = x0 + w, y0 + h
                elif free_aspect:
                    x0, x1 = min(start.x(), end.x()), max(start.x(), end.x())
                    y0, y1 = min(start.y(), end.y()), max(start.y(), end.y())
                else:
                    # Preserve natural image aspect ratio when dragging a placement box
                    sx = 1.0 if end.x() >= start.x() else -1.0
                    sy = 1.0 if end.y() >= start.y() else -1.0
                    w = max(16.0, dx)
                    h = max(16.0, w / self._pending_image_aspect)
                    if h > max(16.0, dy) and dy >= 16.0:
                        h = dy
                        w = max(16.0, h * self._pending_image_aspect)
                    max_w = (self._page_w_pt - start.x()) if sx > 0 else start.x()
                    max_h = (self._page_h_pt - start.y()) if sy > 0 else start.y()
                    scale_cap = min(1.0, max_w / w, max_h / h)
                    w *= scale_cap
                    h *= scale_cap
                    ex = start.x() + sx * w
                    ey = start.y() + sy * h
                    x0, x1 = min(start.x(), ex), max(start.x(), ex)
                    y0, y1 = min(start.y(), ey), max(start.y(), ey)
                im_new = ImageAnnotation(
                    id=uuid.uuid4().hex[:10],
                    page_index=self._page_index,
                    x0_pt=x0,
                    y0_pt=y0,
                    x1_pt=x1,
                    y1_pt=y1,
                    image_path=self._pending_image_path,
                    image_bytes=self._pending_image_bytes,
                )
                self.add_image(im_new)
            self.update()
            return

        if self._drag_mode in ("move_image", "resize_image"):
            self._drag_mode = None
            self._drag_start_pt = None
            self._orig_shape_pts = None
            self._image_resize_handle = None
            self.imagesChanged.emit()
            self.update()
            return

        if self._drag_mode == "move_comment":
            press_obj, press_pt = self._last_press_obj, self._last_press_pt
            self._last_press_obj, self._last_press_pt = None, None
            self._drag_mode = None
            self._drag_start_pt = None
            self._orig_ov_pos = None
            self.commentsChanged.emit()
            if (
                press_obj is not None
                and press_pt is not None
                and math.hypot(pos_pt.x() - press_pt.x(), pos_pt.y() - press_pt.y()) < 4.0
            ):
                self.elementClicked.emit(press_obj, self.mapToGlobal(event.position().toPoint()))
            self.update()
            return

        if self._drag_mode in ("draw_highlight", "draw_underline", "draw_strikeout"):
            kind = (
                "highlight"
                if self._drag_mode == "draw_highlight"
                else ("strikeout" if self._drag_mode == "draw_strikeout" else "underline")
            )
            start = self._drag_start_pt
            end = self._drag_cur_pt
            self._drag_mode = None
            self._drag_start_pt = None
            self._drag_cur_pt = None
            if start is not None and end is not None:
                dx = abs(end.x() - start.x())
                dy = abs(end.y() - start.y())
                if dx < 4.0 and dy < 4.0:
                    mk_hit = self._hit_test_markup(end)
                    if mk_hit is not None:
                        self._selected_item_id = mk_hit.id
                        self.selectionChanged.emit(mk_hit)
                        self.elementClicked.emit(
                            mk_hit, self.mapToGlobal(event.position().toPoint())
                        )
                    self.update()
                    return

                line_rects, sel_str = select_text_with_string(
                    self._get_page_words(),
                    (start.x(), start.y()),
                    (end.x(), end.y()),
                )
                valid_rects = [
                    (float(lx0), float(ly0), float(lx1), float(ly1))
                    for (lx0, ly0, lx1, ly1) in line_rects
                    if (lx1 - lx0) >= 3.0
                ]
                # Filter out isolated narrow margin line-number tokens far left of the main body column
                if len(valid_rects) >= 2:
                    wide = [r for r in valid_rects if (r[2] - r[0]) > 30.0]
                    if wide:
                        body_left = min(r[0] for r in wide)
                        filtered = [
                            r
                            for r in valid_rects
                            if not ((r[2] - r[0]) <= 20.0 and r[2] < body_left - 8.0)
                        ]
                        if filtered:
                            valid_rects = filtered

                created: list[MarkupAnnotation] = []
                if valid_rects:
                    if kind == "underline":
                        norm_rects = [
                            (lx0, ly0, lx1, max(ly0, ly1 - 1.0))
                            for lx0, ly0, lx1, ly1 in valid_rects
                        ]
                        color_rgb = self._underline_color_rgb
                    elif kind == "strikeout":
                        norm_rects = valid_rects
                        color_rgb = self._strikeout_color_rgb
                    else:
                        norm_rects = valid_rects
                        color_rgb = self._highlight_color_rgb
                    mk_single = MarkupAnnotation(
                        id=uuid.uuid4().hex[:10],
                        page_index=self._page_index,
                        kind=kind,
                        x0_pt=min(r[0] for r in norm_rects),
                        y0_pt=min(r[1] for r in norm_rects),
                        x1_pt=max(r[2] for r in norm_rects),
                        y1_pt=max(r[3] for r in norm_rects),
                        color_rgb=color_rgb,
                        opacity=(
                            self._highlight_opacity if kind == "highlight" else 1.0
                        ),
                        quoted_text=" ".join(ln.strip() for ln in sel_str.splitlines() if ln.strip()),
                        rects_pt=norm_rects,
                    )
                    created.append(mk_single)
                elif dx >= 6.0:
                    x0 = min(start.x(), end.x())
                    x1 = max(start.x(), end.x())
                    if kind == "highlight":
                        y0 = min(start.y(), end.y())
                        y1 = max(start.y(), end.y())
                        if y1 - y0 < 10.0:
                            cy = (y0 + y1) / 2.0
                            y0, y1 = max(0.0, cy - 6.5), min(self._page_h_pt, cy + 6.5)
                        created.append(
                            MarkupAnnotation(
                                id=uuid.uuid4().hex[:10],
                                page_index=self._page_index,
                                kind="highlight",
                                x0_pt=x0,
                                y0_pt=y0,
                                x1_pt=x1,
                                y1_pt=y1,
                                color_rgb=self._highlight_color_rgb,
                                opacity=self._highlight_opacity,
                            )
                        )
                    elif kind == "strikeout":
                        cy = end.y()
                        created.append(
                            MarkupAnnotation(
                                id=uuid.uuid4().hex[:10],
                                page_index=self._page_index,
                                kind="strikeout",
                                x0_pt=x0,
                                y0_pt=max(0.0, cy - 5.0),
                                x1_pt=x1,
                                y1_pt=min(self._page_h_pt, cy + 5.0),
                                color_rgb=self._strikeout_color_rgb,
                            )
                        )
                    else:
                        y_line = end.y()
                        created.append(
                            MarkupAnnotation(
                                id=uuid.uuid4().hex[:10],
                                page_index=self._page_index,
                                kind="underline",
                                x0_pt=x0,
                                y0_pt=y_line,
                                x1_pt=x1,
                                y1_pt=y_line,
                                color_rgb=self._underline_color_rgb,
                            )
                        )

                if created:
                    self._markups.extend(created)
                    self._selected_item_id = created[-1].id
                    self.selectionChanged.emit(created[-1])
                    self.markupsChanged.emit()
            self.update()
            return

        if self._drag_mode == "move_overlay":
            press_obj, press_pt = self._last_press_obj, self._last_press_pt
            self._last_press_obj, self._last_press_pt = None, None
            self._drag_mode = None
            self._drag_start_pt = None
            self._orig_ov_pos = None
            self.overlaysChanged.emit()
            if (
                press_obj is not None
                and press_pt is not None
                and math.hypot(pos_pt.x() - press_pt.x(), pos_pt.y() - press_pt.y()) < 4.0
            ):
                self.elementClicked.emit(press_obj, self.mapToGlobal(event.position().toPoint()))
            self.update()
            return

        was_draw = self._drag_mode == "draw"
        self._drag_mode = None
        self._drag_start_pt = None
        self._orig_rect_pt = None

        if self._sig_rect_pt is not None:
            if was_draw and (
                self._sig_rect_pt.width() < 10.0 or self._sig_rect_pt.height() < 10.0
            ):
                self._sig_rect_pt = None
                self._stamp_pixmap = None
            else:
                self._sig_rect_pt = self._clamp_rect(self._sig_rect_pt)
                self._refresh_stamp_preview(force=True)

        self.rectChanged.emit(self.get_signature_rect_pt())
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        if self._page is None:
            painter.fillRect(self.rect(), QColor(240, 242, 245))
            painter.setPen(QColor(110, 120, 135))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Open a PDF to begin",
            )
            return

        if self._page_pixmap is None:
            painter.fillRect(self.rect(), QColor(255, 255, 255))
            self.ensure_rendered()

        if self._page_pixmap is not None:
            if abs(self._rendered_zoom - self._zoom) > 1e-4:
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                painter.drawPixmap(self.rect(), self._page_pixmap)
                painter.restore()
            else:
                painter.drawPixmap(0, 0, self._page_pixmap)

        # Draw text selection highlight in Select mode
        if self._text_selection_rects:
            sel_col = QColor(37, 99, 235, 75)
            for lx0, ly0, lx1, ly1 in self._text_selection_rects:
                painter.fillRect(
                    self._rect_pt_to_px(QRectF(lx0, ly0, lx1 - lx0, ly1 - ly0)),
                    sel_col,
                )

        # Draw Ctrl+F search highlights
        if self._search_rects:
            for s_idx, (sx0, sy0, sx1, sy1) in enumerate(self._search_rects):
                s_col = (
                    QColor(249, 115, 22, 165)
                    if s_idx == self._active_search_idx
                    else QColor(251, 191, 36, 95)
                )
                painter.fillRect(
                    self._rect_pt_to_px(QRectF(sx0, sy0, sx1 - sx0, sy1 - sy0)),
                    s_col,
                )

        # Draw highlight, underline, and strikeout markups (multi-line grouped as one element)
        for mk in self._markups:
            r, g, b = mk.color_rgb
            sub_rects = mk.all_rects()
            if mk.kind == "highlight":
                for rx0, ry0, rx1, ry1 in sub_rects:
                    rect_px = self._rect_pt_to_px(
                        QRectF(
                            min(rx0, rx1),
                            min(ry0, ry1),
                            max(1.0, abs(rx1 - rx0)),
                            max(1.0, abs(ry1 - ry0)),
                        )
                    )
                    self._paint_multiply_highlight(painter, rect_px, mk.color_rgb, mk.opacity)
            elif mk.kind == "underline":
                col = QColor.fromRgbF(r, g, b)
                pen = QPen(col, max(1.4, mk.line_width * self._zoom), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                for rx0, ry0, rx1, ry1 in sub_rects:
                    y_px = max(ry0, ry1) * self._zoom
                    painter.drawLine(
                        QPointF(min(rx0, rx1) * self._zoom, y_px),
                        QPointF(max(rx0, rx1) * self._zoom, y_px),
                    )
            elif mk.kind == "strikeout":
                col = QColor.fromRgbF(r, g, b)
                pen = QPen(col, max(1.4, mk.line_width * self._zoom), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                for rx0, ry0, rx1, ry1 in sub_rects:
                    y_mid_px = ((ry0 + ry1) * 0.5) * self._zoom
                    painter.drawLine(
                        QPointF(min(rx0, rx1) * self._zoom, y_mid_px),
                        QPointF(max(rx0, rx1) * self._zoom, y_mid_px),
                    )

            if mk.comment.strip() or mk.replies:
                mk_px = self._rect_pt_to_px(self._markup_rect_pt(mk))
                bs = max(9.0, 11.0 * self._zoom)
                bx = min(max(2.0, self.width() - bs - 2.0), mk_px.right() + 2.0)
                by = max(2.0, mk_px.top() - bs * 0.4)
                b_rect = QRectF(bx, by, bs, bs)
                badge_col = QColor.fromRgbF(r, g, b)
                painter.setPen(QPen(badge_col.darker(155), max(1.0, 1.1 * self._zoom)))
                painter.setBrush(badge_col)
                painter.drawRoundedRect(b_rect, 3.0 * self._zoom, 3.0 * self._zoom)
                painter.setPen(QPen(QColor(255, 255, 255, 240), max(0.9, 1.1 * self._zoom), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(QPointF(b_rect.left() + bs * 0.25, b_rect.top() + bs * 0.38), QPointF(b_rect.right() - bs * 0.25, b_rect.top() + bs * 0.38))
                painter.drawLine(QPointF(b_rect.left() + bs * 0.25, b_rect.top() + bs * 0.64), QPointF(b_rect.right() - bs * 0.38, b_rect.top() + bs * 0.64))
                if mk.resolved:
                    dot_r = max(3.5, bs * 0.28)
                    dot_rect = QRectF(b_rect.right() - dot_r, b_rect.bottom() - dot_r, dot_r * 1.6, dot_r * 1.6)
                    painter.setPen(QPen(QColor("#ffffff"), max(1.0, 0.9 * self._zoom)))
                    painter.setBrush(QColor("#16a34a"))
                    painter.drawEllipse(dot_rect)

            if mk.id == self._selected_item_id or mk.id in self._selected_item_ids:
                painter.setPen(QPen(QColor(16, 185, 129), 1.3, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                for rx0, ry0, rx1, ry1 in sub_rects:
                    box_px = self._rect_pt_to_px(
                        QRectF(
                            min(rx0, rx1),
                            min(ry0, ry1),
                            max(2.0, abs(rx1 - rx0)),
                            max(4.0, abs(ry1 - ry0)),
                        )
                    )
                    painter.drawRect(box_px)

        # Live markup drag preview (snaps to PDF text lines when over text)
        if (
            self._drag_mode in ("draw_highlight", "draw_underline", "draw_strikeout")
            and self._drag_start_pt is not None
            and self._drag_cur_pt is not None
        ):
            line_rects = select_text_line_rects(
                self._get_page_words(),
                (self._drag_start_pt.x(), self._drag_start_pt.y()),
                (self._drag_cur_pt.x(), self._drag_cur_pt.y()),
            )
            if line_rects:
                if self._drag_mode == "draw_highlight":
                    for lx0, ly0, lx1, ly1 in line_rects:
                        self._paint_multiply_highlight(
                            painter,
                            self._rect_pt_to_px(QRectF(lx0, ly0, lx1 - lx0, ly1 - ly0)),
                            self._highlight_color_rgb,
                            self._highlight_opacity,
                        )
                elif self._drag_mode == "draw_strikeout":
                    r, g, b = self._strikeout_color_rgb
                    pen = QPen(
                        QColor.fromRgbF(r, g, b),
                        max(1.4, 1.6 * self._zoom),
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                    )
                    painter.setPen(pen)
                    for lx0, ly0, lx1, ly1 in line_rects:
                        y_px = ((ly0 + ly1) * 0.5) * self._zoom
                        painter.drawLine(QPointF(lx0 * self._zoom, y_px), QPointF(lx1 * self._zoom, y_px))
                else:
                    r, g, b = self._underline_color_rgb
                    pen = QPen(
                        QColor.fromRgbF(r, g, b),
                        max(1.4, 1.6 * self._zoom),
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                    )
                    painter.setPen(pen)
                    for lx0, ly0, lx1, ly1 in line_rects:
                        y_px = max(ly0, ly1 - 1.0) * self._zoom
                        painter.drawLine(QPointF(lx0 * self._zoom, y_px), QPointF(lx1 * self._zoom, y_px))
            else:
                x0 = min(self._drag_start_pt.x(), self._drag_cur_pt.x())
                x1 = max(self._drag_start_pt.x(), self._drag_cur_pt.x())
                if self._drag_mode == "draw_highlight":
                    y0 = min(self._drag_start_pt.y(), self._drag_cur_pt.y())
                    y1 = max(self._drag_start_pt.y(), self._drag_cur_pt.y())
                    if y1 - y0 < 10.0:
                        cy = (y0 + y1) / 2.0
                        y0, y1 = max(0.0, cy - 6.5), min(self._page_h_pt, cy + 6.5)
                    self._paint_multiply_highlight(
                        painter,
                        self._rect_pt_to_px(QRectF(x0, y0, x1 - x0, y1 - y0)),
                        self._highlight_color_rgb,
                        self._highlight_opacity,
                    )
                else:
                    r, g, b = (
                        self._strikeout_color_rgb
                        if self._drag_mode == "draw_strikeout"
                        else self._underline_color_rgb
                    )
                    pen = QPen(
                        QColor.fromRgbF(r, g, b),
                        max(1.4, 1.6 * self._zoom),
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                    )
                    painter.setPen(pen)
                    y_px = self._drag_cur_pt.y() * self._zoom
                    painter.drawLine(QPointF(x0 * self._zoom, y_px), QPointF(x1 * self._zoom, y_px))

        # Highlight fillable AcroForm fields (prominent in fill mode)
        if self._form_fields:
            alpha_fill = 42 if self._mode == "fill" else 14
            alpha_border = 165 if self._mode == "fill" else 50
            painter.setPen(QPen(QColor(37, 99, 235, alpha_border), 1.0))
            painter.setBrush(QColor(59, 130, 246, alpha_fill))
            for fld in self._form_fields:
                x0, y0, x1, y1 = fld.rect_pt
                painter.drawRect(self._rect_pt_to_px(QRectF(x0, y0, x1 - x0, y1 - y0)))

        # Draw text, checkmark, and cross overlays
        for ov in self._overlays:
            r, g, b = ov.color_rgb
            color = QColor.fromRgbF(r, g, b)
            if ov.kind == "text":
                font = self._overlay_qfont(ov, scaled=True)
                painter.setFont(font)
                painter.setPen(color)
                fm = QFontMetricsF(font)
                baseline_px = ov.y_pt * self._zoom + fm.ascent()
                painter.drawText(
                    QPointF(ov.x_pt * self._zoom, baseline_px),
                    ov.text,
                )
            elif ov.kind == "check":
                s = max(8.0, float(ov.font_size)) * self._zoom
                x = ov.x_pt * self._zoom
                y = ov.y_pt * self._zoom
                pen = QPen(
                    color,
                    max(1.4, s * 0.14),
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
                painter.setPen(pen)
                painter.drawLine(
                    QPointF(x + s * 0.14, y + s * 0.54),
                    QPointF(x + s * 0.42, y + s * 0.82),
                )
                painter.drawLine(
                    QPointF(x + s * 0.42, y + s * 0.82),
                    QPointF(x + s * 0.88, y + s * 0.18),
                )
            elif ov.kind == "cross":
                s = max(8.0, float(ov.font_size)) * self._zoom
                x = ov.x_pt * self._zoom
                y = ov.y_pt * self._zoom
                pen = QPen(
                    color,
                    max(1.4, s * 0.14),
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                )
                painter.setPen(pen)
                painter.drawLine(
                    QPointF(x + s * 0.18, y + s * 0.18),
                    QPointF(x + s * 0.82, y + s * 0.82),
                )
                painter.drawLine(
                    QPointF(x + s * 0.82, y + s * 0.18),
                    QPointF(x + s * 0.18, y + s * 0.82),
                )

            if ov.id == self._selected_item_id or ov.id in self._selected_item_ids:
                box_px = self._rect_pt_to_px(self._overlay_rect_pt(ov))
                painter.setPen(QPen(QColor(16, 185, 129), 1.3, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(box_px)

        # Draw vector geometry shapes + live drag preview
        for sh in self._shapes:
            self._paint_shape(
                painter,
                sh.kind,
                sh.x0_pt,
                sh.y0_pt,
                sh.x1_pt,
                sh.y1_pt,
                sh.color_rgb,
                sh.line_width,
            )
            if sh.id == self._selected_item_id or sh.id in self._selected_item_ids:
                box_px = self._rect_pt_to_px(self._shape_rect_pt(sh)).adjusted(-3, -3, 3, 3)
                painter.setPen(QPen(QColor(16, 185, 129), 1.3, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(box_px)

        if (
            self._drag_mode == "draw_shape"
            and self._drag_start_pt is not None
            and self._drag_cur_pt is not None
        ):
            self._paint_shape(
                painter,
                self._shape_kind,
                self._drag_start_pt.x(),
                self._drag_start_pt.y(),
                self._drag_cur_pt.x(),
                self._drag_cur_pt.y(),
                self._shape_color_rgb,
                self._shape_line_width,
            )

        # Draw freehand Ink annotations + live ink stroke
        for ik in self._inks:
            r, g, b = ik.color_rgb
            a = max(0.10, min(1.0, float(getattr(ik, "opacity", 1.0))))
            pen = QPen(
                QColor.fromRgbF(r, g, b, a),
                max(1.2, ik.line_width * self._zoom),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for st in ik.strokes:
                if len(st) >= 2:
                    path = QPainterPath(QPointF(st[0][0] * self._zoom, st[0][1] * self._zoom))
                    for px, py in st[1:]:
                        path.lineTo(QPointF(px * self._zoom, py * self._zoom))
                    painter.drawPath(path)
            if ik.id == self._selected_item_id or ik.id in self._selected_item_ids:
                box_px = self._rect_pt_to_px(self._ink_rect_pt(ik)).adjusted(-3, -3, 3, 3)
                painter.setPen(QPen(QColor(16, 185, 129), 1.3, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(box_px)

        if self._drag_mode == "draw_ink" and len(self._active_ink_pts) >= 2:
            r, g, b = self._ink_color_rgb
            pen = QPen(
                QColor.fromRgbF(r, g, b, self._ink_opacity),
                max(1.2, self._ink_line_width * self._zoom),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath(
                QPointF(self._active_ink_pts[0][0] * self._zoom, self._active_ink_pts[0][1] * self._zoom)
            )
            for px, py in self._active_ink_pts[1:]:
                path.lineTo(QPointF(px * self._zoom, py * self._zoom))
            painter.drawPath(path)

        # Draw placed Image annotations + live drag box
        for im in self._images:
            qpix = self._image_pixmap_cache.get(im.id)
            if qpix is None and im.image_bytes:
                qimg = QImage.fromData(im.image_bytes)
                if not qimg.isNull():
                    qpix = QPixmap.fromImage(qimg)
                    self._image_pixmap_cache[im.id] = qpix
            box_px = self._rect_pt_to_px(self._image_rect_pt(im))
            if qpix is not None:
                painter.drawPixmap(box_px.toRect(), qpix)
            if im.id == self._selected_item_id or im.id in self._selected_item_ids:
                painter.setPen(QPen(QColor(16, 185, 129), 1.4, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(box_px)
                if len(self._selected_item_ids) <= 1:
                    for h_name, h_rect in self._image_handle_rects_px(box_px).items():
                        is_corner = len(h_name) == 2
                        painter.setPen(QPen(QColor(16, 185, 129), 1.3))
                        painter.setBrush(QColor("#ffffff") if is_corner else QColor(16, 185, 129))
                        painter.drawRect(h_rect)

        if (
            self._drag_mode == "draw_image"
            and self._drag_start_pt is not None
            and self._drag_cur_pt is not None
        ):
            rx0 = min(self._drag_start_pt.x(), self._drag_cur_pt.x())
            ry0 = min(self._drag_start_pt.y(), self._drag_cur_pt.y())
            rx1 = max(self._drag_start_pt.x(), self._drag_cur_pt.x())
            ry1 = max(self._drag_start_pt.y(), self._drag_cur_pt.y())
            painter.setPen(QPen(QColor(37, 99, 235), 1.4, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(59, 130, 246, 30))
            painter.drawRect(self._rect_pt_to_px(QRectF(rx0, ry0, max(4.0, rx1 - rx0), max(4.0, ry1 - ry0))))

        # Draw sticky-note comments
        for cm in self._comments:
            r, g, b = cm.color_rgb
            fill_col = QColor.fromRgbF(r, g, b)
            if cm.resolved:
                fill_col.setAlpha(175)
            border_col = fill_col.darker(150)
            c_rect = self._rect_pt_to_px(self._comment_rect_pt(cm))
            pen_style = Qt.PenStyle.DashLine if self.is_comment_readonly(cm) else Qt.PenStyle.SolidLine
            painter.setPen(QPen(border_col, max(1.1, 1.3 * self._zoom), pen_style))
            painter.setBrush(fill_col)
            painter.drawRoundedRect(c_rect, 4.0 * self._zoom, 4.0 * self._zoom)

            # Tiny white note lines inside icon
            line_pen = QPen(QColor(255, 255, 255, 235), max(1.0, 1.3 * self._zoom), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(line_pen)
            lx = c_rect.left() + c_rect.width() * 0.24
            rx = c_rect.right() - c_rect.width() * 0.24
            rx_short = c_rect.left() + c_rect.width() * 0.62
            painter.drawLine(QPointF(lx, c_rect.top() + c_rect.height() * 0.34), QPointF(rx, c_rect.top() + c_rect.height() * 0.34))
            painter.drawLine(QPointF(lx, c_rect.top() + c_rect.height() * 0.54), QPointF(rx, c_rect.top() + c_rect.height() * 0.54))
            painter.drawLine(QPointF(lx, c_rect.top() + c_rect.height() * 0.72), QPointF(rx_short, c_rect.top() + c_rect.height() * 0.72))

            if cm.resolved:
                badge_s = max(6.0, c_rect.width() * 0.42)
                badge_rect = QRectF(
                    c_rect.right() - badge_s * 0.75,
                    c_rect.bottom() - badge_s * 0.75,
                    badge_s,
                    badge_s,
                )
                painter.setPen(QPen(QColor("#ffffff"), max(1.0, 1.0 * self._zoom)))
                painter.setBrush(QColor("#16a34a"))
                painter.drawEllipse(badge_rect)
                painter.setPen(
                    QPen(
                        QColor("#ffffff"),
                        max(1.1, badge_s * 0.16),
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin,
                    )
                )
                painter.drawLine(
                    QPointF(badge_rect.left() + badge_s * 0.24, badge_rect.top() + badge_s * 0.54),
                    QPointF(badge_rect.left() + badge_s * 0.45, badge_rect.top() + badge_s * 0.74),
                )
                painter.drawLine(
                    QPointF(badge_rect.left() + badge_s * 0.45, badge_rect.top() + badge_s * 0.74),
                    QPointF(badge_rect.left() + badge_s * 0.78, badge_rect.top() + badge_s * 0.28),
                )

            if cm.id == self._selected_item_id or cm.id in self._selected_item_ids:
                box_px = c_rect.adjusted(-3, -3, 3, 3)
                painter.setPen(QPen(QColor(16, 185, 129), 1.3, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(box_px)

        # Draw floating readable callout cards for selected or hovered comments / commented markups
        selected_cm = (
            self._find_comment(self._selected_item_id)
            if self._selected_item_id
            else None
        )
        selected_mk = (
            self._find_markup(self._selected_item_id)
            if (self._selected_item_id and selected_cm is None)
            else None
        )
        if selected_cm is not None and (selected_cm.text.strip() or selected_cm.replies):
            ro_cm = self.is_comment_readonly(selected_cm)
            self._paint_comment_callout(
                painter,
                self._rect_pt_to_px(self._comment_rect_pt(selected_cm)),
                selected_cm.text,
                selected_cm.color_rgb,
                hint_text="Right-click or double-click to reply" if ro_cm else "Double-click to edit · Right-click for replies",
                author=selected_cm.author,
                replies=selected_cm.replies,
                resolved=selected_cm.resolved,
                readonly=ro_cm,
            )
        elif selected_mk is not None and (selected_mk.comment.strip() or selected_mk.replies):
            ro_mk = self.is_markup_readonly(selected_mk)
            self._paint_comment_callout(
                painter,
                self._rect_pt_to_px(self._markup_rect_pt(selected_mk)),
                selected_mk.comment,
                selected_mk.color_rgb,
                hint_text="Double-click or right-click to reply" if ro_mk else "Right-click to reply or edit",
                quote_text=selected_mk.quoted_text,
                author=selected_mk.author,
                replies=selected_mk.replies,
                resolved=selected_mk.resolved,
                readonly=ro_mk,
            )

        hovered_cm = (
            self._find_comment(self._hovered_comment_id)
            if (
                self._hovered_comment_id
                and self._hovered_comment_id != self._selected_item_id
            )
            else None
        )
        hovered_mk = (
            self._find_markup(self._hovered_markup_id)
            if (
                self._hovered_markup_id
                and self._hovered_markup_id != self._selected_item_id
                and hovered_cm is None
            )
            else None
        )
        if hovered_cm is not None and (hovered_cm.text.strip() or hovered_cm.replies):
            ro_cm = self.is_comment_readonly(hovered_cm)
            self._paint_comment_callout(
                painter,
                self._rect_pt_to_px(self._comment_rect_pt(hovered_cm)),
                hovered_cm.text,
                hovered_cm.color_rgb,
                hint_text="Read-only · Double-click to reply" if ro_cm else "Click to select · Double-click to edit",
                author=hovered_cm.author,
                replies=hovered_cm.replies,
                resolved=hovered_cm.resolved,
                readonly=ro_cm,
            )
        elif hovered_mk is not None and (hovered_mk.comment.strip() or hovered_mk.replies):
            ro_mk = self.is_markup_readonly(hovered_mk)
            self._paint_comment_callout(
                painter,
                self._rect_pt_to_px(self._markup_rect_pt(hovered_mk)),
                hovered_mk.comment,
                hovered_mk.color_rgb,
                hint_text="Read-only · Right-click to reply" if ro_mk else "Double-click or right-click to edit",
                quote_text=hovered_mk.quoted_text,
                author=hovered_mk.author,
                replies=hovered_mk.replies,
                resolved=hovered_mk.resolved,
                readonly=ro_mk,
            )

        # Highlight prescribed unsigned signature boxes ("Click to sign")
        if self._sig_fields:
            for sf in self._sig_fields:
                if sf.is_signed:
                    continue
                if (
                    self._active_sig_field_name == sf.field_name
                    and self._sig_rect_pt is not None
                ):
                    continue
                x0, y0, x1, y1 = sf.rect_pt
                s_rect_px = self._rect_pt_to_px(QRectF(x0, y0, x1 - x0, y1 - y0))
                painter.setPen(QPen(QColor(37, 99, 235, 200), 1.6, Qt.PenStyle.DashLine))
                painter.setBrush(QColor(37, 99, 235, 32))
                painter.drawRect(s_rect_px)

                label_font = QFont(self.font())
                label_font.setBold(True)
                label_px = max(8, min(14, round(min(s_rect_px.height() * 0.35, s_rect_px.width() * 0.12))))
                label_font.setPixelSize(label_px)
                painter.setFont(label_font)
                painter.setPen(QColor(29, 78, 216, 220))
                painter.drawText(s_rect_px, Qt.AlignmentFlag.AlignCenter, "Click to sign")

        # Draw signature box & live WYSIWYG stamp preview
        if self._sig_rect_pt is not None:
            box_px = self._rect_pt_to_px(self._sig_rect_pt)
            if self._stamp_pixmap is not None:
                painter.drawPixmap(box_px.toRect(), self._stamp_pixmap)
            else:
                painter.fillRect(box_px, QColor(45, 95, 165, 38))

            pen = QPen(QColor(37, 99, 235), 1.6, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(box_px)

            if (
                self._sig_rect_pt.width() >= MIN_BOX_W_PT
                and self._sig_rect_pt.height() >= MIN_BOX_H_PT
            ):
                handle = self._handle_rect_px(box_px)
                painter.setPen(QPen(QColor(255, 255, 255), 1.2))
                painter.setBrush(QColor(37, 99, 235))
                painter.drawRect(handle)

        # Draw Shift+Click/Drag marquee selection rectangle
        if (
            self._drag_mode == "marquee_select"
            and self._marquee_start_pt is not None
            and self._marquee_cur_pt is not None
        ):
            mrect_px = self._rect_pt_to_px(
                QRectF(self._marquee_start_pt, self._marquee_cur_pt).normalized()
            )
            painter.setPen(QPen(QColor(37, 99, 235), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(59, 130, 246, 38))
            painter.drawRect(mrect_px)

        # Subtle page frame border
        painter.setPen(QPen(QColor(175, 184, 198), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def _paint_comment_callout(
        self,
        painter: QPainter,
        anchor_rect: QRectF,
        text: str,
        color_rgb: tuple[float, float, float],
        hint_text: str,
        quote_text: str = "",
        author: str = "",
        replies: Sequence[CommentReply] = (),
        resolved: bool = False,
        readonly: bool = False,
    ) -> None:
        """Render a crisp, high-contrast floating comment card with author and replies."""
        meta_font = QFont(self.font())
        meta_font.setPixelSize(max(10, round(10.5 * self._zoom)))
        meta_font.setBold(True)
        body_font = QFont(self.font())
        body_font.setPixelSize(max(12, round(12.5 * self._zoom)))
        quote_font = QFont(self.font())
        quote_font.setPixelSize(max(10, round(10.5 * self._zoom)))
        quote_font.setItalic(True)
        reply_font = QFont(self.font())
        reply_font.setPixelSize(max(11, round(11.0 * self._zoom)))
        hint_font = QFont(self.font())
        hint_font.setPixelSize(max(10, round(10.0 * self._zoom)))

        fm_meta = QFontMetricsF(meta_font)
        fm = QFontMetricsF(body_font)
        fm_quote = QFontMetricsF(quote_font)
        fm_reply = QFontMetricsF(reply_font)
        fm_hint = QFontMetricsF(hint_font)

        max_card_w = min(330.0, max(200.0, self.width() - 20.0))
        pad_x, pad_y = 10.0, 8.0
        inner_w = max(80.0, max_card_w - 2.0 * pad_x)

        meta_parts: list[str] = []
        if author.strip():
            meta_parts.append(author.strip())
        if resolved:
            meta_parts.append("Resolved ✓")
        if readonly:
            meta_parts.append("Read-only")
        meta_display = " · ".join(meta_parts)
        meta_bound = (
            fm_meta.boundingRect(
                QRectF(0.0, 0.0, inner_w, 60.0),
                Qt.TextFlag.TextWordWrap,
                meta_display,
            )
            if meta_display
            else QRectF()
        )
        meta_gap = 4.0 if meta_display else 0.0

        clean_quote = " ".join(quote_text.split()).strip()
        if len(clean_quote) > 88:
            clean_quote = clean_quote[:85] + "..."
        quote_display = f'“{clean_quote}”' if clean_quote else ""
        quote_bound = (
            fm_quote.boundingRect(
                QRectF(0.0, 0.0, inner_w, 120.0),
                Qt.TextFlag.TextWordWrap,
                quote_display,
            )
            if quote_display
            else QRectF()
        )
        quote_gap = 4.0 if quote_display else 0.0

        body_text = text.strip()
        text_bound = (
            fm.boundingRect(
                QRectF(0.0, 0.0, inner_w, 1000.0),
                Qt.TextFlag.TextWordWrap,
                body_text,
            )
            if body_text
            else QRectF()
        )

        reply_lines: list[str] = []
        if replies:
            if len(replies) > 3:
                reply_lines.append(f"+ {len(replies) - 3} earlier reply(s)")
            for rep in replies[-3:]:
                who = (rep.author or "").strip() or "Reply"
                reply_lines.append(f"↳ {who}: {rep.text.strip()}")
        reply_display = "\n".join(reply_lines)
        reply_bound = (
            fm_reply.boundingRect(
                QRectF(0.0, 0.0, inner_w, 500.0),
                Qt.TextFlag.TextWordWrap,
                reply_display,
            )
            if reply_display
            else QRectF()
        )
        reply_gap = 5.0 if reply_display else 0.0

        hint_bound = fm_hint.boundingRect(
            QRectF(0.0, 0.0, inner_w, 100.0),
            Qt.AlignmentFlag.AlignLeft,
            hint_text,
        )
        card_w = min(
            max_card_w,
            max(
                meta_bound.width(),
                quote_bound.width(),
                text_bound.width(),
                reply_bound.width(),
                hint_bound.width(),
                150.0,
            )
            + 2.0 * pad_x,
        )
        card_h = min(
            max(68.0, self.height() - 16.0),
            meta_bound.height()
            + meta_gap
            + quote_bound.height()
            + quote_gap
            + text_bound.height()
            + reply_gap
            + reply_bound.height()
            + hint_bound.height()
            + 2.0 * pad_y
            + 10.0,
        )

        card_x = anchor_rect.right() + 8.0
        if card_x + card_w > self.width() - 6.0:
            card_x = anchor_rect.left() - 8.0 - card_w
        if card_x < 6.0 or card_x + card_w > self.width() - 6.0:
            card_x = max(6.0, min(anchor_rect.left(), max(6.0, self.width() - card_w - 6.0)))
        card_y = anchor_rect.bottom() + 6.0 if anchor_rect.width() > 26.0 else anchor_rect.top() - 4.0
        if card_y + card_h > self.height() - 6.0:
            card_y = anchor_rect.top() - 6.0 - card_h
        card_y = max(6.0, min(card_y, max(6.0, self.height() - card_h - 6.0)))
        card_rect = QRectF(card_x, card_y, card_w, card_h)

        r, g, b = color_rgb
        accent = QColor.fromRgbF(r, g, b).darker(135)
        if self._dark_mode:
            bg_col = QColor(30, 30, 32, 245)
            fg_col = QColor("#e4e4e7")
            hint_col = QColor("#a1a1aa")
            meta_col = QColor("#34d399") if resolved else QColor("#93c5fd")
        else:
            bg_col = QColor(255, 251, 235, 248)
            fg_col = QColor("#1e293b")
            hint_col = QColor("#64748b")
            meta_col = QColor("#15803d") if resolved else QColor("#1d4ed8")

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 45))
        painter.drawRoundedRect(card_rect.translated(2.0, 3.0), 8.0, 8.0)

        painter.setPen(QPen(accent, 1.8))
        painter.setBrush(bg_col)
        painter.drawRoundedRect(card_rect, 8.0, 8.0)

        cur_top = card_rect.top() + pad_y
        if meta_display:
            m_rect = QRectF(
                card_rect.left() + pad_x,
                cur_top,
                card_rect.width() - 2.0 * pad_x,
                meta_bound.height() + 2.0,
            )
            painter.setFont(meta_font)
            painter.setPen(meta_col)
            painter.drawText(
                m_rect,
                Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                meta_display,
            )
            cur_top += meta_bound.height() + meta_gap

        if quote_display:
            q_rect = QRectF(
                card_rect.left() + pad_x,
                cur_top,
                card_rect.width() - 2.0 * pad_x,
                quote_bound.height() + 2.0,
            )
            painter.setFont(quote_font)
            painter.setPen(hint_col)
            painter.drawText(
                q_rect,
                Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                quote_display,
            )
            cur_top += quote_bound.height() + quote_gap

        bottom_limit = card_rect.bottom() - pad_y - hint_bound.height() - 4.0
        if body_text:
            text_h = max(12.0, min(text_bound.height() + 4.0, bottom_limit - cur_top))
            text_rect = QRectF(
                card_rect.left() + pad_x,
                cur_top,
                card_rect.width() - 2.0 * pad_x,
                text_h,
            )
            painter.setFont(body_font)
            painter.setPen(fg_col)
            painter.drawText(
                text_rect,
                Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                body_text,
            )
            cur_top += text_h + (reply_gap if reply_display else 0.0)

        if reply_display and cur_top < bottom_limit - 8.0:
            r_rect = QRectF(
                card_rect.left() + pad_x,
                cur_top,
                card_rect.width() - 2.0 * pad_x,
                max(12.0, bottom_limit - cur_top),
            )
            painter.setFont(reply_font)
            painter.setPen(hint_col)
            painter.drawText(
                r_rect,
                Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                reply_display,
            )

        hint_rect = card_rect.adjusted(pad_x, pad_y, -pad_x, -pad_y)
        painter.setFont(hint_font)
        painter.setPen(hint_col)
        painter.drawText(
            hint_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
            hint_text,
        )

    def _paint_shape(
        self,
        painter: QPainter,
        kind: str,
        x0_pt: float,
        y0_pt: float,
        x1_pt: float,
        y1_pt: float,
        color_rgb: tuple[float, float, float],
        line_width: float,
    ) -> None:
        r, g, b = color_rgb
        pen = QPen(
            QColor.fromRgbF(r, g, b),
            max(1.0, float(line_width) * self._zoom),
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        if kind == "rect":
            rect_px = self._rect_pt_to_px(
                QRectF(min(x0_pt, x1_pt), min(y0_pt, y1_pt), abs(x1_pt - x0_pt), abs(y1_pt - y0_pt))
            )
            painter.drawRect(rect_px)
        elif kind == "ellipse":
            rect_px = self._rect_pt_to_px(
                QRectF(min(x0_pt, x1_pt), min(y0_pt, y1_pt), abs(x1_pt - x0_pt), abs(y1_pt - y0_pt))
            )
            painter.drawEllipse(rect_px)
        elif kind == "arrow":
            p0 = QPointF(x0_pt * self._zoom, y0_pt * self._zoom)
            p1 = QPointF(x1_pt * self._zoom, y1_pt * self._zoom)
            painter.drawLine(p0, p1)
            dx = p1.x() - p0.x()
            dy = p1.y() - p0.y()
            length = math.hypot(dx, dy)
            if length >= 6.0:
                angle = math.atan2(dy, dx)
                head_len = min(16.0 * self._zoom, max(7.0 * self._zoom, length * 0.25))
                spread = math.radians(28.0)
                for sign in (-1.0, 1.0):
                    hx = p1.x() - head_len * math.cos(angle + sign * spread)
                    hy = p1.y() - head_len * math.sin(angle + sign * spread)
                    painter.drawLine(p1, QPointF(hx, hy))

    @staticmethod
    def _paint_multiply_highlight(
        painter: QPainter,
        rect_px: QRectF,
        color_rgb: tuple[float, float, float],
        opacity: float,
    ) -> None:
        """Render highlight with multiply blending so underlying black text stays crisp."""
        r, g, b = color_rgb
        a = max(0.10, min(0.90, float(opacity)))
        tinted = QColor.fromRgbF(
            1.0 - (1.0 - max(0.0, min(1.0, r))) * a,
            1.0 - (1.0 - max(0.0, min(1.0, g))) * a,
            1.0 - (1.0 - max(0.0, min(1.0, b))) * a,
        )
        painter.save()
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        painter.fillRect(rect_px, tinted)
        painter.restore()
