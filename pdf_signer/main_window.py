"""Main Qt6 window for Linux PDF Signer (continuous viewer + fill-by-default)."""

from __future__ import annotations

import copy
import html
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

import pymupdf
from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QFontMetrics,
    QIcon,
    QImage,
    QIntValidator,
    QKeyEvent,
    QKeySequence,
    QPainter,
    QPalette,
    QPixmap,
    QResizeEvent,
    QShortcut,
    QShowEvent,
    QWheelEvent,
)
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTabBar,
    QTabWidget,
    QTextEdit,
    QToolBar,
    QToolButton,
    QToolTip,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .canvas import PdfPageCanvas
from .cert_sources import (
    IS_WINDOWS,
    find_nss_databases,
    find_pkcs11_modules,
    list_nss_personal_certs,
    list_pkcs11_tokens,
    list_windows_store_certs,
    load_nss_certificate,
    load_pkcs11_cert_info,
    load_windows_store_cert_info,
)
from .cert_utils import CertificateInfo, load_certificate_info
from .color_picker import ColorSwatchBar, FloatingColorPopover
from .dialogs import (
    DocumentPropertiesDialog,
    IconPickerDialog,
    PageRangeDialog,
    PdfPasswordDialog,
    SignaturePadDialog,
    run_with_progress,
)
from .fonts import qt_font_family
from .form_tools import (
    COMMENT_COLORS,
    HIGHLIGHT_COLORS,
    INK_COLORS,
    SHAPE_COLORS,
    STRIKEOUT_COLORS,
    TEXT_COLORS,
    UNDERLINE_COLORS,
    CommentAnnotation,
    CommentReply,
    ImageAnnotation,
    InkAnnotation,
    MarkupAnnotation,
    ShapeAnnotation,
    SigFieldInfo,
    TextOverlay,
    apply_form_and_overlays_to_pdf,
    is_external_author,
    list_page_comments,
    list_page_form_fields,
    list_page_inks,
    list_page_markup_comments,
    list_page_shapes,
    list_page_sig_fields,
    set_widget_value,
)
from .inspector import SignatureInspection, inspect_pdf_signatures
from .icons import chevron_icon_path, make_svg_icon
from .print_dialog import (
    PrintDialog,
    PrintJobConfig,
    apply_os_window_theme,
    build_lp_command,
    discover_cups_printers,
    sanitize_page_range,
)
from .page_ops import (
    delete_pages_from_pdf,
    extract_pages_from_pdf,
    get_document_properties,
    merge_pdf_into,
    reorder_pages_in_pdf,
)
from .presentation import PresentationWindow
from .settings import (
    APP_ICON_CHOICES,
    UI_SCALES,
    AppSettings,
    default_comment_author,
    delete_cert_password,
    get_cert_password,
    get_config_path,
    install_user_desktop_icon,
    load_settings,
    push_recent_file,
    remove_saved_cert,
    resolve_app_icon_path,
    save_cert_password,
    save_settings,
    upsert_saved_cert,
)
from .signer import TSA_PRESETS, resolve_tsa_url, sign_pdf
from .stamp import (
    ACCENT_COLORS,
    FONT_FAMILIES,
    STYLE_ALLOWED_FONTS,
    STYLE_PRESETS,
    StampConfig,
)
from .theme_widgets import apply_combo_delegate


DEFAULT_BASE_ZOOM: float = 1.4
APP_DISPLAY_NAME: str = "CurlPDF"
_NAV_PANEL_MIN_W: int = 232

_TOOL_KEY_SHORTCUTS: dict[int, str] = {
    int(Qt.Key.Key_V): "select",
    int(Qt.Key.Key_T): "text",
    int(Qt.Key.Key_K): "check",
    int(Qt.Key.Key_X): "cross",
    int(Qt.Key.Key_H): "highlight",
    int(Qt.Key.Key_U): "underline",
    int(Qt.Key.Key_S): "strikeout",
    int(Qt.Key.Key_R): "shape",
    int(Qt.Key.Key_D): "ink",
    int(Qt.Key.Key_I): "image",
    int(Qt.Key.Key_C): "comment",
    int(Qt.Key.Key_G): "sign",
}


@dataclass
class _DocTabState:
    """All per-document state for an open PDF tab."""

    doc: Optional[pymupdf.Document]
    pdf_path: str
    scroll: PdfScrollArea
    pages_container: QWidget
    pages_layout: QGridLayout
    page_canvases: list[PdfPageCanvas] = field(default_factory=list)
    page_index: int = 0
    sig_page_index: Optional[int] = None
    sig_field_name: Optional[str] = None
    zoom: float = DEFAULT_BASE_ZOOM
    pdf_password: str = ""
    overlays_by_page: dict[int, list[TextOverlay]] = field(default_factory=dict)
    markups_by_page: dict[int, list[MarkupAnnotation]] = field(default_factory=dict)
    shapes_by_page: dict[int, list[ShapeAnnotation]] = field(default_factory=dict)
    inks_by_page: dict[int, list[InkAnnotation]] = field(default_factory=dict)
    images_by_page: dict[int, list[ImageAnnotation]] = field(default_factory=dict)
    comments_by_page: dict[int, list[CommentAnnotation]] = field(default_factory=dict)
    initial_comment_xrefs: list[tuple[int, int]] = field(default_factory=list)
    initial_comments_sig: list[tuple] = field(default_factory=list)
    initial_markup_xrefs: list[tuple[int, int]] = field(default_factory=list)
    initial_markups_sig: list[tuple] = field(default_factory=list)
    initial_shape_xrefs: list[tuple[int, int]] = field(default_factory=list)
    initial_shapes_sig: list[tuple] = field(default_factory=list)
    initial_ink_xrefs: list[tuple[int, int]] = field(default_factory=list)
    initial_inks_sig: list[tuple] = field(default_factory=list)
    page_rotations: dict[int, int] = field(default_factory=dict)
    base_page_rotations: dict[int, int] = field(default_factory=dict)
    view_rotation: int = 0
    form_values: dict[tuple[int, int], object] = field(default_factory=dict)
    initial_form_values: dict[tuple[int, int], object] = field(default_factory=dict)
    undo_stack: list[tuple] = field(default_factory=list)
    redo_stack: list[tuple] = field(default_factory=list)
    current_snapshot: Optional[tuple] = None
    comments_panel_open: bool = False
    toc_dirty: bool = False


class PdfScrollArea(QScrollArea):
    """Scroll area supporting smooth wheel scrolling, Shift+Wheel horizontal scroll, and Ctrl+Wheel zoom."""

    zoomRequested = Signal(float)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier:
            delta_y = event.angleDelta().y()
            if delta_y != 0:
                self.zoomRequested.emit(0.15 if delta_y > 0 else -0.15)
            event.accept()
            return
        if mods & Qt.KeyboardModifier.ShiftModifier:
            delta = event.angleDelta().y() or event.angleDelta().x()
            if delta != 0:
                hbar = self.horizontalScrollBar()
                step = max(20, int(round(hbar.singleStep() * 2.5)))
                px_delta = int(round((delta / 120.0) * step))
                if px_delta == 0:
                    px_delta = 1 if delta > 0 else -1
                hbar.setValue(hbar.value() - px_delta)
            event.accept()
            return
        super().wheelEvent(event)


class MainWindow(QMainWindow):
    """Adobe-inspired continuous PDF viewer for filling, marking up, inspecting, and signing."""

    def __init__(self, initial_pdf: Optional[str] = None) -> None:
        super().__init__()
        self.setWindowTitle(APP_DISPLAY_NAME)
        self.resize(1640, 860)
        self.setAcceptDrops(True)

        self._doc_tabs: list[_DocTabState] = []
        self._active_tab_idx: int = -1

        self._doc: Optional[pymupdf.Document] = None
        self._pdf_path: Optional[str] = None
        self._pdf_password: str = ""
        self._page_index: int = 0
        self._sig_page_index: Optional[int] = None
        self._sig_field_name: Optional[str] = None
        self._zoom: float = DEFAULT_BASE_ZOOM
        self._two_page_view: bool = False

        self._page_canvases: list[PdfPageCanvas] = []
        self._empty_canvas: Optional[PdfPageCanvas] = None
        self._syncing_boxes: bool = False
        self._dark_mode: bool = False
        self._presentation_win: Optional[PresentationWindow] = None

        self._scroll_prefetch_timer = QTimer(self)
        self._scroll_prefetch_timer.setSingleShot(True)
        self._scroll_prefetch_timer.timeout.connect(self._prefetch_buffer_pages)

        self._zoom_render_timer = QTimer(self)
        self._zoom_render_timer.setSingleShot(True)
        self._zoom_render_timer.timeout.connect(self._render_visible_pages_crisp)

        # Active loaded certificate state
        self._cert_info: Optional[CertificateInfo] = None
        self._cert_password: str = ""
        self._nss_p12_bytes: Optional[bytes] = None
        self._nss_p12_password: str = ""
        self._pkcs11_module: Optional[str] = None
        self._pkcs11_pin: str = ""
        self._pkcs11_token: Optional[str] = None
        self._win_cert_thumbprint: Optional[str] = None

        self._sig_image_path: Optional[str] = None
        self._pending_image_path: str = ""
        self._pending_image_bytes: bytes = b""
        self._pending_image_aspect: float = 1.5
        self._overlays_by_page: dict[int, list[TextOverlay]] = {}
        self._markups_by_page: dict[int, list[MarkupAnnotation]] = {}
        self._shapes_by_page: dict[int, list[ShapeAnnotation]] = {}
        self._inks_by_page: dict[int, list[InkAnnotation]] = {}
        self._images_by_page: dict[int, list[ImageAnnotation]] = {}
        self._comments_by_page: dict[int, list[CommentAnnotation]] = {}
        self._initial_comment_xrefs: list[tuple[int, int]] = []
        self._initial_comments_sig: list[tuple] = []
        self._initial_markup_xrefs: list[tuple[int, int]] = []
        self._initial_markups_sig: list[tuple] = []
        self._initial_shape_xrefs: list[tuple[int, int]] = []
        self._initial_shapes_sig: list[tuple] = []
        self._initial_ink_xrefs: list[tuple[int, int]] = []
        self._initial_inks_sig: list[tuple] = []
        self._page_rotations: dict[int, int] = {}
        self._base_page_rotations: dict[int, int] = {}
        self._view_rotation: int = 0
        self._toc_dirty: bool = False
        self._form_values: dict[tuple[int, int], object] = {}
        self._initial_form_values: dict[tuple[int, int], object] = {}
        self._search_matches: list[tuple[int, tuple[float, float, float, float]]] = []
        self._search_idx: int = -1
        self._undo_stack: list[tuple] = []
        self._redo_stack: list[tuple] = []
        self._current_snapshot: Optional[tuple] = None
        self._restoring_snapshot: bool = False
        self._current_mode: str = "select"
        self._settings: AppSettings = load_settings()
        self._suppress_save: bool = True
        self._side_panel_open: bool = False
        self._comments_panel_open: bool = False
        self._comments_panel_w: int = 0
        self._shown_once: bool = False

        # Apply saved UI scale font BEFORE building widgets so initial sizes match cleanly
        init_scale = (
            self._settings.ui_scale
            if self._settings.ui_scale in UI_SCALES
            else "compact"
        )
        init_factor = UI_SCALES[init_scale][1]
        app = QApplication.instance()
        if app is not None:
            f = app.font()
            f.setPointSize(max(9, round(10 * init_factor)))
            app.setFont(f)

        self._build_ui()
        self._apply_settings_to_ui()
        self._suppress_save = False

        self._update_stamp_preview()
        self._update_controls()
        if IS_WINDOWS:
            self._refresh_windows_store_certs()
        else:
            self._refresh_nss_databases()
        self._refresh_pkcs11_modules()
        self._try_autoload_last_cert()

        if initial_pdf:
            self.open_pdf(initial_pdf)

    @property
    def canvas(self) -> PdfPageCanvas:
        """Return the currently active page canvas (or placeholder when empty)."""
        if self._page_canvases and 0 <= self._page_index < len(self._page_canvases):
            return self._page_canvases[self._page_index]
        assert self._empty_canvas is not None
        return self._empty_canvas

    def _build_ui(self) -> None:
        # Top Toolbar (clean file, undo/redo, page, zoom, presentation & UI scale)
        self._toolbar = QToolBar("Main Toolbar")
        toolbar = self._toolbar
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(toolbar)

        self._recent_menu = QMenu(self)
        self._act_open = QAction(make_svg_icon("open"), "Open", self)
        self._act_open.setToolTip("Open PDF (Ctrl+O) — open dropdown for Recent Files")
        self._act_open.setMenu(self._recent_menu)
        self._act_open.triggered.connect(self._on_open_pdf)
        toolbar.addAction(self._act_open)
        btn_open = toolbar.widgetForAction(self._act_open)
        if isinstance(btn_open, QToolButton):
            btn_open.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

        self._act_save_as = QAction("Save As...", self)
        self._act_save_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self._act_save_as.setToolTip("Save PDF under a new filename (Ctrl+Shift+S)")
        self._act_save_as.triggered.connect(self._on_save_as_pdf)
        self.addAction(self._act_save_as)

        self._save_menu = QMenu(self)
        self._save_menu.addAction(self._act_save_as)

        self._act_save_filled = QAction(make_svg_icon("save"), "Save", self)
        self._act_save_filled.setShortcut(QKeySequence.StandardKey.Save)
        self._act_save_filled.setToolTip(
            "Save changes to the current PDF (Ctrl+S) or use dropdown for Save As..."
        )
        self._act_save_filled.setMenu(self._save_menu)
        self._act_save_filled.triggered.connect(self._on_save_pdf)
        toolbar.addAction(self._act_save_filled)
        btn_save = toolbar.widgetForAction(self._act_save_filled)
        if isinstance(btn_save, QToolButton):
            btn_save.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

        self._act_print = QAction(make_svg_icon("print"), "Print", self)
        self._act_print.setShortcut(QKeySequence.StandardKey.Print)
        self._act_print.setToolTip("Print PDF (Ctrl+P)")
        self._act_print.triggered.connect(self._on_print_pdf)
        toolbar.addAction(self._act_print)

        self._act_properties = QAction(make_svg_icon("properties"), "", self)
        self._act_properties.setShortcut(QKeySequence("Ctrl+I"))
        self._act_properties.setToolTip("Document Properties & Metadata (Ctrl+I)")
        self._act_properties.triggered.connect(self._on_show_properties)
        toolbar.addAction(self._act_properties)
        btn_props = toolbar.widgetForAction(self._act_properties)
        if isinstance(btn_props, QToolButton):
            btn_props.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

        toolbar.addSeparator()

        self._act_undo = QAction(make_svg_icon("undo"), "", self)
        self._act_undo.setToolTip("Undo last edit (Ctrl+Z)")
        self._act_undo.triggered.connect(self._on_undo)
        toolbar.addAction(self._act_undo)
        btn_undo = toolbar.widgetForAction(self._act_undo)
        if isinstance(btn_undo, QToolButton):
            btn_undo.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

        self._act_redo = QAction(make_svg_icon("redo"), "", self)
        self._act_redo.setToolTip("Redo edit (Ctrl+Y / Ctrl+Shift+Z)")
        self._act_redo.triggered.connect(self._on_redo)
        toolbar.addAction(self._act_redo)
        btn_redo = toolbar.widgetForAction(self._act_redo)
        if isinstance(btn_redo, QToolButton):
            btn_redo.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

        self._act_find = QAction(make_svg_icon("search"), "Find", self)
        self._act_find.setShortcut(QKeySequence.StandardKey.Find)
        self._act_find.setToolTip("Find text in document (Ctrl+F)")
        self._act_find.triggered.connect(self._show_search_bar)
        toolbar.addAction(self._act_find)

        toolbar.addSeparator()

        self._act_prev = QAction("◀", self)
        self._act_prev.setToolTip("Scroll to previous page")
        self._act_prev.triggered.connect(self._on_prev_page)
        toolbar.addAction(self._act_prev)

        self._spin_page = QSpinBox()
        self._spin_page.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self._spin_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._spin_page.setRange(0, 0)
        self._spin_page.setValue(0)
        self._spin_page.setToolTip("Jump to page number")
        self._spin_page.setFixedWidth(48)
        self._spin_page.valueChanged.connect(self._on_page_spin_changed)
        toolbar.addWidget(self._spin_page)

        self._lbl_page_total = QLabel("/ 0")
        toolbar.addWidget(self._lbl_page_total)

        self._act_next = QAction("▶", self)
        self._act_next.setToolTip("Scroll to next page")
        self._act_next.triggered.connect(self._on_next_page)
        toolbar.addAction(self._act_next)

        toolbar.addSeparator()

        self._lbl_zoom = QLabel("View:")
        toolbar.addWidget(self._lbl_zoom)

        self._act_zoom_out = QAction("−", self)
        zoom_out_seqs: list[QKeySequence] = []
        seen_zo: set[str] = set()
        for ks in (QKeySequence.StandardKey.ZoomOut, "Ctrl+-"):
            seq = QKeySequence(ks)
            s_txt = seq.toString()
            if s_txt and s_txt not in seen_zo:
                seen_zo.add(s_txt)
                zoom_out_seqs.append(seq)
        self._act_zoom_out.setShortcuts(zoom_out_seqs)
        self._act_zoom_out.setToolTip("Zoom out (Ctrl+-)")
        self._act_zoom_out.triggered.connect(lambda: self._adjust_zoom(-0.10))
        toolbar.addAction(self._act_zoom_out)

        self._combo_zoom = QComboBox()
        self._combo_zoom.setEditable(True)
        self._combo_zoom.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._combo_zoom.setFixedWidth(84)
        self._combo_zoom.setToolTip(
            "Zoom percentage (35%–800%) — select or type any integer"
        )
        for zp in (
            "50%",
            "75%",
            "100%",
            "125%",
            "150%",
            "200%",
            "250%",
            "300%",
            "400%",
            "500%",
            "600%",
            "800%",
        ):
            self._combo_zoom.addItem(zp)
        self._combo_zoom.setCurrentText("100%")
        zoom_le = self._combo_zoom.lineEdit()
        if zoom_le is not None:
            zoom_le.setAlignment(Qt.AlignmentFlag.AlignCenter)
            zoom_le.editingFinished.connect(self._on_zoom_combo_committed)
            zoom_le.returnPressed.connect(self._on_zoom_combo_committed)
        self._combo_zoom.currentIndexChanged.connect(
            lambda _idx: self._on_zoom_combo_committed()
        )
        toolbar.addWidget(self._combo_zoom)

        self._act_zoom_in = QAction("+", self)
        zoom_in_seqs: list[QKeySequence] = []
        seen_zi: set[str] = set()
        for ks in (QKeySequence.StandardKey.ZoomIn, "Ctrl++", "Ctrl+="):
            seq = QKeySequence(ks)
            s_txt = seq.toString()
            if s_txt and s_txt not in seen_zi:
                seen_zi.add(s_txt)
                zoom_in_seqs.append(seq)
        self._act_zoom_in.setShortcuts(zoom_in_seqs)
        self._act_zoom_in.setToolTip("Zoom in (Ctrl++)")
        self._act_zoom_in.triggered.connect(lambda: self._adjust_zoom(+0.10))
        toolbar.addAction(self._act_zoom_in)

        self._act_fit_width = QAction("Fit", self)
        self._act_fit_width.setToolTip("Fit page width")
        self._act_fit_width.triggered.connect(self._on_fit_width)
        toolbar.addAction(self._act_fit_width)

        self._act_fit_page = QAction(make_svg_icon("fit_page"), "", self)
        self._act_fit_page.setToolTip("Fit whole page in viewport")
        self._act_fit_page.triggered.connect(self._on_fit_page)
        toolbar.addAction(self._act_fit_page)
        btn_fp = toolbar.widgetForAction(self._act_fit_page)
        if isinstance(btn_fp, QToolButton):
            btn_fp.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

        self._act_two_page = QAction(make_svg_icon("two_page"), "", self)
        self._act_two_page.setCheckable(True)
        self._act_two_page.setToolTip("Toggle Two-Page / Facing View")
        self._act_two_page.toggled.connect(self._on_toggle_two_page)
        toolbar.addAction(self._act_two_page)
        btn_tp = toolbar.widgetForAction(self._act_two_page)
        if isinstance(btn_tp, QToolButton):
            btn_tp.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

        self._rotate_menu = QMenu(self)
        act_rot_cw = self._rotate_menu.addAction("Rotate View +90° CW (Display only)")
        act_rot_cw.triggered.connect(lambda: self._on_rotate_view(90))
        act_rot_ccw = self._rotate_menu.addAction("Rotate View −90° CCW (Display only)")
        act_rot_ccw.triggered.connect(lambda: self._on_rotate_view(-90))
        act_rot_reset = self._rotate_menu.addAction("Reset View Rotation (0°)")
        act_rot_reset.triggered.connect(lambda: self._on_rotate_view(0, absolute=True))

        self._act_rotate = QAction(make_svg_icon("rotate"), "Rotate", self)
        self._act_rotate.setToolTip("Rotate view 90° clockwise (display only)")
        self._act_rotate.setMenu(self._rotate_menu)
        self._act_rotate.triggered.connect(lambda: self._on_rotate_view(90))
        toolbar.addAction(self._act_rotate)
        btn_rot = toolbar.widgetForAction(self._act_rotate)
        if isinstance(btn_rot, QToolButton):
            btn_rot.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

        toolbar.addSeparator()

        self._act_nav_panel = QAction(make_svg_icon("pages"), "Pages", self)
        self._act_nav_panel.setCheckable(True)
        self._act_nav_panel.setChecked(False)
        self._act_nav_panel.setEnabled(False)
        self._act_nav_panel.setToolTip("Show / hide left Pages & Contents panel")
        self._act_nav_panel.toggled.connect(self._on_toggle_nav_panel)
        toolbar.addAction(self._act_nav_panel)

        self._act_comments_panel = QAction(make_svg_icon("comment"), "Comments", self)
        self._act_comments_panel.setCheckable(True)
        self._act_comments_panel.setChecked(False)
        self._act_comments_panel.setEnabled(False)
        self._act_comments_panel.setToolTip("Show / hide left Comments history panel")
        self._act_comments_panel.toggled.connect(self._on_toggle_comments_panel)
        toolbar.addAction(self._act_comments_panel)

        self._act_add_bookmark = QAction(make_svg_icon("bookmark"), "Bookmark", self)
        self._act_add_bookmark.setEnabled(False)
        self._act_add_bookmark.setToolTip("Add a bookmark at the current view")
        self._act_add_bookmark.triggered.connect(self._on_add_bookmark)
        toolbar.addAction(self._act_add_bookmark)

        self._act_side_panel = QAction("Panel", self)
        self._act_side_panel.setCheckable(True)
        self._act_side_panel.setChecked(False)
        self._act_side_panel.setToolTip("Show / hide right tool & signature panel")
        self._act_side_panel.toggled.connect(self._on_toggle_side_panel)

        toolbar.addSeparator()

        self._act_reader = QAction(make_svg_icon("reader"), "Reader", self)
        self._act_reader.setCheckable(True)
        self._act_reader.setShortcut(QKeySequence("F11"))
        self._act_reader.setToolTip("Hide side panels for distraction-free reading (F11)")
        self._act_reader.toggled.connect(self._on_toggle_reader_mode)
        toolbar.addAction(self._act_reader)

        self._act_present = QAction(make_svg_icon("present"), "Present", self)
        self._act_present.setShortcut(QKeySequence("F5"))
        self._act_present.setToolTip("Full-screen PDF presentation mode (F5)")
        self._act_present.triggered.connect(self._on_present)
        toolbar.addAction(self._act_present)

        tb_spacer = QWidget()
        tb_spacer.setMinimumWidth(0)
        tb_spacer.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        toolbar.addWidget(tb_spacer)

        toolbar.addSeparator()

        self._act_dark_theme = QAction(make_svg_icon("moon"), "Dark", self)
        self._act_dark_theme.setCheckable(True)
        self._act_dark_theme.setToolTip("Toggle Light / Dark theme")
        self._act_dark_theme.toggled.connect(self._on_theme_toggled)

        self._lbl_ui_scale_tb = QLabel("UI:")
        toolbar.addWidget(self._lbl_ui_scale_tb)

        self._combo_ui_scale_tb = QComboBox()
        self._combo_ui_scale_tb.setToolTip("Interface text and button size (100%–165%)")
        for key, (label, _factor) in UI_SCALES.items():
            self._combo_ui_scale_tb.addItem(label, userData=key)
        self._combo_ui_scale_tb.currentIndexChanged.connect(
            self._on_toolbar_ui_scale_changed
        )
        toolbar.addWidget(self._combo_ui_scale_tb)
        self._combo_ui_scale = self._combo_ui_scale_tb

        # Global Undo / Redo shortcuts (delegating to QLineEdit when typing)
        self._sc_undo = QShortcut(QKeySequence.StandardKey.Undo, self)
        self._sc_undo.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_undo.activated.connect(self._on_shortcut_undo)

        self._sc_redo = QShortcut(QKeySequence.StandardKey.Redo, self)
        self._sc_redo.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_redo.activated.connect(self._on_shortcut_redo)

        self._sc_redo_y = QShortcut(QKeySequence("Ctrl+Y"), self)
        self._sc_redo_y.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_redo_y.activated.connect(self._on_shortcut_redo)

        self._sc_close_tab = QShortcut(QKeySequence("Ctrl+W"), self)
        self._sc_close_tab.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_close_tab.activated.connect(
            lambda: self.close_tab(self._active_tab_idx, confirm=True)
        )

        self._sc_next_tab = QShortcut(QKeySequence("Ctrl+Tab"), self)
        self._sc_next_tab.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_next_tab.activated.connect(lambda: self._cycle_doc_tab(1))

        self._sc_prev_tab = QShortcut(QKeySequence("Ctrl+Shift+Tab"), self)
        self._sc_prev_tab.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_prev_tab.activated.connect(lambda: self._cycle_doc_tab(-1))

        # Central layout: Full-left Navigation Pane (Pages + Contents) + Tool Bar + PDF + Right Panel
        central = QWidget()
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 6, 8, 8)
        root_layout.setSpacing(8)

        self._nav_panel = QFrame()
        self._nav_panel.setObjectName("NavPanel")
        self._nav_panel.setMinimumWidth(_NAV_PANEL_MIN_W)
        self._nav_panel.setMaximumWidth(420)
        self._nav_panel.setVisible(False)
        nav_layout = QVBoxLayout(self._nav_panel)
        nav_layout.setContentsMargins(6, 6, 6, 6)
        nav_layout.setSpacing(6)

        nav_hdr_row = QHBoxLayout()
        nav_hdr_row.setSpacing(6)
        nav_title = QLabel("Pages & Contents")
        nav_title.setObjectName("CardTitle")
        self._btn_close_nav = self._make_panel_close_btn(
            "Close Pages & Contents panel",
            lambda: self._act_nav_panel.setChecked(False),
        )
        nav_hdr_row.addWidget(nav_title, stretch=1)
        nav_hdr_row.addWidget(self._btn_close_nav)
        nav_layout.addLayout(nav_hdr_row)

        self._nav_tabs = QTabWidget()
        self._nav_tabs.setObjectName("NavTabs")
        nav_layout.addWidget(self._nav_tabs, stretch=1)

        # Nav Tab 1: Page Thumbnails + Page Organizer
        pages_tab = QWidget()
        pages_layout = QVBoxLayout(pages_tab)
        pages_layout.setContentsMargins(2, 6, 2, 2)
        pages_layout.setSpacing(4)

        pg_nav_row = QHBoxLayout()
        pg_nav_row.setContentsMargins(2, 0, 2, 0)
        pg_nav_row.setSpacing(4)
        self._btn_pg_up = QToolButton()
        self._btn_pg_up.setObjectName("PageIconBtn")
        self._btn_pg_up.setAutoRaise(True)
        self._btn_pg_up.setIcon(make_svg_icon("arrow_up"))
        self._btn_pg_up.setToolTip("Move active page up")
        self._btn_pg_up.clicked.connect(lambda: self._on_move_page(-1))

        self._btn_pg_down = QToolButton()
        self._btn_pg_down.setObjectName("PageIconBtn")
        self._btn_pg_down.setAutoRaise(True)
        self._btn_pg_down.setIcon(make_svg_icon("arrow_down"))
        self._btn_pg_down.setToolTip("Move active page down")
        self._btn_pg_down.clicked.connect(lambda: self._on_move_page(1))

        pg_icon_sep = QFrame()
        pg_icon_sep.setObjectName("PageIconSep")
        pg_icon_sep.setFrameShape(QFrame.Shape.VLine)
        pg_icon_sep.setFixedWidth(1)
        pg_icon_sep.setFixedHeight(18)

        self._btn_pg_rot_ccw = QToolButton()
        self._btn_pg_rot_ccw.setObjectName("PageIconBtn")
        self._btn_pg_rot_ccw.setAutoRaise(True)
        self._btn_pg_rot_ccw.setIcon(make_svg_icon("rotate_ccw"))
        self._btn_pg_rot_ccw.setToolTip("Rotate active page permanently (-90°)")
        self._btn_pg_rot_ccw.clicked.connect(lambda: self._on_rotate_page(-90))

        self._btn_pg_rot_cw = QToolButton()
        self._btn_pg_rot_cw.setObjectName("PageIconBtn")
        self._btn_pg_rot_cw.setAutoRaise(True)
        self._btn_pg_rot_cw.setIcon(make_svg_icon("rotate_cw"))
        self._btn_pg_rot_cw.setToolTip("Rotate active page permanently (+90°)")
        self._btn_pg_rot_cw.clicked.connect(lambda: self._on_rotate_page(90))

        pg_nav_row.addStretch(1)
        pg_nav_row.addWidget(self._btn_pg_up)
        pg_nav_row.addWidget(self._btn_pg_down)
        pg_nav_row.addSpacing(4)
        pg_nav_row.addWidget(pg_icon_sep)
        pg_nav_row.addSpacing(4)
        pg_nav_row.addWidget(self._btn_pg_rot_ccw)
        pg_nav_row.addWidget(self._btn_pg_rot_cw)
        pg_nav_row.addStretch(1)
        pages_layout.addLayout(pg_nav_row)

        self._thumb_list = QListWidget()
        self._thumb_list.setObjectName("ThumbList")
        self._thumb_list.setViewMode(QListView.ViewMode.IconMode)
        self._thumb_list.setFlow(QListView.Flow.TopToBottom)
        self._thumb_list.setWrapping(False)
        self._thumb_list.setResizeMode(QListView.ResizeMode.Adjust)
        self._thumb_list.setMovement(QListView.Movement.Snap)
        self._thumb_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self._thumb_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self._thumb_list.setSpacing(10)
        self._thumb_list.setIconSize(QSize(124, 164))
        self._thumb_list.setUniformItemSizes(False)
        self._thumb_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._thumb_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._thumb_list.customContextMenuRequested.connect(self._on_thumb_context_menu)
        self._thumb_list.model().rowsMoved.connect(self._on_thumbs_reordered)
        self._thumb_list.itemClicked.connect(self._on_thumb_clicked)
        self._thumb_list.installEventFilter(self)
        pages_layout.addWidget(self._thumb_list, stretch=1)

        pg_footer_wrap = QWidget()
        pg_footer_wrap.setObjectName("PagesFooter")
        pg_org_row2 = QHBoxLayout(pg_footer_wrap)
        pg_org_row2.setContentsMargins(2, 4, 2, 2)
        pg_org_row2.setSpacing(4)
        self._btn_pg_extract = QPushButton("Extract")
        self._btn_pg_extract.setObjectName("PagesFooterBtn")
        self._btn_pg_extract.setToolTip("Extract selected pages into a new PDF")
        self._btn_pg_extract.clicked.connect(self._on_extract_pages)
        self._btn_pg_merge = QPushButton("Merge")
        self._btn_pg_merge.setObjectName("PagesFooterBtn")
        self._btn_pg_merge.setToolTip("Insert another PDF into this document")
        self._btn_pg_merge.clicked.connect(self._on_merge_pdf)
        self._btn_pg_del = QPushButton("Delete")
        self._btn_pg_del.setObjectName("PagesFooterBtn")
        self._btn_pg_del.setToolTip("Delete active page from PDF")
        self._btn_pg_del.clicked.connect(self._on_delete_current_page)
        pg_org_row2.addWidget(self._btn_pg_extract, stretch=1)
        pg_org_row2.addWidget(self._btn_pg_merge, stretch=1)
        pg_org_row2.addWidget(self._btn_pg_del, stretch=1)
        pages_layout.addWidget(pg_footer_wrap)
        self._pages_tab_idx = self._nav_tabs.addTab(pages_tab, "Pages")

        # Nav Tab 2: Bookmarks / Table of Contents
        toc_tab = QWidget()
        toc_layout = QVBoxLayout(toc_tab)
        toc_layout.setContentsMargins(2, 6, 2, 2)
        toc_layout.setSpacing(6)

        self._lbl_toc_info = QLabel("Open a PDF to view bookmarks.")
        self._lbl_toc_info.setWordWrap(True)
        self._lbl_toc_info.setStyleSheet("color: #475569; font-size: 11px;")
        toc_layout.addWidget(self._lbl_toc_info)

        self._toc_tree = QTreeWidget()
        self._toc_tree.setHeaderHidden(True)
        self._toc_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._toc_tree.customContextMenuRequested.connect(self._on_toc_context_menu)
        self._toc_tree.itemClicked.connect(self._on_toc_item_clicked)
        toc_layout.addWidget(self._toc_tree, stretch=1)
        self._toc_tab_idx = self._nav_tabs.addTab(toc_tab, "Contents")

        self._left_bar = QFrame()
        left_bar = self._left_bar
        left_bar.setFixedWidth(70)
        left_bar.setStyleSheet(
            "QFrame { background: #eef2f7; border-right: 1px solid #cbd5e1; }"
        )
        left_outer = QVBoxLayout(left_bar)
        left_outer.setContentsMargins(0, 0, 0, 0)
        left_outer.setSpacing(0)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        left_inner = QWidget()
        left_inner.setObjectName("LeftBarInner")
        left_inner.setStyleSheet("QWidget#LeftBarInner { background: transparent; }")
        left_layout = QVBoxLayout(left_inner)
        left_layout.setContentsMargins(3, 5, 3, 5)
        left_layout.setSpacing(3)
        left_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self._tool_btn_css_tpl = (
            "QToolButton {{ background: transparent; border: 1px solid transparent; "
            "border-radius: 8px; padding: 3px 2px; font-size: {font_px}px; color: #334155; }} "
            "QToolButton:hover {{ background: #e2e8f0; color: #0f172a; }} "
            "QToolButton:checked {{ background: #e0ecff; border: 1px solid #bfdbfe; "
            "color: #1d4ed8; font-weight: bold; }} "
            "QToolButton:disabled {{ background: transparent; color: #94a3b8; }}"
        )

        self._mode_btn_group = QButtonGroup(self)
        self._mode_btn_group.setExclusive(False)
        self._mode_buttons: dict[str, QToolButton] = {}

        for mode_key, label, tip in (
            ("select", "Select", "Select/copy text, edit form fields, or move annotations (V / Esc)"),
            ("text", "Text", "Click anywhere on a gap to type free text (T)"),
            ("check", "Check", "Click anywhere to place a checkmark (K)"),
            ("cross", "Cross", "Click anywhere to place an X mark (X)"),
            ("highlight", "Highlight", "Select text (or drag) to highlight in color (H)"),
            ("underline", "Underline", "Select text (or drag) to underline in color (U)"),
            ("strikeout", "Strike", "Select text (or drag) to strike through in color (S)"),
            ("shape", "Shape", "Drag to draw rectangle, ellipse/circle (Shift), or arrow (R)"),
            ("ink", "Ink", "Draw freehand pen strokes directly on the page (D)"),
            ("image", "Image", "Insert a PNG/JPG image anywhere on the page (I)"),
            ("comment", "Comment", "Click anywhere to add a colored sticky-note comment (C)"),
            ("sign", "Sign", "Drag on any page (or click a Sign box) to place your signature (G)"),
        ):
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIcon(make_svg_icon(mode_key))
            btn.setIconSize(QSize(18, 18))
            btn.setFixedSize(66, 46)
            btn.setToolTip(tip)
            btn.setText(label)
            btn.clicked.connect(lambda _chk, m=mode_key: self._on_mode_button_clicked(m))
            self._mode_btn_group.addButton(btn)
            left_layout.addWidget(btn)
            self._mode_buttons[mode_key] = btn

        self._mode_buttons["select"].setChecked(True)

        left_layout.addStretch(1)
        left_scroll.setWidget(left_inner)
        left_outer.addWidget(left_scroll)

        self._empty_scroll, self._empty_container, empty_layout = self._make_scroll_area()
        self._empty_canvas = PdfPageCanvas()
        empty_layout.addWidget(self._empty_canvas)

        self._scroll = self._empty_scroll
        self._pages_container = self._empty_container
        self._pages_layout = empty_layout

        self._doc_stack = QStackedWidget()
        self._doc_stack.addWidget(self._empty_scroll)

        self._doc_tab_bar_wrap = QFrame()
        self._doc_tab_bar_wrap.setObjectName("DocTabStrip")
        doc_tab_lay = QHBoxLayout(self._doc_tab_bar_wrap)
        doc_tab_lay.setContentsMargins(6, 4, 6, 0)
        doc_tab_lay.setSpacing(4)

        self._doc_tab_bar = QTabBar()
        self._doc_tab_bar.setObjectName("DocTabBar")
        self._doc_tab_bar.setDocumentMode(True)
        self._doc_tab_bar.setDrawBase(False)
        self._doc_tab_bar.setTabsClosable(False)
        self._doc_tab_bar.setMovable(True)
        self._doc_tab_bar.setExpanding(False)
        self._doc_tab_bar.setElideMode(Qt.TextElideMode.ElideRight)
        self._doc_tab_bar.currentChanged.connect(self._on_doc_tab_changed)
        self._doc_tab_bar.tabMoved.connect(self._on_doc_tab_moved)
        doc_tab_lay.addWidget(self._doc_tab_bar)

        self._btn_new_tab = QPushButton("+")
        self._btn_new_tab.setObjectName("DocTabAddBtn")
        self._btn_new_tab.setFlat(True)
        self._btn_new_tab.setFixedSize(24, 24)
        self._btn_new_tab.setToolTip("Open another PDF in a new tab (Ctrl+O)")
        self._btn_new_tab.clicked.connect(self._on_open_pdf)
        doc_tab_lay.addWidget(self._btn_new_tab)
        doc_tab_lay.addStretch(1)
        self._doc_tab_bar_wrap.setVisible(False)

        # Collapsible Ctrl+F search bar above scrollable PDF area
        pdf_pane = QWidget()
        self._pdf_pane = pdf_pane
        self._pdf_pane.installEventFilter(self)
        pdf_pane_layout = QVBoxLayout(pdf_pane)
        pdf_pane_layout.setContentsMargins(0, 0, 0, 0)
        pdf_pane_layout.setSpacing(4)

        self._search_bar = QFrame()
        self._search_bar.setObjectName("SearchBar")
        sb_layout = QHBoxLayout(self._search_bar)
        sb_layout.setContentsMargins(8, 5, 8, 5)
        sb_layout.setSpacing(6)
        sb_layout.addWidget(QLabel("Find:"))
        self._edit_search = QLineEdit()
        self._edit_search.setPlaceholderText("Search text across PDF...")
        self._edit_search.textChanged.connect(self._run_search)
        self._edit_search.returnPressed.connect(lambda: self._search_step(1))
        sb_layout.addWidget(self._edit_search, stretch=1)

        self._sc_find_esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self._edit_search)
        self._sc_find_esc.setContext(Qt.ShortcutContext.WidgetShortcut)
        self._sc_find_esc.activated.connect(self._hide_search_bar)

        self._chk_search_case = QCheckBox("Aa")
        self._chk_search_case.setToolTip("Case-sensitive search")
        self._chk_search_case.toggled.connect(lambda _v: self._run_search(self._edit_search.text()))
        sb_layout.addWidget(self._chk_search_case)

        self._chk_search_word = QCheckBox("Word")
        self._chk_search_word.setToolTip("Match whole words only")
        self._chk_search_word.toggled.connect(lambda _v: self._run_search(self._edit_search.text()))
        sb_layout.addWidget(self._chk_search_word)

        self._lbl_search_count = QLabel("0 / 0")
        sb_layout.addWidget(self._lbl_search_count)
        btn_search_prev = QPushButton("▲")
        btn_search_prev.setFixedWidth(28)
        btn_search_prev.setToolTip("Previous match")
        btn_search_prev.clicked.connect(lambda: self._search_step(-1))
        sb_layout.addWidget(btn_search_prev)
        btn_search_next = QPushButton("▼")
        btn_search_next.setFixedWidth(28)
        btn_search_next.setToolTip("Next match")
        btn_search_next.clicked.connect(lambda: self._search_step(1))
        sb_layout.addWidget(btn_search_next)
        btn_search_close = QPushButton("✕")
        btn_search_close.setFixedWidth(28)
        btn_search_close.setToolTip("Close search (Esc)")
        btn_search_close.clicked.connect(self._hide_search_bar)
        sb_layout.addWidget(btn_search_close)
        self._search_bar.setVisible(False)

        pdf_pane_layout.addWidget(self._doc_tab_bar_wrap)
        pdf_pane_layout.addWidget(self._search_bar)
        pdf_pane_layout.addWidget(self._doc_stack, stretch=1)

        mid_pane = QWidget()
        mid_layout = QHBoxLayout(mid_pane)
        mid_layout.setContentsMargins(0, 0, 0, 0)
        mid_layout.setSpacing(6)
        mid_layout.addWidget(left_bar)
        mid_layout.addWidget(pdf_pane, stretch=1)

        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(3)
        self._splitter.addWidget(self._nav_panel)
        self._splitter.addWidget(mid_pane)

        # Resizable Right side panel
        self._side_panel = QWidget()
        side = self._side_panel
        side.setMinimumWidth(320)
        side.setMaximumWidth(780)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(8)

        self._tabs = QTabWidget()
        self._tabs.currentChanged.connect(self._on_side_tab_changed)
        side_layout.addWidget(self._tabs, stretch=1)

        # --- Tab 1 (Default): Fill & Annotate ---
        fill_scroll = QScrollArea()
        fill_scroll.setWidgetResizable(True)
        fill_scroll.setFrameShape(QFrame.Shape.NoFrame)
        fill_tab = QWidget()
        fill_layout = QVBoxLayout(fill_tab)
        fill_layout.setContentsMargins(6, 8, 6, 8)
        fill_layout.setSpacing(10)

        text_style_card, text_style_outer = self._make_card("Added Text")
        self._card_text = text_style_card
        self._lbl_text_hint = QLabel(
            "Style for added text (PDF form fields keep their own font)."
        )
        self._lbl_text_hint.setWordWrap(True)
        self._lbl_text_hint.setStyleSheet("color: #64748b; font-size: 10px;")
        text_style_outer.addWidget(self._lbl_text_hint)

        text_style_form = QFormLayout()
        text_style_form.setContentsMargins(0, 0, 0, 0)
        text_style_form.setSpacing(8)

        self._combo_text_font = QComboBox()
        for key, label in FONT_FAMILIES.items():
            if key in ("calligraphy_brush", "calligraphy_baroque"):
                continue
            self._combo_text_font.addItem(label, userData=key)
        self._combo_text_font.currentIndexChanged.connect(self._on_text_style_changed)
        text_style_form.addRow("Font:", self._combo_text_font)

        self._combo_text_size = self._make_int_size_combo(
            [8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 32, 36],
            default=11,
            lo=6,
            hi=72,
            on_change=self._on_text_style_changed,
        )
        text_style_form.addRow("Size (pt):", self._combo_text_size)

        self._swatch_text_color = ColorSwatchBar(
            TEXT_COLORS, default_key="black", preview_mode="text"
        )
        self._swatch_text_color.colorChanged.connect(
            lambda _rgb: self._on_text_style_changed()
        )
        text_style_form.addRow("Color:", self._swatch_text_color)
        text_style_outer.addLayout(text_style_form)
        fill_layout.addWidget(text_style_card)

        marks_card, marks_outer = self._make_card("Check & Cross Marks")
        self._card_marks = marks_card
        self._lbl_marks_hint = QLabel("Style for added ✓ and ✗ marks.")
        self._lbl_marks_hint.setWordWrap(True)
        self._lbl_marks_hint.setStyleSheet("color: #64748b; font-size: 10px;")
        marks_outer.addWidget(self._lbl_marks_hint)

        marks_form = QFormLayout()
        marks_form.setContentsMargins(0, 0, 0, 0)
        marks_form.setSpacing(8)

        self._combo_mark_size = self._make_int_size_combo(
            [10, 12, 14, 16, 18, 20, 24, 28, 32],
            default=14,
            lo=8,
            hi=72,
            on_change=self._on_mark_style_changed,
        )
        marks_form.addRow("Size (pt):", self._combo_mark_size)

        self._swatch_mark_color = ColorSwatchBar(
            TEXT_COLORS, default_key="black", preview_mode="mark"
        )
        self._swatch_mark_color.colorChanged.connect(
            lambda _rgb: self._on_mark_style_changed()
        )
        marks_form.addRow("Color:", self._swatch_mark_color)
        marks_outer.addLayout(marks_form)
        fill_layout.addWidget(marks_card)

        markup_card, markup_outer = self._make_card("Highlight")
        self._card_markup = markup_card
        self._lbl_markup_title = markup_card.findChild(QLabel, "CardTitle")
        markup_form = QFormLayout()
        markup_form.setContentsMargins(0, 0, 0, 0)
        markup_form.setSpacing(8)
        self._markup_form = markup_form

        self._swatch_hl_color = ColorSwatchBar(
            HIGHLIGHT_COLORS, default_key="yellow", preview_mode="highlight"
        )
        self._swatch_hl_color.colorChanged.connect(
            lambda _rgb: self._on_markup_style_changed()
        )
        markup_form.addRow("Color:", self._swatch_hl_color)

        self._swatch_ul_color = ColorSwatchBar(
            UNDERLINE_COLORS, default_key="red", preview_mode="underline"
        )
        self._swatch_ul_color.colorChanged.connect(
            lambda _rgb: self._on_markup_style_changed()
        )
        markup_form.addRow("Color:", self._swatch_ul_color)

        self._swatch_so_color = ColorSwatchBar(
            STRIKEOUT_COLORS, default_key="red", preview_mode="strikeout"
        )
        self._swatch_so_color.colorChanged.connect(
            lambda _rgb: self._on_markup_style_changed()
        )
        markup_form.addRow("Color:", self._swatch_so_color)

        hl_op_wrap = QWidget()
        hl_op_row = QHBoxLayout(hl_op_wrap)
        hl_op_row.setContentsMargins(0, 0, 0, 0)
        hl_op_row.setSpacing(8)
        self._slider_hl_opacity = QSlider(Qt.Orientation.Horizontal)
        self._slider_hl_opacity.setRange(15, 85)
        self._slider_hl_opacity.setValue(35)
        self._slider_hl_opacity.setToolTip(
            "Adjust highlight background transparency (15% subtle to 85% bold)"
        )
        self._slider_hl_opacity.valueChanged.connect(self._on_highlight_opacity_changed)
        self._lbl_hl_opacity = QLabel("35%")
        self._lbl_hl_opacity.setMinimumWidth(36)
        self._lbl_hl_opacity.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hl_op_row.addWidget(self._slider_hl_opacity, stretch=1)
        hl_op_row.addWidget(self._lbl_hl_opacity)
        markup_form.addRow("Opacity:", hl_op_wrap)
        markup_outer.addLayout(markup_form)

        self._btn_markup_comment = QPushButton("Add Comment to Selected...")
        self._btn_markup_comment.setEnabled(False)
        self._btn_markup_comment.setToolTip(
            "Attach, edit, or remove a comment on the selected highlight, underline, or strikeout (or double-click it)"
        )
        self._btn_markup_comment.clicked.connect(self._on_comment_selected_markup)
        markup_outer.addWidget(self._btn_markup_comment)
        fill_layout.addWidget(markup_card)

        shapes_card, shapes_outer = self._make_card("Shapes")
        self._card_shapes = shapes_card
        sc_form = QFormLayout()
        sc_form.setContentsMargins(0, 0, 0, 0)
        sc_form.setSpacing(8)

        self._combo_shape_kind = QComboBox()
        self._combo_shape_kind.addItem("Rectangle", userData="rect")
        self._combo_shape_kind.addItem("Ellipse / Circle", userData="ellipse")
        self._combo_shape_kind.addItem("Arrow", userData="arrow")
        self._combo_shape_kind.currentIndexChanged.connect(self._on_shape_style_changed)
        sc_form.addRow("Shape:", self._combo_shape_kind)

        self._combo_shape_width = self._make_int_size_combo(
            [1, 2, 3, 4, 5, 6],
            default=2,
            lo=1,
            hi=12,
            on_change=self._on_shape_style_changed,
        )
        sc_form.addRow("Stroke (pt):", self._combo_shape_width)

        self._swatch_shape_color = ColorSwatchBar(
            SHAPE_COLORS, default_key="red", preview_mode="shape"
        )
        self._swatch_shape_color.colorChanged.connect(
            lambda _rgb: self._on_shape_style_changed()
        )
        sc_form.addRow("Shape color:", self._swatch_shape_color)
        shapes_outer.addLayout(sc_form)
        fill_layout.addWidget(shapes_card)

        ink_card, ink_outer = self._make_card("Freehand Ink Pen")
        self._card_ink = ink_card
        ink_form = QFormLayout()
        ink_form.setContentsMargins(0, 0, 0, 0)
        ink_form.setSpacing(8)

        self._combo_ink_width = self._make_int_size_combo(
            [1, 2, 3, 4, 5, 6, 8],
            default=2,
            lo=1,
            hi=14,
            on_change=self._on_ink_style_changed,
        )
        ink_form.addRow("Stroke (pt):", self._combo_ink_width)

        self._swatch_ink_color = ColorSwatchBar(
            INK_COLORS, default_key="navy", preview_mode="ink"
        )
        self._swatch_ink_color.colorChanged.connect(
            lambda _rgb: self._on_ink_style_changed()
        )
        ink_form.addRow("Ink color:", self._swatch_ink_color)

        ink_op_wrap = QWidget()
        ink_op_row = QHBoxLayout(ink_op_wrap)
        ink_op_row.setContentsMargins(0, 0, 0, 0)
        ink_op_row.setSpacing(8)
        self._slider_ink_opacity = QSlider(Qt.Orientation.Horizontal)
        self._slider_ink_opacity.setRange(15, 100)
        self._slider_ink_opacity.setValue(100)
        self._slider_ink_opacity.setToolTip(
            "Adjust freehand ink stroke transparency (15% translucent to 100% solid)"
        )
        self._slider_ink_opacity.valueChanged.connect(self._on_ink_opacity_changed)
        self._lbl_ink_opacity = QLabel("100%")
        self._lbl_ink_opacity.setMinimumWidth(42)
        self._lbl_ink_opacity.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        ink_op_row.addWidget(self._slider_ink_opacity, stretch=1)
        ink_op_row.addWidget(self._lbl_ink_opacity)
        ink_form.addRow("Opacity:", ink_op_wrap)
        ink_outer.addLayout(ink_form)
        fill_layout.addWidget(ink_card)

        image_card, image_outer = self._make_card("Insert Image")
        self._card_image = image_card
        self._lbl_insert_image = QLabel(
            "Pick an image, then click or drag on any page.\n"
            "Drag corners to scale proportionally (Shift: free), or edges for horizontal/vertical."
        )
        self._lbl_insert_image.setWordWrap(True)
        self._lbl_insert_image.setStyleSheet("color: #64748b; font-size: 11px;")
        image_outer.addWidget(self._lbl_insert_image)
        img_ins_row = QHBoxLayout()
        self._btn_pick_insert_img = QPushButton("Choose Image...")
        self._btn_pick_insert_img.clicked.connect(self._on_pick_insert_image)
        self._btn_draw_insert_img = QPushButton("Draw Pad...")
        self._btn_draw_insert_img.setToolTip("Draw a freehand signature/sketch and place it on the page")
        self._btn_draw_insert_img.clicked.connect(self._on_draw_insert_image)
        img_ins_row.addWidget(self._btn_pick_insert_img, stretch=1)
        img_ins_row.addWidget(self._btn_draw_insert_img, stretch=1)
        image_outer.addLayout(img_ins_row)
        fill_layout.addWidget(image_card)

        comment_card, comment_outer = self._make_card("Comment Note")
        self._card_comment = comment_card
        cm_form = QFormLayout()
        cm_form.setContentsMargins(0, 0, 0, 0)
        cm_form.setSpacing(8)

        self._swatch_comment_color = ColorSwatchBar(
            COMMENT_COLORS, default_key="yellow", preview_mode="comment"
        )
        self._swatch_comment_color.colorChanged.connect(
            lambda _rgb: self._on_comment_style_changed()
        )
        cm_form.addRow("Note color:", self._swatch_comment_color)

        self._edit_comment_author = QLineEdit()
        self._edit_comment_author.setPlaceholderText(default_comment_author())
        self._edit_comment_author.setToolTip(
            "Name written onto your comments and replies (comments by other names stay read-only)"
        )
        self._edit_comment_author.textChanged.connect(self._on_comment_author_changed)
        cm_form.addRow("Your name:", self._edit_comment_author)
        comment_outer.addLayout(cm_form)
        fill_layout.addWidget(comment_card)

        page_card, page_box = self._make_card("Active Page & Save")
        self._card_page_save = page_card
        self._lbl_form_fields = QLabel("Open a PDF to fill forms or annotate.")
        self._lbl_form_fields.setWordWrap(True)
        self._lbl_form_fields.setStyleSheet("color: #475569; font-size: 11px;")
        page_box.addWidget(self._lbl_form_fields)

        ov_btns = QHBoxLayout()
        ov_btns.setSpacing(6)
        self._btn_del_overlay = QPushButton("Delete Selected")
        self._btn_del_overlay.setToolTip("Delete the selected added text, mark, highlight, or underline")
        self._btn_del_overlay.clicked.connect(self._on_delete_selected_overlay)
        self._btn_clear_overlays = QPushButton("Clear Added")
        self._btn_clear_overlays.setToolTip(
            "Remove added text, marks, highlights, and underlines on this page (preserves others' comments)"
        )
        self._btn_clear_overlays.clicked.connect(self._on_clear_page_overlays)
        ov_btns.addWidget(self._btn_del_overlay)
        ov_btns.addWidget(self._btn_clear_overlays)
        page_box.addLayout(ov_btns)

        self._btn_reset_page_forms = QPushButton("Reset Page Forms")
        self._btn_reset_page_forms.setToolTip(
            "Reset fillable PDF form fields on the active page to their original values"
        )
        self._btn_reset_page_forms.clicked.connect(self._on_reset_page_forms)
        self._btn_reset_page_forms.setVisible(False)
        page_box.addWidget(self._btn_reset_page_forms)

        save_row = QHBoxLayout()
        save_row.setSpacing(6)
        self._btn_save_filled = QPushButton("Save (Ctrl+S)")
        self._btn_save_filled.clicked.connect(self._on_save_pdf)
        self._btn_save_as = QPushButton("Save As...")
        self._btn_save_as.clicked.connect(self._on_save_as_pdf)
        save_row.addWidget(self._btn_save_filled)
        save_row.addWidget(self._btn_save_as)
        page_box.addLayout(save_row)

        fill_layout.addStretch(1)
        fill_scroll.setWidget(fill_tab)
        fill_tab_host = QWidget()
        fill_host_layout = QVBoxLayout(fill_tab_host)
        fill_host_layout.setContentsMargins(0, 0, 0, 0)
        fill_host_layout.setSpacing(6)
        fill_host_layout.addWidget(fill_scroll, stretch=1)
        page_wrap = QWidget()
        page_wrap_lay = QVBoxLayout(page_wrap)
        page_wrap_lay.setContentsMargins(6, 0, 6, 6)
        page_wrap_lay.setSpacing(0)
        page_wrap_lay.addWidget(page_card)
        fill_host_layout.addWidget(page_wrap)
        self._fill_tab_idx = self._tabs.addTab(fill_tab_host, "Tools")

        # --- Tab 2: Sign ---
        sign_scroll = QScrollArea()
        sign_scroll.setWidgetResizable(True)
        sign_scroll.setFrameShape(QFrame.Shape.NoFrame)
        sign_inner = QWidget()
        sign_layout = QVBoxLayout(sign_inner)
        sign_layout.setContentsMargins(6, 8, 6, 8)
        sign_layout.setSpacing(10)

        # 1. Certificate Card
        cert_group, cert_outer = self._make_card("1. Certificate")

        src_row = QHBoxLayout()
        src_row.addWidget(QLabel("Source:"))
        self._combo_cert_source = QComboBox()
        self._combo_cert_source.addItem("Saved / .p12 File", userData="p12")
        if IS_WINDOWS:
            self._combo_cert_source.addItem("Windows Certificate Store", userData="win_store")
        else:
            self._combo_cert_source.addItem("System / Browser (NSS)", userData="nss")
        self._combo_cert_source.addItem("Smartcard (PKCS#11)", userData="pkcs11")
        self._combo_cert_source.currentIndexChanged.connect(
            self._on_cert_source_changed
        )
        src_row.addWidget(self._combo_cert_source, stretch=1)
        cert_outer.addLayout(src_row)

        self._cert_stack = QStackedWidget()

        # Page 0: Saved / .p12 File
        p12_page = QWidget()
        p12_form = QFormLayout(p12_page)
        p12_form.setContentsMargins(0, 4, 0, 0)
        p12_form.setSpacing(5)

        saved_row = QHBoxLayout()
        self._combo_saved_certs = QComboBox()
        self._combo_saved_certs.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._combo_saved_certs.currentIndexChanged.connect(
            self._on_saved_cert_selected
        )
        self._btn_add_p12 = QPushButton("Add...")
        self._btn_add_p12.setFixedWidth(56)
        self._btn_add_p12.clicked.connect(self._on_browse_p12)
        self._btn_remove_p12 = QPushButton("✕")
        self._btn_remove_p12.setFixedWidth(26)
        self._btn_remove_p12.setToolTip("Remove from saved certificates")
        self._btn_remove_p12.clicked.connect(self._on_remove_saved_cert)
        saved_row.addWidget(self._combo_saved_certs, stretch=1)
        saved_row.addWidget(self._btn_add_p12)
        saved_row.addWidget(self._btn_remove_p12)
        p12_form.addRow("Saved:", saved_row)

        self._edit_password = QLineEdit()
        self._edit_password.setEchoMode(QLineEdit.EchoMode.Password)
        self._edit_password.setPlaceholderText("Certificate password")
        self._edit_password.returnPressed.connect(self._on_load_certificate)
        p12_form.addRow("Password:", self._edit_password)

        self._chk_remember_pw = QCheckBox("Remember password")
        self._chk_remember_pw.setChecked(True)
        self._chk_remember_pw.toggled.connect(self._on_remember_pw_toggled)
        p12_form.addRow("", self._chk_remember_pw)

        self._btn_load_cert = QPushButton("Load Certificate")
        self._btn_load_cert.clicked.connect(self._on_load_certificate)
        p12_form.addRow("", self._btn_load_cert)
        self._cert_stack.addWidget(p12_page)

        # Page 1: Windows Certificate Store (on Windows) OR Linux NSS (on Linux)
        if IS_WINDOWS:
            win_page = QWidget()
            win_form = QFormLayout(win_page)
            win_form.setContentsMargins(0, 4, 0, 0)
            win_form.setSpacing(5)

            win_row = QHBoxLayout()
            self._combo_win_cert = QComboBox()
            self._combo_win_cert.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            self._btn_refresh_win = QPushButton("↻")
            self._btn_refresh_win.setFixedWidth(28)
            self._btn_refresh_win.setToolTip("Refresh Windows Personal Certificate Store")
            self._btn_refresh_win.clicked.connect(self._refresh_windows_store_certs)
            win_row.addWidget(self._combo_win_cert, stretch=1)
            win_row.addWidget(self._btn_refresh_win)
            win_form.addRow("Personal:", win_row)

            self._btn_load_win = QPushButton("Load from Windows Store")
            self._btn_load_win.clicked.connect(self._on_load_windows_cert)
            win_form.addRow("", self._btn_load_win)
            self._cert_stack.addWidget(win_page)

            # Keep dummy NSS widgets referenced safely if called on Windows
            self._combo_nss_db = QComboBox()
            self._combo_nss_cert = QComboBox()
            self._edit_nss_db_pw = QLineEdit()
            self._btn_refresh_nss = QPushButton()
            self._btn_load_nss = QPushButton()
        else:
            nss_page = QWidget()
            nss_form = QFormLayout(nss_page)
            nss_form.setContentsMargins(0, 4, 0, 0)
            nss_form.setSpacing(5)

            nss_db_row = QHBoxLayout()
            self._combo_nss_db = QComboBox()
            self._combo_nss_db.currentIndexChanged.connect(self._on_nss_db_changed)
            self._btn_refresh_nss = QPushButton("↻")
            self._btn_refresh_nss.setFixedWidth(28)
            self._btn_refresh_nss.setToolTip("Refresh NSS databases & certificates")
            self._btn_refresh_nss.clicked.connect(self._refresh_nss_databases)
            nss_db_row.addWidget(self._combo_nss_db, stretch=1)
            nss_db_row.addWidget(self._btn_refresh_nss)
            nss_form.addRow("Database:", nss_db_row)

            self._combo_nss_cert = QComboBox()
            nss_form.addRow("Certificate:", self._combo_nss_cert)

            self._edit_nss_db_pw = QLineEdit()
            self._edit_nss_db_pw.setEchoMode(QLineEdit.EchoMode.Password)
            self._edit_nss_db_pw.setPlaceholderText("Optional NSS master password")
            nss_form.addRow("DB Pass:", self._edit_nss_db_pw)

            self._btn_load_nss = QPushButton("Load from NSS")
            self._btn_load_nss.clicked.connect(self._on_load_nss)
            nss_form.addRow("", self._btn_load_nss)
            self._cert_stack.addWidget(nss_page)

            self._combo_win_cert = QComboBox()
            self._btn_refresh_win = QPushButton()
            self._btn_load_win = QPushButton()

        # Page 2: Smartcard (PKCS#11)
        p11_page = QWidget()
        p11_form = QFormLayout(p11_page)
        p11_form.setContentsMargins(0, 4, 0, 0)
        p11_form.setSpacing(5)

        mod_row = QHBoxLayout()
        self._combo_pkcs11_module = QComboBox()
        self._combo_pkcs11_module.setEditable(True)
        btn_mod_browse = QPushButton("...")
        btn_mod_browse.setFixedWidth(28)
        btn_mod_browse.clicked.connect(self._on_browse_pkcs11_module)
        mod_row.addWidget(self._combo_pkcs11_module, stretch=1)
        mod_row.addWidget(btn_mod_browse)
        p11_form.addRow("Module:", mod_row)

        tok_row = QHBoxLayout()
        self._combo_pkcs11_token = QComboBox()
        self._btn_refresh_tokens = QPushButton("↻")
        self._btn_refresh_tokens.setFixedWidth(28)
        self._btn_refresh_tokens.setToolTip("Scan for smartcard tokens")
        self._btn_refresh_tokens.clicked.connect(self._on_refresh_pkcs11_tokens)
        tok_row.addWidget(self._combo_pkcs11_token, stretch=1)
        tok_row.addWidget(self._btn_refresh_tokens)
        p11_form.addRow("Token:", tok_row)

        self._edit_pkcs11_pin = QLineEdit()
        self._edit_pkcs11_pin.setEchoMode(QLineEdit.EchoMode.Password)
        self._edit_pkcs11_pin.setPlaceholderText("Smartcard PIN")
        self._edit_pkcs11_pin.returnPressed.connect(self._on_load_pkcs11)
        p11_form.addRow("PIN:", self._edit_pkcs11_pin)

        self._btn_load_pkcs11 = QPushButton("Load Smartcard")
        self._btn_load_pkcs11.clicked.connect(self._on_load_pkcs11)
        p11_form.addRow("", self._btn_load_pkcs11)
        self._cert_stack.addWidget(p11_page)

        cert_outer.addWidget(self._cert_stack)

        self._lbl_cert_info = QLabel("No certificate loaded.")
        self._lbl_cert_info.setWordWrap(True)
        self._lbl_cert_info.setStyleSheet(
            "QLabel { background: #f3f5f8; border: 1px solid #d5dbe4; "
            "border-radius: 4px; padding: 6px; color: #334155; font-size: 11px; }"
        )
        cert_outer.addWidget(self._lbl_cert_info)
        sign_layout.addWidget(cert_group)

        # 2. Stamp Appearance Card
        stamp_group, stamp_outer = self._make_card("2. Stamp Appearance")
        stamp_form = QFormLayout()
        stamp_form.setContentsMargins(0, 0, 0, 0)
        stamp_form.setSpacing(6)

        self._combo_style = QComboBox()
        for key, label in STYLE_PRESETS.items():
            self._combo_style.addItem(label, userData=key)
        self._combo_style.currentIndexChanged.connect(self._on_style_changed)
        stamp_form.addRow("Style:", self._combo_style)

        self._combo_font = QComboBox()
        self._combo_font.currentIndexChanged.connect(self._on_appearance_changed)
        stamp_form.addRow("Font:", self._combo_font)
        self._sync_font_choices_for_style("sans")

        self._swatch_stamp_color = ColorSwatchBar(
            ACCENT_COLORS, default_key="navy", preview_mode="stamp"
        )
        self._swatch_stamp_color.colorChanged.connect(
            lambda _rgb: self._on_appearance_changed()
        )
        stamp_form.addRow("Color:", self._swatch_stamp_color)

        img_row = QHBoxLayout()
        self._edit_image = QLineEdit()
        self._edit_image.setPlaceholderText("Optional handwritten PNG/JPG...")
        self._edit_image.setReadOnly(True)
        btn_img = QPushButton("Pick...")
        btn_img.clicked.connect(self._on_browse_image)
        btn_img_draw = QPushButton("Draw...")
        btn_img_draw.setToolTip("Draw a handwritten signature with mouse or stylus")
        btn_img_draw.clicked.connect(self._on_draw_signature_image)
        btn_img_clear = QPushButton("✕")
        btn_img_clear.setFixedWidth(28)
        btn_img_clear.setToolTip("Remove signature image")
        btn_img_clear.clicked.connect(self._on_clear_image)
        img_row.addWidget(self._edit_image, stretch=1)
        img_row.addWidget(btn_img)
        img_row.addWidget(btn_img_draw)
        img_row.addWidget(btn_img_clear)
        stamp_form.addRow("Image:", img_row)

        self._edit_reason = QLineEdit()
        self._edit_reason.setPlaceholderText("e.g., Approval / Agreement")
        self._edit_reason.textChanged.connect(self._on_appearance_changed)
        stamp_form.addRow("Reason:", self._edit_reason)

        self._edit_location = QLineEdit()
        self._edit_location.setPlaceholderText("e.g., Madrid, Spain")
        self._edit_location.textChanged.connect(self._on_appearance_changed)
        stamp_form.addRow("Location:", self._edit_location)

        self._chk_date = QCheckBox("Show date && time")
        self._chk_date.setChecked(True)
        self._chk_date.toggled.connect(self._on_appearance_changed)
        stamp_form.addRow("", self._chk_date)

        self._chk_reason = QCheckBox("Show reason")
        self._chk_reason.setChecked(True)
        self._chk_reason.toggled.connect(self._on_appearance_changed)
        stamp_form.addRow("", self._chk_reason)

        self._chk_location = QCheckBox("Show location")
        self._chk_location.setChecked(True)
        self._chk_location.toggled.connect(self._on_appearance_changed)
        stamp_form.addRow("", self._chk_location)

        self._chk_border = QCheckBox("Show stamp border")
        self._chk_border.setChecked(True)
        self._chk_border.toggled.connect(self._on_appearance_changed)
        stamp_form.addRow("", self._chk_border)
        stamp_outer.addLayout(stamp_form)

        sign_layout.addWidget(stamp_group)

        # 3. Timestamp & LTV Card
        tsa_group, tsa_outer = self._make_card("3. Timestamp & LTV (Optional)")
        tsa_form = QFormLayout()
        tsa_form.setContentsMargins(0, 0, 0, 0)
        tsa_form.setSpacing(6)

        self._combo_tsa = QComboBox()
        for key, (label, _url) in TSA_PRESETS.items():
            self._combo_tsa.addItem(label, userData=key)
        self._combo_tsa.currentIndexChanged.connect(self._on_tsa_changed)
        tsa_form.addRow("TSA:", self._combo_tsa)

        self._edit_tsa = QLineEdit()
        self._edit_tsa.setPlaceholderText("https://timestamp.example.com")
        self._edit_tsa.textChanged.connect(self._save_current_settings)
        tsa_form.addRow("Custom URL:", self._edit_tsa)

        self._chk_ltv = QCheckBox("Embed LTV / Revocation Info (PAdES-LTA)")
        self._chk_ltv.setToolTip(
            "Requires a TSA server and network access to fetch OCSP/CRL revocation data."
        )
        self._chk_ltv.toggled.connect(self._save_current_settings)
        tsa_form.addRow("", self._chk_ltv)
        tsa_outer.addLayout(tsa_form)

        sign_layout.addWidget(tsa_group)
        sign_layout.addStretch(1)

        sign_scroll.setWidget(sign_inner)
        self._sign_tab_idx = self._tabs.addTab(sign_scroll, "Sign")

        # --- Tab 3: Signature Inspector ---
        inspector_tab = QWidget()
        insp_layout = QVBoxLayout(inspector_tab)
        insp_layout.setContentsMargins(6, 6, 6, 6)
        insp_layout.setSpacing(6)

        insp_hdr = QHBoxLayout()
        self._lbl_insp_summary = QLabel("Open a PDF to inspect existing signatures.")
        self._lbl_insp_summary.setWordWrap(True)
        self._lbl_insp_summary.setStyleSheet("font-weight: bold; color: #334155;")
        self._btn_verify_online = QPushButton("Online Check")
        self._btn_verify_online.setToolTip("Fetch OCSP/CRL revocation status online")
        self._btn_verify_online.clicked.connect(
            lambda: self._refresh_signature_inspector(allow_fetching=True)
        )
        self._btn_refresh_sigs = QPushButton("Refresh")
        self._btn_refresh_sigs.setFixedWidth(68)
        self._btn_refresh_sigs.clicked.connect(
            lambda: self._refresh_signature_inspector(allow_fetching=False)
        )
        insp_hdr.addWidget(self._lbl_insp_summary, stretch=1)
        insp_hdr.addWidget(self._btn_verify_online)
        insp_hdr.addWidget(self._btn_refresh_sigs)
        insp_layout.addLayout(insp_hdr)

        self._insp_scroll = QScrollArea()
        self._insp_scroll.setWidgetResizable(True)
        self._insp_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._insp_container = QWidget()
        self._insp_cards_layout = QVBoxLayout(self._insp_container)
        self._insp_cards_layout.setContentsMargins(0, 0, 4, 0)
        self._insp_cards_layout.setSpacing(8)
        self._insp_cards_layout.addStretch(1)
        self._insp_scroll.setWidget(self._insp_container)
        insp_layout.addWidget(self._insp_scroll, stretch=1)

        self._inspector_tab_idx = self._tabs.addTab(inspector_tab, "Signatures (0)")

        # Fixed bottom Signature Placement & Export card
        action_group, action_layout = self._make_card("Signature & Export")
        self._sign_action_group = action_group

        box_row = QHBoxLayout()
        box_row.setSpacing(8)
        self._lbl_box_info = QLabel(
            "Switch to Sign in the left bar and drag on any page to place your signature."
        )
        self._lbl_box_info.setWordWrap(True)
        self._lbl_box_info.setStyleSheet("color: #475569;")
        box_row.addWidget(self._lbl_box_info, stretch=1)

        self._btn_clear_box = QPushButton("Clear")
        self._btn_clear_box.setObjectName("ClearBoxBtn")
        self._btn_clear_box.setToolTip("Clear placed signature box")
        self._btn_clear_box.clicked.connect(self._clear_all_signature_boxes)
        self._btn_clear_box.setVisible(False)
        box_row.addWidget(self._btn_clear_box, alignment=Qt.AlignmentFlag.AlignTop)
        action_layout.addLayout(box_row)

        self._btn_sign = QPushButton("Sign && Save PDF...")
        self._btn_sign.setMinimumHeight(40)
        self._btn_sign.setStyleSheet(
            "QPushButton { background-color: #1d4ed8; color: white; font-weight: bold; "
            "border-radius: 7px; padding: 8px; border: none; } "
            "QPushButton:hover { background-color: #1e40af; } "
            "QPushButton:disabled { background-color: #cbd5e1; color: #64748b; }"
        )
        self._btn_sign.clicked.connect(self._on_sign_pdf)
        action_layout.addWidget(self._btn_sign)
        side_layout.addWidget(action_group)

        self._comments_panel = QFrame()
        self._comments_panel.setObjectName("CommentsPanel")
        self._comments_panel.setMinimumWidth(220)
        self._comments_panel.setMaximumWidth(460)
        self._comments_panel.setVisible(False)
        cm_panel_lay = QVBoxLayout(self._comments_panel)
        cm_panel_lay.setContentsMargins(10, 10, 10, 10)
        cm_panel_lay.setSpacing(8)

        cm_hdr_row = QHBoxLayout()
        cm_hdr_row.setSpacing(6)
        self._lbl_comments_card_title = QLabel("Comments")
        self._lbl_comments_card_title.setObjectName("CardTitle")
        self._btn_close_comments = self._make_panel_close_btn(
            "Close Comments panel",
            lambda: self._set_comments_panel_open(False),
        )
        cm_hdr_row.addWidget(self._lbl_comments_card_title, stretch=1)
        cm_hdr_row.addWidget(self._btn_close_comments)
        cm_panel_lay.addLayout(cm_hdr_row)

        self._lbl_comments_info = QLabel("Open a PDF to view comments.")
        self._lbl_comments_info.setWordWrap(True)
        self._lbl_comments_info.setStyleSheet("color: #475569; font-size: 12px;")
        cm_panel_lay.addWidget(self._lbl_comments_info)

        cm_nav_row = QHBoxLayout()
        cm_nav_row.setSpacing(6)
        self._btn_comment_prev = QPushButton("← Prev")
        self._btn_comment_prev.setEnabled(False)
        self._btn_comment_prev.setToolTip("Jump to previous comment")
        self._btn_comment_prev.clicked.connect(lambda: self._step_comment(-1))
        self._btn_comment_next = QPushButton("Next →")
        self._btn_comment_next.setEnabled(False)
        self._btn_comment_next.setToolTip("Jump to next comment")
        self._btn_comment_next.clicked.connect(lambda: self._step_comment(1))
        cm_nav_row.addWidget(self._btn_comment_prev)
        cm_nav_row.addWidget(self._btn_comment_next)
        cm_panel_lay.addLayout(cm_nav_row)

        self._comments_list = QListWidget()
        self._comments_list.setObjectName("CommentNavList")
        self._comments_list.setWordWrap(True)
        self._comments_list.setSpacing(3)
        self._comments_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._comments_list.customContextMenuRequested.connect(
            self._on_comment_nav_context_menu
        )
        self._comments_list.itemClicked.connect(self._on_comment_nav_clicked)
        self._comments_list.itemDoubleClicked.connect(self._on_comment_nav_double_clicked)
        cm_panel_lay.addWidget(self._comments_list, stretch=1)

        self._splitter.insertWidget(1, self._comments_panel)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 0)
        self._splitter.setStretchFactor(2, 1)
        self._splitter.splitterMoved.connect(self._on_splitter_moved)
        root_layout.addWidget(self._splitter, stretch=1)

        # Float right side panel as an overlay over pdf_pane so opening it never shifts the PDF
        self._side_panel.setParent(self._pdf_pane)
        self._side_panel.setObjectName("OverlaySidePanel")
        self._side_panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._side_resize_handle = QFrame(self._side_panel)
        self._side_resize_handle.setFixedWidth(6)
        self._side_resize_handle.setCursor(Qt.CursorShape.SizeHorCursor)
        self._side_resize_handle.setStyleSheet("background: transparent;")
        self._side_resize_handle.installEventFilter(self)
        self._side_resize_dragging = False
        self._side_resize_start_x = 0
        self._side_resize_start_w = 0
        side_layout.setContentsMargins(6, 0, 0, 0)

        # Compact floating color popover for color-only tools & clicked elements
        self._color_popover = FloatingColorPopover(self)
        self._popover_target_mode: Optional[str] = None
        self._popover_target_page: int = -1
        self._popover_target_obj: object = None
        self._color_popover.colorSelected.connect(self._on_popover_color_selected)
        self._color_popover.opacityChanged.connect(self._on_popover_opacity_changed)
        self._color_popover.commentRequested.connect(self._on_popover_comment_requested)
        self._color_popover.deleteRequested.connect(self._on_popover_delete_requested)

        self._sign_action_group.setVisible(False)
        self._side_panel.setVisible(False)
        self._update_contextual_fill_cards("select")

        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        self.statusBar().setSizeGripEnabled(False)
        self._btn_app_icon = QToolButton()
        self._btn_app_icon.setObjectName("StatusThemeBtn")
        self._btn_app_icon.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self._btn_app_icon.setAutoRaise(True)
        self._btn_app_icon.setText("Icon")
        self._btn_app_icon.setToolTip("Choose CurlPDF app icon style")
        self._btn_app_icon.clicked.connect(self._on_choose_app_icon)
        self.statusBar().addPermanentWidget(self._btn_app_icon)

        self._btn_dark_theme = QToolButton()
        self._btn_dark_theme.setObjectName("StatusThemeBtn")
        self._btn_dark_theme.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self._btn_dark_theme.setAutoRaise(True)
        self._btn_dark_theme.setDefaultAction(self._act_dark_theme)
        self.statusBar().addPermanentWidget(self._btn_dark_theme)
        self.statusBar().showMessage("Open a PDF file to begin.")

    @staticmethod
    def _make_card(title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("SidebarCard")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(12, 10, 12, 12)
        outer.setSpacing(8)
        if title:
            lbl = QLabel(title)
            lbl.setObjectName("CardTitle")
            outer.addWidget(lbl)
        return card, outer

    @staticmethod
    def _make_panel_close_btn(tooltip: str, on_click) -> QPushButton:
        btn = QPushButton("✕")
        btn.setObjectName("PanelCloseBtn")
        btn.setFixedSize(26, 26)
        btn.setToolTip(tooltip)
        btn.clicked.connect(on_click)
        return btn

    # ------------------------------------------------------------------ Settings
    @staticmethod
    def _select_combo_data(combo: QComboBox, value: str) -> None:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _apply_settings_to_ui(self) -> None:
        s = self._settings
        self._select_combo_data(self._combo_cert_source, s.cert_source_mode)
        self._cert_stack.setCurrentIndex(max(0, self._combo_cert_source.currentIndex()))

        self._select_combo_data(self._combo_style, s.style)
        self._sync_font_choices_for_style(preferred_font=s.font_family)
        self._swatch_stamp_color.set_key_or_hex(s.accent_color, emit_signal=False)

        if s.image_path and Path(s.image_path).is_file():
            self._sig_image_path = s.image_path
            self._edit_image.setText(Path(s.image_path).name)
        else:
            self._sig_image_path = None
            self._edit_image.clear()

        self._edit_reason.setText(s.reason)
        self._edit_location.setText(s.location)
        self._chk_date.setChecked(s.show_date)
        self._chk_reason.setChecked(s.show_reason)
        self._chk_location.setChecked(s.show_location)
        self._chk_border.setChecked(s.show_border)

        self._select_combo_data(self._combo_tsa, s.tsa_preset)
        self._edit_tsa.setText(s.tsa_custom_url)
        self._chk_ltv.setChecked(s.embed_ltv)
        self._sync_tsa_controls()

        self._dark_mode = s.theme == "dark"
        self._act_dark_theme.blockSignals(True)
        self._act_dark_theme.setChecked(self._dark_mode)
        self._act_dark_theme.blockSignals(False)

        self._two_page_view = bool(s.two_page_view)
        self._act_two_page.blockSignals(True)
        self._act_two_page.setChecked(self._two_page_view)
        self._act_two_page.blockSignals(False)

        scale_key = s.ui_scale if s.ui_scale in UI_SCALES else "compact"
        self._select_combo_data(self._combo_ui_scale, scale_key)
        self._edit_comment_author.blockSignals(True)
        self._edit_comment_author.setText(s.comment_author)
        self._edit_comment_author.blockSignals(False)
        self._apply_ui_scale(scale_key)
        self._apply_app_icon(s.app_icon or "swiss_curl", apply_window=bool(s.app_icon))
        self._on_text_style_changed()
        self._on_mark_style_changed()
        self._on_shape_style_changed()
        self._on_ink_style_changed()

        self._rebuild_saved_certs_combo(select_path=s.last_cert_path)
        self._rebuild_recent_menu()

    def _apply_app_icon(self, icon_key: str, apply_window: bool = True) -> None:
        key = icon_key if icon_key in APP_ICON_CHOICES else "swiss_curl"
        icon_path = resolve_app_icon_path(key)
        if icon_path is None or not icon_path.is_file():
            return
        qicon = QIcon(str(icon_path))
        if hasattr(self, "_btn_app_icon"):
            self._btn_app_icon.setIcon(qicon)
        if apply_window:
            self.setWindowIcon(qicon)
            app = QApplication.instance()
            if isinstance(app, QApplication):
                app.setWindowIcon(qicon)

    def _on_choose_app_icon(self) -> None:
        cur = self._settings.app_icon if self._settings.app_icon in APP_ICON_CHOICES else "swiss_curl"
        dlg = IconPickerDialog(
            initial_key=cur,
            dark_mode=self._dark_mode,
            first_run=False,
            parent=self,
        )
        if dlg.exec() != IconPickerDialog.DialogCode.Accepted:
            return
        chosen = dlg.selected_icon_key()
        if chosen not in APP_ICON_CHOICES:
            return
        self._settings.app_icon = chosen
        self._save_current_settings()
        self._apply_app_icon(chosen, apply_window=True)
        install_user_desktop_icon(chosen)
        self.statusBar().showMessage(f"App icon changed to {APP_ICON_CHOICES[chosen][0]}.")

    def _sync_settings_from_ui(self) -> None:
        s = self._settings
        s.cert_source_mode = str(self._combo_cert_source.currentData() or "p12")
        s.style = str(self._combo_style.currentData() or "classic")
        s.font_family = str(self._combo_font.currentData() or "sans")
        s.accent_color = self._swatch_stamp_color.current_key_or_hex()
        s.image_path = self._sig_image_path or ""
        s.reason = self._edit_reason.text()
        s.location = self._edit_location.text()
        s.show_date = self._chk_date.isChecked()
        s.show_reason = self._chk_reason.isChecked()
        s.show_location = self._chk_location.isChecked()
        s.show_border = self._chk_border.isChecked()
        s.tsa_preset = str(self._combo_tsa.currentData() or "none")
        s.tsa_custom_url = self._edit_tsa.text()
        s.embed_ltv = self._chk_ltv.isChecked()
        s.pkcs11_module_path = self._combo_pkcs11_module.currentText().strip()
        s.ui_scale = str(self._combo_ui_scale.currentData() or "compact")
        s.theme = "dark" if self._dark_mode else "light"
        s.two_page_view = bool(self._two_page_view)
        s.comment_author = self._edit_comment_author.text().strip()

    def _current_comment_author(self) -> str:
        txt = (
            self._edit_comment_author.text().strip()
            if hasattr(self, "_edit_comment_author")
            else ""
        )
        if txt:
            return txt
        saved = str(getattr(self._settings, "comment_author", "") or "").strip()
        if saved:
            return saved
        return default_comment_author()

    def _on_comment_author_changed(self) -> None:
        author = self._current_comment_author()
        for c in self._page_canvases:
            c.set_comment_author(author)
        for tab in self._doc_tabs:
            for c in tab.page_canvases:
                c.set_comment_author(author)
        self._refresh_active_page_panel()
        self._refresh_comments_nav()
        self._save_current_settings()

    def _save_current_settings(self) -> None:
        if self._suppress_save:
            return
        self._sync_settings_from_ui()
        try:
            save_settings(self._settings)
        except Exception as exc:
            self.statusBar().showMessage(f"Warning: could not save settings: {exc}")

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is getattr(self, "_thumb_list", None) and event.type() == QEvent.Type.Resize:
            self._center_thumb_list()
        elif obj is getattr(self, "_pdf_pane", None) and event.type() == QEvent.Type.Resize:
            self._reposition_side_panel_overlay()
        elif obj is getattr(self, "_side_resize_handle", None):
            etype = event.type()
            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._side_resize_dragging = True
                self._side_resize_start_x = int(event.globalPosition().x())
                self._side_resize_start_w = self._side_panel.width()
                return True
            if etype == QEvent.Type.MouseMove and self._side_resize_dragging:
                dx = self._side_resize_start_x - int(event.globalPosition().x())
                new_w = max(320, min(780, self._side_resize_start_w + dx))
                self._settings.side_panel_width = new_w
                self._reposition_side_panel_overlay()
                return True
            if etype == QEvent.Type.MouseButtonRelease and self._side_resize_dragging:
                self._side_resize_dragging = False
                self._save_current_settings()
                return True
        return super().eventFilter(obj, event)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._shown_once:
            self._shown_once = True
            QTimer.singleShot(0, self._sync_after_show)

    def _sync_after_show(self) -> None:
        if hasattr(self, "_splitter"):
            scale_key = str(self._combo_ui_scale.currentData() or "compact")
            self._apply_splitter_sizes(UI_SCALES[scale_key][1])
            self._toolbar.updateGeometry()
            if self.centralWidget() and self.centralWidget().layout():
                self.centralWidget().layout().activate()
        apply_os_window_theme(self, getattr(self, "_dark_mode", False))

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_splitter"):
            scale_key = str(self._combo_ui_scale.currentData() or "compact")
            self._apply_splitter_sizes(UI_SCALES[scale_key][1])

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Delete:
            if (
                0 <= self._page_index < len(self._page_canvases)
                and self._page_canvases[self._page_index].delete_selected_item()
            ):
                event.accept()
                return
            if self._sig_page_index is not None or any(
                c.get_signature_rect_pt() is not None for c in self._page_canvases
            ):
                self._clear_all_signature_boxes()
                event.accept()
                return
        if (
            self._doc is not None
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            fw = QApplication.focusWidget()
            is_text_input = isinstance(
                fw, (QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox)
            ) or (isinstance(fw, QComboBox) and fw.isEditable())
            if not is_text_input:
                if event.key() == Qt.Key.Key_Escape:
                    if hasattr(self, "_color_popover"):
                        self._color_popover.hide()
                    if self._current_mode != "select":
                        self._set_canvas_mode("select")
                    event.accept()
                    return
                mapped_mode = _TOOL_KEY_SHORTCUTS.get(int(event.key()))
                if mapped_mode is not None:
                    self._on_mode_button_clicked(mapped_mode)
                    event.accept()
                    return
        super().keyPressEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "_splitter"):
            scale_key = str(self._combo_ui_scale.currentData() or "compact")
            self._apply_splitter_sizes(UI_SCALES[scale_key][1])
            QTimer.singleShot(
                0,
                lambda: self._apply_splitter_sizes(
                    UI_SCALES[str(self._combo_ui_scale.currentData() or "compact")][1]
                ),
            )

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._scroll_prefetch_timer.stop()
        self._zoom_render_timer.stop()
        self._save_current_settings()
        for tab in self._doc_tabs:
            if tab.doc is not None:
                try:
                    tab.doc.close()
                except Exception:
                    pass
                tab.doc = None
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:
                pass
            self._doc = None
        super().closeEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        md = event.mimeData()
        if md is not None and md.hasUrls():
            for url in md.urls():
                if url.isLocalFile() and url.toLocalFile().lower().endswith(".pdf"):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        md = event.mimeData()
        if md is not None and md.hasUrls():
            opened = False
            for url in md.urls():
                if url.isLocalFile():
                    local_path = url.toLocalFile()
                    if local_path.lower().endswith(".pdf") and Path(local_path).is_file():
                        self.open_pdf(local_path)
                        opened = True
            if opened:
                event.acceptProposedAction()
                return
        event.ignore()

    # ------------------------------------------------------------ Stamp & Controls
    def _build_stamp_config(self) -> StampConfig:
        signer_name = (
            self._cert_info.display_name
            if self._cert_info is not None
            else "Sample Signer Name"
        )
        now_str = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z").strip()
        style_key = str(self._combo_style.currentData() or "classic")
        font_key = str(self._combo_font.currentData() or "sans")
        accent_rgb = self._swatch_stamp_color.current_rgb()
        return StampConfig(
            signer_name=signer_name,
            date_str=now_str,
            reason=self._edit_reason.text(),
            location=self._edit_location.text(),
            image_path=self._sig_image_path,
            show_date=self._chk_date.isChecked(),
            show_reason=self._chk_reason.isChecked(),
            show_location=self._chk_location.isChecked(),
            show_border=self._chk_border.isChecked(),
            border_color=accent_rgb,
            style=style_key,
            font_family=font_key,
            accent_color=accent_rgb,
        )

    def _sync_font_choices_for_style(
        self, preferred_font: str | None = None
    ) -> None:
        """Populate font dropdown with only fonts designed for the active stamp style."""
        style_key = str(self._combo_style.currentData() or "classic")
        allowed = STYLE_ALLOWED_FONTS.get(style_key, tuple(FONT_FAMILIES.keys()))
        prev = preferred_font or str(self._combo_font.currentData() or "")
        target = prev if prev in allowed else allowed[0]

        self._combo_font.blockSignals(True)
        self._combo_font.clear()
        for fkey in allowed:
            label = FONT_FAMILIES.get(fkey, fkey)
            self._combo_font.addItem(label, userData=fkey)
        self._select_combo_data(self._combo_font, target)
        self._combo_font.blockSignals(False)

        self._combo_font.setEnabled(len(allowed) > 1)
        if len(allowed) <= 1:
            self._combo_font.setToolTip("Fixed by the selected stamp style")
        else:
            self._combo_font.setToolTip("Choose font family for this style")
        apply_combo_delegate(self._combo_font, self._dark_mode)

    def _on_style_changed(self) -> None:
        self._sync_font_choices_for_style()
        self._on_appearance_changed()

    def _on_appearance_changed(self) -> None:
        self._update_stamp_preview()
        self._save_current_settings()

    def _update_stamp_preview(self) -> None:
        cfg = self._build_stamp_config()
        for c in self._page_canvases:
            c.set_stamp_config(cfg)

    def _sync_tsa_controls(self) -> None:
        preset = str(self._combo_tsa.currentData() or "none")
        self._edit_tsa.setEnabled(preset == "custom")
        self._chk_ltv.setEnabled(preset != "none")

    def _on_tsa_changed(self) -> None:
        self._sync_tsa_controls()
        self._save_current_settings()

    def _active_sig_rect(self) -> tuple[float, float, float, float] | None:
        if self._sig_page_index is None:
            return None
        if 0 <= self._sig_page_index < len(self._page_canvases):
            return self._page_canvases[self._sig_page_index].get_signature_rect_pt()
        return None

    def _update_controls(self) -> None:
        has_doc = self._doc is not None and len(self._doc) > 0
        total = len(self._doc) if self._doc is not None else 0
        self._spin_page.blockSignals(True)
        if has_doc:
            self._spin_page.setRange(1, total)
            self._spin_page.setValue(self._page_index + 1)
            self._spin_page.setEnabled(True)
            self._lbl_page_total.setText(f"/ {total}")
        else:
            self._spin_page.setRange(0, 0)
            self._spin_page.setValue(0)
            self._spin_page.setEnabled(False)
            self._lbl_page_total.setText("/ 0")
        self._spin_page.blockSignals(False)

        self._act_prev.setEnabled(has_doc and self._page_index > 0)
        self._act_next.setEnabled(has_doc and self._page_index < total - 1)
        self._act_zoom_in.setEnabled(has_doc)
        self._act_zoom_out.setEnabled(has_doc)
        self._combo_zoom.setEnabled(has_doc)
        self._act_fit_width.setEnabled(has_doc)
        self._act_fit_page.setEnabled(has_doc)
        self._act_find.setEnabled(has_doc)
        self._act_rotate.setEnabled(has_doc)
        self._act_print.setEnabled(has_doc)
        self._act_properties.setEnabled(has_doc)
        self._act_nav_panel.setEnabled(has_doc)
        self._act_comments_panel.setEnabled(has_doc)
        self._act_add_bookmark.setEnabled(has_doc)
        self._btn_pg_up.setEnabled(has_doc and self._page_index > 0)
        self._btn_pg_down.setEnabled(has_doc and self._page_index < total - 1)
        self._btn_pg_rot_ccw.setEnabled(has_doc)
        self._btn_pg_rot_cw.setEnabled(has_doc)
        self._btn_pg_del.setEnabled(has_doc and total > 1)
        self._btn_pg_extract.setEnabled(has_doc)
        self._btn_pg_merge.setEnabled(has_doc)
        display_zoom_pct = round((self._zoom / DEFAULT_BASE_ZOOM) * 100)
        self._combo_zoom.blockSignals(True)
        self._combo_zoom.setCurrentText(f"{display_zoom_pct}%")
        zoom_le = self._combo_zoom.lineEdit()
        if zoom_le is not None:
            zoom_le.setCursorPosition(0)
        self._combo_zoom.blockSignals(False)

        box = self._active_sig_rect()
        has_box = has_doc and box is not None
        self._btn_clear_box.setVisible(has_box)
        self._btn_clear_box.setEnabled(has_box)
        self._act_save_filled.setEnabled(has_doc)
        self._act_save_as.setEnabled(has_doc)
        self._act_present.setEnabled(has_doc)
        self._btn_save_filled.setEnabled(has_doc)
        self._btn_save_as.setEnabled(has_doc)
        self._act_undo.setEnabled(has_doc and bool(self._undo_stack))
        self._act_redo.setEnabled(has_doc and bool(self._redo_stack))
        self._btn_sign.setEnabled(has_box and self._cert_info is not None)
        self._update_window_title()

    def _apply_ui_scale(self, scale_key: str) -> None:
        """Scale application font, theme palette, toolbar, lateral buttons, and side panel."""
        factor = UI_SCALES.get(scale_key, UI_SCALES["compact"])[1]
        base_pt = max(10, round(11 * factor))
        dark = self._dark_mode

        app = QApplication.instance()
        if app is not None:
            font = app.font()
            if font.pointSize() != base_pt:
                font.setPointSize(base_pt)
                app.setFont(font)

            pal = QPalette()
            if dark:
                pal.setColor(QPalette.ColorRole.Window, QColor("#141416"))
                pal.setColor(QPalette.ColorRole.WindowText, QColor("#e4e4e7"))
                pal.setColor(QPalette.ColorRole.Base, QColor("#1e1e20"))
                pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#27272a"))
                pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1e1e20"))
                pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#f4f4f5"))
                pal.setColor(QPalette.ColorRole.Text, QColor("#e4e4e7"))
                pal.setColor(QPalette.ColorRole.Button, QColor("#1e1e20"))
                pal.setColor(QPalette.ColorRole.ButtonText, QColor("#e4e4e7"))
                pal.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
                pal.setColor(QPalette.ColorRole.Highlight, QColor("#3b82f6"))
                pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
                pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#a1a1aa"))
                for role in (
                    QPalette.ColorRole.Text,
                    QPalette.ColorRole.WindowText,
                    QPalette.ColorRole.ButtonText,
                ):
                    pal.setColor(QPalette.ColorGroup.Disabled, role, QColor("#71717a"))

                win_bg = "#141416"
                card_bg = "#1e1e20"
                card_border = "#2e2e32"
                text_primary = "#e4e4e7"
                tab_bg = "#1e1e20"
                tab_text = "#a1a1aa"
                tab_sel_bg = "#27272a"
                tab_sel_text = "#f4f4f5"
                tab_sel_border = "#52525b"
                tab_hover_bg = "#27272a"
                input_bg = "#141416"
                input_border = "#3f3f46"
                focus_border = "#3b82f6"
                btn_bg = "#27272a"
                btn_hover = "#333338"
                btn_dis_bg = "#1e1e20"
                btn_dis_fg = "#71717a"
                menu_bg = "#1e1e20"
                tip_bg = "#1e1e20"
                tip_fg = "#f4f4f5"
                tip_border = "#3f3f46"
            else:
                pal.setColor(QPalette.ColorRole.Window, QColor("#f8fafc"))
                pal.setColor(QPalette.ColorRole.WindowText, QColor("#0f172a"))
                pal.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
                pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#f1f5f9"))
                pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#ffffff"))
                pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#0f172a"))
                pal.setColor(QPalette.ColorRole.Text, QColor("#0f172a"))
                pal.setColor(QPalette.ColorRole.Button, QColor("#ffffff"))
                pal.setColor(QPalette.ColorRole.ButtonText, QColor("#0f172a"))
                pal.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
                pal.setColor(QPalette.ColorRole.Highlight, QColor("#2563eb"))
                pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
                pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#64748b"))
                for role in (
                    QPalette.ColorRole.Text,
                    QPalette.ColorRole.WindowText,
                    QPalette.ColorRole.ButtonText,
                ):
                    pal.setColor(QPalette.ColorGroup.Disabled, role, QColor("#94a3b8"))

                win_bg = "#f8fafc"
                card_bg = "#ffffff"
                card_border = "#e2e8f0"
                text_primary = "#0f172a"
                tab_bg = "#e2e8f0"
                tab_text = "#475569"
                tab_sel_bg = "#ffffff"
                tab_sel_text = "#1d4ed8"
                tab_sel_border = "#cbd5e1"
                tab_hover_bg = "#f1f5f9"
                input_bg = "#ffffff"
                input_border = "#cbd5e1"
                focus_border = "#2563eb"
                btn_bg = "#ffffff"
                btn_hover = "#f1f5f9"
                btn_dis_bg = "#e2e8f0"
                btn_dis_fg = "#94a3b8"
                menu_bg = "#ffffff"
                tip_bg = "#ffffff"
                tip_fg = "#0f172a"
                tip_border = "#cbd5e1"

            menu_pad_v = max(5, round(6 * factor))
            menu_pad_h = max(12, round(16 * factor))

            app.setPalette(pal)
            QToolTip.setPalette(pal)

            app_css = (
                f"QMainWindow, QWidget, QDialog, QInputDialog, QMessageBox {{ color: {text_primary}; font-size: {base_pt}pt; }} "
                f"QDialog, QInputDialog, QMessageBox {{ background-color: {win_bg}; }} "
                f"QGroupBox {{ border: 1px solid {card_border}; border-radius: 8px; margin-top: 10px; "
                f"padding-top: 10px; font-weight: 600; color: {text_primary}; }} "
                f"QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; "
                f"left: 10px; padding: 0 5px; color: {text_primary}; }} "
                f"QCheckBox, QRadioButton {{ color: {text_primary}; spacing: 6px; }} "
                f"QFrame#SidebarCard {{ background-color: {card_bg}; border: 1px solid {card_border}; "
                f"border-radius: 10px; }} "
                f"QLabel#CardTitle {{ font-weight: bold; color: {text_primary}; "
                f"font-size: {round(13.5 * factor)}px; padding-bottom: 2px; border: none; }} "
                f"QTabWidget::pane {{ border: none; background: {win_bg}; }} "
                f"QTabBar::tab {{ background: transparent; color: {tab_text}; border-radius: 6px; "
                f"padding: {round(5 * factor)}px {round(11 * factor)}px; margin-right: 4px; font-weight: 600; }} "
                f"QTabBar::tab:selected {{ background: {tab_sel_bg}; color: {tab_sel_text}; "
                f"border: 1px solid {tab_sel_border}; }} "
                f"QTabBar::tab:hover:!selected {{ background: {tab_hover_bg}; color: {text_primary}; }} "
                f"QTabWidget#NavTabs QTabBar::tab {{ padding: {round(4 * factor)}px {round(8 * factor)}px; margin-right: 2px; }} "
                f"QComboBox, QLineEdit, QSpinBox, QPlainTextEdit, QTextEdit {{ "
                f"background-color: {input_bg}; color: {text_primary}; font-size: {base_pt}pt; "
                f"border: 1px solid {input_border}; border-radius: 6px; padding: 4px 8px; }} "
                f"QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{ "
                f"border-color: {focus_border}; }} "
                f"QComboBox QAbstractItemView {{ background-color: {menu_bg}; color: {text_primary}; "
                f"border: 1px solid {input_border}; selection-background-color: {focus_border}; "
                f"selection-color: #ffffff; outline: 0; }} "
                f"QPushButton {{ background-color: {btn_bg}; color: {text_primary}; font-size: {base_pt}pt; "
                f"border: 1px solid {input_border}; border-radius: 6px; padding: 5px 10px; }} "
                f"QPushButton:hover {{ background-color: {btn_hover}; border-color: {focus_border}; }} "
                f"QPushButton:disabled {{ background-color: {btn_dis_bg}; color: {btn_dis_fg}; "
                f"border-color: {card_border}; }} "
                f"QPushButton#ClearBoxBtn {{ background: transparent; color: {tab_text}; "
                f"border: 1px solid {card_border}; border-radius: 5px; padding: 3px 10px; font-weight: 500; }} "
                f"QPushButton#ClearBoxBtn:hover {{ background: {tab_hover_bg}; color: {text_primary}; "
                f"border-color: {input_border}; }} "
                f"QPushButton#PanelCloseBtn {{ padding: 0px; border-radius: 6px; font-weight: 600; "
                f"border: 1px solid transparent; background: transparent; color: {tab_text}; }} "
                f"QPushButton#PanelCloseBtn:hover {{ background: {tab_hover_bg}; color: {text_primary}; border-color: transparent; }} "
                f"QMenu {{ background-color: {menu_bg}; color: {text_primary}; border: 1px solid {input_border}; "
                f"padding: 4px; font-size: {base_pt}pt; }} "
                f"QMenu::item {{ padding: {menu_pad_v}px {menu_pad_h}px; border-radius: 5px; "
                f"background-color: transparent; color: {text_primary}; }} "
                f"QMenu::item:selected {{ background-color: {focus_border}; color: #ffffff; }} "
                f"QMenu::item:disabled {{ color: {btn_dis_fg}; background-color: transparent; }} "
                f"QMenu::separator {{ height: 1px; background: {card_border}; margin: 4px 8px; }} "
                f"QToolTip {{ background-color: {tip_bg}; color: {tip_fg}; border: 1px solid {tip_border}; "
                f"padding: 5px 8px; font-size: {base_pt}pt; }} "
                f"QStatusBar {{ background-color: {win_bg}; color: {tab_text}; font-size: {base_pt}pt; "
                f"border-top: 1px solid {card_border}; }} "
                f"QStatusBar::item {{ border: none; }} "
                f"QSplitter::handle {{ background: {card_border}; }} "
                f"QSplitter::handle:hover {{ background: {focus_border}; }} "
                f"QFrame#SearchBar {{ background-color: {card_bg}; border-bottom: 1px solid {card_border}; }} "
                f"QFrame#NavPanel {{ background-color: {win_bg}; border-right: 1px solid {card_border}; }} "
                f"QFrame#CommentsPanel {{ background-color: {win_bg}; border-right: 1px solid {card_border}; }} "
                f"QFrame#DocTabStrip {{ background-color: {win_bg}; border-bottom: 1px solid {card_border}; }} "
                f"QTabBar#DocTabBar::tab {{ background: transparent; color: {tab_text}; border-top-left-radius: 1px; "
                f"border-top-right-radius: 1px; border: 1px solid transparent; border-top: 2px solid transparent; "
                f"padding: {round(5 * factor)}px {round(10 * factor)}px; margin-right: 3px; font-weight: 500; }} "
                f"QTabBar#DocTabBar::tab:selected {{ background: {card_bg}; color: {text_primary}; font-weight: 600; "
                f"border: 1px solid {card_border}; border-top: 2px solid {focus_border}; border-bottom: none; }} "
                f"QTabBar#DocTabBar::tab:hover:!selected {{ background: {tab_hover_bg}; color: {text_primary}; }} "
                f"QPushButton#DocTabCloseBtn {{ background: transparent; border: none; border-radius: 4px; "
                f"padding: 0px; color: {tab_text}; font-size: {max(9, round(9 * factor))}pt; }} "
                f"QPushButton#DocTabCloseBtn:hover {{ background: {tab_hover_bg}; color: {text_primary}; }} "
                f"QPushButton#DocTabAddBtn {{ background: transparent; border: none; border-radius: 6px; "
                f"padding: 0px; color: {tab_text}; font-weight: 600; }} "
                f"QPushButton#DocTabAddBtn:hover {{ background: {tab_hover_bg}; color: {text_primary}; }} "
                f"QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px 1px; }} "
                f"QScrollBar::handle:vertical {{ background: {input_border}; border-radius: 4px; min-height: 24px; }} "
                f"QScrollBar::handle:vertical:hover {{ background: {tab_text}; }} "
                f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ width: 0px; height: 0px; border: none; background: none; }} "
                f"QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 1px 2px; }} "
                f"QScrollBar::handle:horizontal {{ background: {input_border}; border-radius: 4px; min-width: 24px; }} "
                f"QScrollBar::handle:horizontal:hover {{ background: {tab_text}; }} "
                f"QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; height: 0px; border: none; background: none; }} "
                f"QListWidget#ThumbList {{ background-color: transparent; color: {text_primary}; "
                f"border: none; padding: 2px; outline: 0; }} "
                f"QListWidget#ThumbList::item {{ padding: 6px; border-radius: 8px; border: 2px solid transparent; }} "
                f"QListWidget#ThumbList::item:selected {{ background-color: {tab_sel_bg}; "
                f"color: {tab_sel_text}; border: 2px solid {focus_border}; }} "
                f"QListWidget#CommentNavList {{ background-color: {card_bg}; color: {text_primary}; "
                f"border: 1px solid {card_border}; border-radius: 8px; padding: 4px; outline: 0; }} "
                f"QListWidget#CommentNavList::item {{ padding: 5px 6px; border-radius: 6px; border: 1px solid transparent; }} "
                f"QListWidget#CommentNavList::item:selected {{ background-color: {tab_sel_bg}; "
                f"color: {tab_sel_text}; border: 1px solid {focus_border}; }} "
                f"QTreeWidget {{ background-color: {card_bg}; color: {text_primary}; "
                f"border: 1px solid {card_border}; border-radius: 8px; padding: 4px; font-size: {max(8, base_pt - 1)}pt; }} "
                f"QTreeWidget::item {{ padding: 2px 4px; }} "
                f"QToolButton#PageIconBtn {{ background: transparent; border: none; border-radius: 5px; padding: 3px; }} "
                f"QToolButton#PageIconBtn:hover:!disabled {{ background: {tab_hover_bg}; }} "
                f"QFrame#PageIconSep {{ background: {card_border}; border: none; }} "
                f"QWidget#PagesFooter {{ border-top: 1px solid {card_border}; }} "
                f"QPushButton#PagesFooterBtn {{ padding: {max(3, round(3 * factor))}px {max(4, round(5 * factor))}px; font-size: {max(9, base_pt - 1)}pt; }} "
                f"QToolButton#StatusThemeBtn {{ background: transparent; border: none; border-radius: 5px; "
                f"padding: 2px 8px; color: {text_primary}; font-size: {base_pt}pt; }} "
                f"QToolButton#StatusThemeBtn:hover {{ background: {tab_hover_bg}; }} "
                f"QWidget#OverlaySidePanel {{ background-color: {win_bg}; border-left: 1px solid {card_border}; }}"
            )
            if app.styleSheet() != app_css:
                app.setStyleSheet(app_css)

        apply_os_window_theme(self, dark)

        self.setFont(QApplication.font())
        self._toolbar.setFont(QApplication.font())
        tb_icon_px = round(19 * factor)
        self._toolbar.setIconSize(QSize(tb_icon_px, tb_icon_px))

        icon_norm = "#ffffff" if dark else "#111827"
        icon_act = "#ffffff" if dark else "#111827"
        self._act_open.setIcon(make_svg_icon("open", icon_norm, icon_act))
        self._act_save_filled.setIcon(make_svg_icon("save", icon_norm, icon_act))
        self._act_undo.setIcon(make_svg_icon("undo", icon_norm, icon_act))
        self._act_redo.setIcon(make_svg_icon("redo", icon_norm, icon_act))
        self._act_find.setIcon(make_svg_icon("search", icon_norm, icon_act))
        self._act_rotate.setIcon(make_svg_icon("rotate", icon_norm, icon_act))
        self._act_print.setIcon(make_svg_icon("print", icon_norm, icon_act))
        self._act_properties.setIcon(make_svg_icon("properties", icon_norm, icon_act))
        self._act_fit_page.setIcon(make_svg_icon("fit_page", icon_norm, icon_act))
        self._act_two_page.setIcon(make_svg_icon("two_page", icon_norm, icon_act))
        self._act_nav_panel.setIcon(make_svg_icon("pages", icon_norm, icon_act))
        self._act_comments_panel.setIcon(make_svg_icon("comment", icon_norm, icon_act))
        self._act_add_bookmark.setIcon(make_svg_icon("bookmark", icon_norm, icon_act))
        self._act_present.setIcon(make_svg_icon("present", icon_norm, icon_act))
        self._act_reader.setIcon(make_svg_icon("reader", icon_norm, icon_act))
        if dark:
            self._act_dark_theme.setText("Light Mode")
            self._act_dark_theme.setIcon(make_svg_icon("sun", icon_norm, icon_act))
        else:
            self._act_dark_theme.setText("Dark Mode")
            self._act_dark_theme.setIcon(make_svg_icon("moon", icon_norm, icon_act))
        if hasattr(self, "_btn_dark_theme"):
            self._btn_dark_theme.setIconSize(QSize(round(16 * factor), round(16 * factor)))
        if hasattr(self, "_btn_app_icon"):
            self._btn_app_icon.setIconSize(QSize(round(16 * factor), round(16 * factor)))
        pg_btn_sz = QSize(round(28 * factor), round(28 * factor))
        pg_ico_sz = QSize(round(18 * factor), round(18 * factor))
        for pbtn, piname in (
            (self._btn_pg_up, "arrow_up"),
            (self._btn_pg_down, "arrow_down"),
            (self._btn_pg_rot_ccw, "rotate_ccw"),
            (self._btn_pg_rot_cw, "rotate_cw"),
        ):
            pbtn.setFixedSize(pg_btn_sz)
            pbtn.setIconSize(pg_ico_sz)
            pbtn.setIcon(make_svg_icon(piname, icon_norm, icon_act))

        if dark:
            tb_bg = "#1b1b1d"
            tb_border = "#2e2e32"
            tb_fg = "#e4e4e7"
            tb_hover = "#2a2a2e"
            tb_checked = "#2e2e34"
            tb_dis = "#71717a"
            tb_sep = "#3f3f46"
        else:
            tb_bg = "#f8fafc"
            tb_border = "#e2e8f0"
            tb_fg = "#0f172a"
            tb_hover = "#e2e8f0"
            tb_checked = "#dbeafe"
            tb_dis = "#94a3b8"
            tb_sep = "#cbd5e1"

        chev_path = chevron_icon_path("#d4d4d8" if dark else "#475569", max(12, round(14 * factor)))
        self._toolbar.setStyleSheet(
            f"QToolBar {{ background: {tb_bg}; border-bottom: 1px solid {tb_border}; "
            f"spacing: {max(3, round(3 * factor))}px; padding: {round(3 * factor)}px; }} "
            f"QToolBar::separator {{ width: 1px; background: {tb_sep}; margin: 4px 4px; }} "
            f"QToolButton {{ padding: {round(2.5 * factor)}px {round(4 * factor)}px; color: {tb_fg}; "
            f"border: none; border-radius: 6px; font-size: {base_pt}pt; }} "
            f"QToolButton[popupMode=\"1\"] {{ padding-right: {round(18 * factor)}px; }} "
            f"QToolButton::menu-button {{ border: none; background: transparent; "
            f"width: {round(16 * factor)}px; border-top-right-radius: 6px; border-bottom-right-radius: 6px; }} "
            f"QToolButton::menu-button:hover {{ background: {tb_hover}; }} "
            f"QToolButton::menu-arrow {{ image: url({chev_path}); width: {round(11 * factor)}px; height: {round(11 * factor)}px; }} "
            f"QToolButton#qt_toolbar_ext_button {{ padding: 0px 2px; min-width: 22px; "
            f"background: {tb_hover}; border-radius: 4px; }} "
            f"QLabel {{ color: {tb_fg}; font-size: {base_pt}pt; }} "
            f"QToolButton:hover {{ background: {tb_hover}; }} "
            f"QToolButton:checked {{ background: {tb_checked}; }} "
            f"QToolButton:disabled {{ color: {tb_dis}; }}"
        )

        fm = QFontMetrics(QApplication.font())
        zoom_w = max(round(76 * factor), fm.horizontalAdvance("500%") + round(36 * factor))
        page_w = max(round(46 * factor), fm.horizontalAdvance("9999") + round(20 * factor))
        ui_w = max(round(78 * factor), fm.horizontalAdvance("165%") + round(42 * factor))
        self._combo_zoom.setFixedWidth(zoom_w)
        self._spin_page.setFixedWidth(page_w)
        if hasattr(self, "_combo_ui_scale_tb"):
            self._combo_ui_scale_tb.setFixedWidth(ui_w)
        zoom_le = self._combo_zoom.lineEdit()
        if zoom_le is not None:
            zoom_le.setCursorPosition(0)

        bar_w = round(70 * factor)
        btn_w = round(60 * factor)
        btn_h = round(46 * factor)
        icon_px = round(19 * factor)
        btn_font_px = round(11.5 * factor)

        if dark:
            self._left_bar.setStyleSheet(
                "QFrame { background: #141416; border-right: 1px solid #2e2e32; }"
            )
            btn_css = (
                f"QToolButton {{ background: transparent; border: 1px solid transparent; "
                f"border-radius: 8px; padding: 2px 1px; font-size: {btn_font_px}px; color: #d4d4d8; }} "
                "QToolButton:hover { background: #27272a; color: #f4f4f5; } "
                "QToolButton:checked { background: #2e2e34; border: 1px solid #52525b; "
                "color: #f4f4f5; font-weight: bold; } "
                "QToolButton:disabled { background: transparent; color: #71717a; }"
            )
            scroll_css = "QScrollArea { background: #0d0d0f; border: none; }"
        else:
            self._left_bar.setStyleSheet(
                "QFrame { background: #f8fafc; border-right: 1px solid #e2e8f0; }"
            )
            btn_css = self._tool_btn_css_tpl.format(font_px=btn_font_px)
            scroll_css = "QScrollArea { background: #e5e7eb; border: none; }"

        self._empty_scroll.setStyleSheet(scroll_css)
        self._scroll.setStyleSheet(scroll_css)
        for tab in self._doc_tabs:
            tab.scroll.setStyleSheet(scroll_css)

        self._left_bar.setFixedWidth(bar_w)
        for mode_key, btn in self._mode_buttons.items():
            btn.setFixedSize(btn_w, btn_h)
            btn.setIconSize(QSize(icon_px, icon_px))
            btn.setIcon(make_svg_icon(mode_key, icon_norm, icon_act))
            btn.setStyleSheet(btn_css)

        self._apply_splitter_sizes(factor)
        self._toolbar.updateGeometry()
        self._btn_sign.setMinimumHeight(round(38 * factor))

        if dark:
            self._lbl_cert_info.setStyleSheet(
                f"QLabel {{ background: #141416; border: 1px solid #2e2e32; "
                f"border-radius: 6px; padding: 6px; color: #d4d4d8; font-size: {round(12.5 * factor)}px; }}"
            )
            self._lbl_form_fields.setStyleSheet(
                f"color: #d4d4d8; font-size: {round(12.5 * factor)}px;"
            )
            self._lbl_text_hint.setStyleSheet(
                f"color: #a1a1aa; font-size: {round(12 * factor)}px;"
            )
            self._lbl_marks_hint.setStyleSheet(
                f"color: #a1a1aa; font-size: {round(12 * factor)}px;"
            )
            self._lbl_box_info.setStyleSheet(
                f"color: #d4d4d8; font-size: {round(12.5 * factor)}px;"
            )
            self._lbl_insp_summary.setStyleSheet(
                f"font-weight: bold; color: #e4e4e7; font-size: {round(12.5 * factor)}px;"
            )
            self._lbl_toc_info.setStyleSheet(
                f"color: #d4d4d8; font-size: {round(12.5 * factor)}px;"
            )
            self._lbl_comments_info.setStyleSheet(
                f"color: #d4d4d8; font-size: {round(12.5 * factor)}px;"
            )
            self._btn_sign.setStyleSheet(
                "QPushButton { background-color: #2563eb; color: #ffffff; font-weight: bold; "
                "border-radius: 7px; padding: 8px; border: none; } "
                "QPushButton:hover { background-color: #1d4ed8; } "
                "QPushButton:disabled { background-color: #27272a; color: #71717a; }"
            )
        else:
            self._lbl_cert_info.setStyleSheet(
                f"QLabel {{ background: #f3f5f8; border: 1px solid #d5dbe4; "
                f"border-radius: 4px; padding: 6px; color: #334155; font-size: {round(12.5 * factor)}px; }}"
            )
            self._lbl_form_fields.setStyleSheet(
                f"color: #475569; font-size: {round(12.5 * factor)}px;"
            )
            self._lbl_text_hint.setStyleSheet(
                f"color: #64748b; font-size: {round(12 * factor)}px;"
            )
            self._lbl_marks_hint.setStyleSheet(
                f"color: #64748b; font-size: {round(12 * factor)}px;"
            )
            self._lbl_box_info.setStyleSheet(
                f"color: #475569; font-size: {round(12.5 * factor)}px;"
            )
            self._lbl_insp_summary.setStyleSheet(
                f"font-weight: bold; color: #334155; font-size: {round(12.5 * factor)}px;"
            )
            self._lbl_toc_info.setStyleSheet(
                f"color: #475569; font-size: {round(12.5 * factor)}px;"
            )
            self._lbl_comments_info.setStyleSheet(
                f"color: #475569; font-size: {round(12.5 * factor)}px;"
            )
            self._btn_sign.setStyleSheet(
                "QPushButton { background-color: #1d4ed8; color: white; font-weight: bold; "
                "border-radius: 7px; padding: 8px; border: none; } "
                "QPushButton:hover { background-color: #1e40af; } "
                "QPushButton:disabled { background-color: #cbd5e1; color: #64748b; }"
            )

        for sw in (
            self._swatch_text_color,
            self._swatch_mark_color,
            self._swatch_hl_color,
            self._swatch_ul_color,
            self._swatch_so_color,
            self._swatch_shape_color,
            self._swatch_ink_color,
            self._swatch_comment_color,
            self._swatch_stamp_color,
        ):
            sw.set_dark_mode(dark)
            sw.set_ui_scale(factor)

        for c in self._page_canvases:
            c.set_dark_mode(dark)
        for tab in self._doc_tabs:
            for c in tab.page_canvases:
                c.set_dark_mode(dark)

        for cb in self.findChildren(QComboBox):
            apply_combo_delegate(cb, dark)

        if hasattr(self, "_combo_ui_scale_tb"):
            self._combo_ui_scale_tb.blockSignals(True)
            self._select_combo_data(self._combo_ui_scale_tb, scale_key)
            self._combo_ui_scale_tb.blockSignals(False)

    def _set_ui_scale(self, scale_key: str) -> None:
        scale_key = scale_key if scale_key in UI_SCALES else "compact"
        self._combo_ui_scale.blockSignals(True)
        self._select_combo_data(self._combo_ui_scale, scale_key)
        self._combo_ui_scale.blockSignals(False)
        self._apply_ui_scale(scale_key)
        self._refresh_signature_inspector()
        self._save_current_settings()

    def _on_toolbar_ui_scale_changed(self) -> None:
        scale_key = str(self._combo_ui_scale_tb.currentData() or "compact")
        self._set_ui_scale(scale_key)

    def _on_theme_toggled(self, checked: bool) -> None:
        self._dark_mode = bool(checked)
        scale_key = str(self._combo_ui_scale.currentData() or "compact")
        self._apply_ui_scale(scale_key)
        self._refresh_signature_inspector()
        self._save_current_settings()

    def _reposition_side_panel_overlay(self) -> None:
        if not hasattr(self, "_pdf_pane") or not hasattr(self, "_side_panel"):
            return
        scale_key = str(self._combo_ui_scale.currentData() or "compact")
        factor = UI_SCALES[scale_key][1]
        saved_w = int(getattr(self._settings, "side_panel_width", 0) or 0)
        target_w = saved_w if 320 <= saved_w <= 780 else min(520, round(380 * factor))
        pw = self._pdf_pane.width()
        ph = self._pdf_pane.height()
        if pw <= 0 or ph <= 0:
            return
        w = min(target_w, max(280, pw - 24))
        self._side_panel.setGeometry(max(0, pw - w), 0, w, ph)
        if hasattr(self, "_side_resize_handle"):
            self._side_resize_handle.setGeometry(0, 0, 6, ph)
            self._side_resize_handle.raise_()
        if self._side_panel.isVisible():
            self._side_panel.raise_()

    def _apply_splitter_sizes(self, factor: float) -> None:
        saved_nav_w = int(getattr(self._settings, "nav_panel_width", 0) or 0)
        target_nav_w = (
            saved_nav_w
            if _NAV_PANEL_MIN_W <= saved_nav_w <= 420
            else min(420, max(_NAV_PANEL_MIN_W, round(_NAV_PANEL_MIN_W * factor)))
        )
        target_cm_w = (
            self._comments_panel_w
            if 220 <= self._comments_panel_w <= 460
            else round(265 * factor)
        )
        nav_used = target_nav_w if self._nav_panel.isVisibleTo(self) else 0
        cm_used = target_cm_w if self._comments_panel.isVisibleTo(self) else 0
        mid_w = max(280, self.width() - nav_used - cm_used)
        self._splitter.setSizes([target_nav_w, target_cm_w, mid_w])
        self._center_thumb_list()
        self._reposition_side_panel_overlay()

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        changed = False
        if self._nav_panel.isVisible():
            nw = self._nav_panel.width()
            if _NAV_PANEL_MIN_W <= nw <= 420:
                self._settings.nav_panel_width = nw
                changed = True
        if self._comments_panel.isVisible():
            cw = self._comments_panel.width()
            if 220 <= cw <= 460:
                self._comments_panel_w = cw
        if changed:
            self._save_current_settings()
        self._center_thumb_list()
        self._reposition_side_panel_overlay()

    def _on_toggle_nav_panel(self, checked: bool) -> None:
        if not self._act_reader.isChecked():
            self._nav_panel.setVisible(bool(checked))
            if checked:
                scale_key = str(self._combo_ui_scale.currentData() or "comfortable")
                self._apply_splitter_sizes(UI_SCALES[scale_key][1])

    def _make_int_size_combo(
        self, presets: list[int], default: int, lo: int, hi: int, on_change
    ) -> QComboBox:
        cb = QComboBox()
        cb.setEditable(True)
        cb.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for val in presets:
            cb.addItem(str(val), userData=val)
        cb.setCurrentText(str(default))
        le = cb.lineEdit()
        if le is not None:
            le.setValidator(QIntValidator(lo, hi, self))
            le.setPlaceholderText(f"{lo}–{hi}")

            def _commit_text() -> None:
                parsed = self._parse_int_combo(cb, default, lo, hi)
                if cb.currentText().strip() != str(parsed):
                    cb.blockSignals(True)
                    cb.setCurrentText(str(parsed))
                    cb.blockSignals(False)
                on_change()

            le.editingFinished.connect(_commit_text)
        cb.currentIndexChanged.connect(lambda _idx: on_change())
        cb.currentTextChanged.connect(
            lambda txt: on_change()
            if txt.strip().isdigit() and lo <= int(txt.strip()) <= hi
            else None
        )
        return cb

    @staticmethod
    def _parse_clamped_int(text: str, default: int, lo: int, hi: int) -> int:
        m = re.search(r"-?\d+(?:[.,]\d+)?", text.strip())
        if not m:
            return default
        try:
            val = round(float(m.group(0).replace(",", ".")))
        except ValueError:
            return default
        return max(lo, min(hi, val))

    @staticmethod
    def _parse_int_combo(combo: QComboBox, default: int, lo: int, hi: int) -> int:
        return MainWindow._parse_clamped_int(combo.currentText(), default, lo, hi)

    def _update_contextual_fill_cards(
        self, mode: str, selected_obj: object = None
    ) -> None:
        group: Optional[str] = None
        if mode == "text":
            group = "text"
        elif mode in ("check", "cross"):
            group = "marks"
        elif mode in ("highlight", "underline", "strikeout"):
            group = "markup"
        elif mode == "shape":
            group = "shape"
        elif mode == "ink":
            group = "ink"
        elif mode == "image":
            group = "image"
        elif mode == "comment":
            group = "comment"
        elif selected_obj is not None:
            if isinstance(selected_obj, TextOverlay):
                group = "text" if selected_obj.kind == "text" else "marks"
            elif isinstance(selected_obj, MarkupAnnotation):
                group = "markup"
            elif isinstance(selected_obj, ShapeAnnotation):
                group = "shape"
            elif isinstance(selected_obj, InkAnnotation):
                group = "ink"
            elif isinstance(selected_obj, ImageAnnotation):
                group = "image"
            elif isinstance(selected_obj, CommentAnnotation):
                group = "comment"

        self._card_text.setVisible(group == "text")
        self._card_marks.setVisible(group == "marks")
        self._card_markup.setVisible(group == "markup")
        self._card_shapes.setVisible(group == "shape")
        self._card_ink.setVisible(group == "ink")
        self._card_image.setVisible(group == "image")
        self._card_comment.setVisible(group == "comment")
        self._card_page_save.setVisible(True)

        if group == "markup":
            if mode in ("highlight", "underline", "strikeout"):
                mk_kind = mode
            elif isinstance(selected_obj, MarkupAnnotation):
                mk_kind = selected_obj.kind
            else:
                mk_kind = "highlight"
            if self._lbl_markup_title is not None:
                self._lbl_markup_title.setText(
                    {
                        "highlight": "Highlight",
                        "underline": "Underline",
                        "strikeout": "Strikeout",
                    }.get(mk_kind, "Highlight")
                )
            self._markup_form.setRowVisible(0, mk_kind == "highlight")
            self._markup_form.setRowVisible(1, mk_kind == "underline")
            self._markup_form.setRowVisible(2, mk_kind == "strikeout")
            self._markup_form.setRowVisible(3, mk_kind == "highlight")
        elif group == "marks":
            if mode == "cross" or (
                isinstance(selected_obj, TextOverlay) and selected_obj.kind == "cross"
            ):
                self._swatch_mark_color.set_preview_variant("cross")
            else:
                self._swatch_mark_color.set_preview_variant("check")
        elif group == "shape":
            sh_kind = (
                selected_obj.kind
                if isinstance(selected_obj, ShapeAnnotation)
                else str(self._combo_shape_kind.currentData() or "rect")
            )
            self._swatch_shape_color.set_preview_variant(sh_kind)

    def _set_side_panel_open(self, open_panel: bool) -> None:
        self._side_panel_open = bool(open_panel)
        self._act_side_panel.blockSignals(True)
        self._act_side_panel.setChecked(self._side_panel_open)
        self._act_side_panel.blockSignals(False)
        show_panel = self._side_panel_open and not self._act_reader.isChecked()
        self._side_panel.setVisible(show_panel)
        if show_panel:
            self._reposition_side_panel_overlay()

    def _on_side_tab_changed(self, idx: int) -> None:
        if hasattr(self, "_sign_action_group"):
            self._sign_action_group.setVisible(idx == self._sign_tab_idx)

    def _on_toggle_side_panel(self, checked: bool) -> None:
        if checked:
            self._tabs.setTabVisible(self._fill_tab_idx, True)
            self._tabs.setTabVisible(self._sign_tab_idx, True)
            self._tabs.setTabVisible(self._inspector_tab_idx, True)
            self._tabs.tabBar().setVisible(True)
            self._sign_action_group.setVisible(
                self._tabs.currentIndex() == self._sign_tab_idx
            )
            self._update_contextual_fill_cards(self._current_mode)
        self._set_side_panel_open(bool(checked))

    def _set_comments_panel_open(self, open_panel: bool) -> None:
        self._comments_panel_open = bool(open_panel)
        self._act_comments_panel.blockSignals(True)
        self._act_comments_panel.setChecked(self._comments_panel_open)
        self._act_comments_panel.blockSignals(False)
        show_panel = self._comments_panel_open and not self._act_reader.isChecked()
        self._comments_panel.setVisible(show_panel)
        if show_panel:
            scale_key = str(self._combo_ui_scale.currentData() or "compact")
            self._apply_splitter_sizes(UI_SCALES[scale_key][1])

    def _on_toggle_comments_panel(self, checked: bool) -> None:
        self._set_comments_panel_open(bool(checked))
        if checked and self._current_mode != "comment":
            self._set_canvas_mode("comment")
        elif not checked and self._current_mode == "comment":
            self._set_canvas_mode("select")

    def _on_toggle_reader_mode(self, checked: bool) -> None:
        self._nav_panel.setVisible(
            not checked and self._act_nav_panel.isChecked()
        )
        self._left_bar.setVisible(not checked)
        self._side_panel.setVisible(not checked and self._side_panel_open)
        self._comments_panel.setVisible(not checked and self._comments_panel_open)
        if not checked:
            scale_key = str(self._combo_ui_scale.currentData() or "compact")
            self._apply_splitter_sizes(UI_SCALES[scale_key][1])
        if checked:
            self.statusBar().showMessage(
                "Reader mode active (press F11 to restore toolbars)."
            )
        else:
            self.statusBar().showMessage("Toolbars restored.")

    def _on_present(self) -> None:
        if self._doc is None or len(self._doc) == 0:
            return
        import os

        win = PresentationWindow(self._doc, start_page=self._page_index)
        win.closedOnPage.connect(self._scroll_to_page)
        self._presentation_win = win
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            win.resize(1280, 720)
            win.show()
        else:
            win.showFullScreen()

    # ------------------------------------------------------------ Undo / Redo
    def _snapshot(self) -> tuple:
        return (
            copy.deepcopy(self._overlays_by_page),
            copy.deepcopy(self._markups_by_page),
            copy.deepcopy(self._shapes_by_page),
            copy.deepcopy(self._comments_by_page),
            copy.deepcopy(self._form_values),
            copy.deepcopy(self._inks_by_page),
            copy.deepcopy(self._images_by_page),
        )

    def _reset_undo_history(self) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._current_snapshot = self._snapshot()
        self._update_controls()

    def _commit_undo_state(self) -> None:
        if self._restoring_snapshot or self._current_snapshot is None:
            return
        snap = self._snapshot()
        if snap == self._current_snapshot:
            return
        self._undo_stack.append(self._current_snapshot)
        if len(self._undo_stack) > 50:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._current_snapshot = snap
        self._update_controls()

    def _restore_snapshot(self, snap: tuple) -> None:
        if self._doc is None:
            return
        self._restoring_snapshot = True
        try:
            self._overlays_by_page = copy.deepcopy(snap[0])
            self._markups_by_page = copy.deepcopy(snap[1])
            self._shapes_by_page = copy.deepcopy(snap[2])
            self._comments_by_page = copy.deepcopy(snap[3])
            self._form_values = copy.deepcopy(snap[4])
            self._inks_by_page = copy.deepcopy(snap[5]) if len(snap) > 5 else {}
            self._images_by_page = copy.deepcopy(snap[6]) if len(snap) > 6 else {}

            dirty_pages: set[int] = set()
            for (p_idx, xref), orig_val in self._initial_form_values.items():
                if not (0 <= p_idx < len(self._doc)):
                    continue
                target_val = self._form_values.get((p_idx, xref), orig_val)
                page = self._doc[p_idx]
                for widget in page.widgets():
                    if int(widget.xref) == xref:
                        if widget.field_value != target_val:
                            set_widget_value(self._doc, widget, target_val)
                            dirty_pages.add(p_idx)
                        break

            for idx, c in enumerate(self._page_canvases):
                c.set_page_overlays(self._overlays_by_page.setdefault(idx, []))
                c.set_page_markups(self._markups_by_page.setdefault(idx, []))
                c.set_page_shapes(self._shapes_by_page.setdefault(idx, []))
                c.set_page_inks(self._inks_by_page.setdefault(idx, []))
                c.set_page_images(self._images_by_page.setdefault(idx, []))
                c.set_page_comments(self._comments_by_page.setdefault(idx, []))
                c.select_item(None)
                if idx in dirty_pages:
                    c.set_form_fields(list_page_form_fields(self._doc[idx], idx))
                    c.refresh_page_render()
                else:
                    c.update()

            self._current_snapshot = self._snapshot()
        finally:
            self._restoring_snapshot = False

        self._refresh_active_page_panel()
        self._refresh_comments_nav()
        self._update_controls()

    def _on_shortcut_undo(self) -> None:
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit):
            if fw.isUndoAvailable():
                fw.undo()
            return
        self._on_undo()

    def _on_shortcut_redo(self) -> None:
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit):
            if fw.isRedoAvailable():
                fw.redo()
            return
        self._on_redo()

    def _on_undo(self) -> None:
        if not self._undo_stack:
            return
        prev_snap = self._undo_stack.pop()
        if self._current_snapshot is not None:
            self._redo_stack.append(self._current_snapshot)
        self._restore_snapshot(prev_snap)
        self.statusBar().showMessage("Undid last edit.")

    def _on_redo(self) -> None:
        if not self._redo_stack:
            return
        next_snap = self._redo_stack.pop()
        if self._current_snapshot is not None:
            self._undo_stack.append(self._current_snapshot)
        self._restore_snapshot(next_snap)
        self.statusBar().showMessage("Redid edit.")

    # ------------------------------------------------------------ Modes & Annotations
    def _on_mode_button_clicked(self, mode: str) -> None:
        if mode != "select" and mode == self._current_mode:
            self._set_canvas_mode("select")
        else:
            self._set_canvas_mode(mode)

    def _color_presets_for(self, kind: str) -> dict[str, tuple[str, tuple[float, float, float]]]:
        if kind == "highlight":
            return HIGHLIGHT_COLORS
        if kind == "underline":
            return UNDERLINE_COLORS
        if kind == "strikeout":
            return STRIKEOUT_COLORS
        if kind == "shape":
            return SHAPE_COLORS
        if kind == "ink":
            return INK_COLORS
        if kind == "comment":
            return COMMENT_COLORS
        return TEXT_COLORS

    def _show_tool_color_popover(self, mode: str) -> None:
        if not hasattr(self, "_color_popover") or not self.isVisible():
            return
        btn = self._mode_buttons.get(mode)
        if btn is None:
            return
        self._popover_target_mode = mode
        self._popover_target_page = -1
        self._popover_target_obj = None
        if mode == "highlight":
            cur_rgb = self._swatch_hl_color.current_rgb()
            op = self._slider_hl_opacity.value() / 100.0
        elif mode == "underline":
            cur_rgb = self._swatch_ul_color.current_rgb()
            op = 1.0
        else:
            cur_rgb = self._swatch_so_color.current_rgb()
            op = 1.0
        gpos = btn.mapToGlobal(QPoint(btn.width() + 6, 0))
        self._color_popover.open_for(
            presets=self._color_presets_for(mode),
            current_rgb=cur_rgb,
            global_pos=gpos,
            dark_mode=self._dark_mode,
            title=mode.capitalize(),
            show_opacity=(mode == "highlight"),
            opacity=op,
        )

    def _on_canvas_element_clicked(
        self, page_idx: int, obj: object, global_pos: QPoint
    ) -> None:
        if obj is None or not hasattr(self, "_color_popover"):
            return
        if isinstance(obj, MarkupAnnotation):
            presets = self._color_presets_for(obj.kind)
            cur_rgb = obj.color_rgb
            show_op = obj.kind == "highlight"
            op = obj.opacity
            show_comment = True
            title = obj.kind.capitalize()
        elif isinstance(obj, TextOverlay):
            presets = TEXT_COLORS
            cur_rgb = obj.color_rgb
            show_op = False
            op = 1.0
            show_comment = False
            title = "Text" if obj.kind == "text" else ("Check" if obj.kind == "check" else "Cross")
        elif isinstance(obj, ShapeAnnotation):
            presets = SHAPE_COLORS
            cur_rgb = obj.color_rgb
            show_op = False
            op = 1.0
            show_comment = False
            title = obj.kind.capitalize()
        elif isinstance(obj, InkAnnotation):
            presets = INK_COLORS
            cur_rgb = obj.color_rgb
            show_op = True
            op = obj.opacity
            show_comment = False
            title = "Ink"
        elif isinstance(obj, CommentAnnotation):
            presets = COMMENT_COLORS
            cur_rgb = obj.color_rgb
            show_op = False
            op = 1.0
            show_comment = False
            title = "Comment"
        else:
            return
        readonly = self._is_item_readonly(obj)
        self._popover_target_mode = None
        self._popover_target_page = page_idx
        self._popover_target_obj = obj
        self._color_popover.open_for(
            presets=presets,
            current_rgb=cur_rgb,
            global_pos=global_pos + QPoint(14, 14),
            dark_mode=self._dark_mode,
            title=title,
            show_opacity=show_op,
            opacity=op,
            show_comment=show_comment and not readonly,
            show_delete=not readonly,
        )

    def _on_popover_color_selected(self, rgb: tuple) -> None:
        rgb_t = (float(rgb[0]), float(rgb[1]), float(rgb[2]))
        if self._popover_target_mode is not None:
            m = self._popover_target_mode
            if m == "highlight":
                self._swatch_hl_color.set_rgb(rgb_t)
            elif m == "underline":
                self._swatch_ul_color.set_rgb(rgb_t)
            elif m == "strikeout":
                self._swatch_so_color.set_rgb(rgb_t)
            self._on_markup_style_changed()
            return
        obj = self._popover_target_obj
        p_idx = self._popover_target_page
        if obj is None or not (0 <= p_idx < len(self._page_canvases)):
            return
        if self._is_item_readonly(obj):
            return
        if hasattr(obj, "color_rgb"):
            obj.color_rgb = rgb_t  # type: ignore[attr-defined]
            if isinstance(obj, MarkupAnnotation):
                if obj.kind == "highlight":
                    self._swatch_hl_color.set_rgb(rgb_t)
                elif obj.kind == "underline":
                    self._swatch_ul_color.set_rgb(rgb_t)
                elif obj.kind == "strikeout":
                    self._swatch_so_color.set_rgb(rgb_t)
            self._page_canvases[p_idx].update()
            self._on_page_items_changed(p_idx)

    def _on_popover_opacity_changed(self, op: float) -> None:
        if self._popover_target_mode == "highlight":
            self._slider_hl_opacity.setValue(max(15, min(85, round(op * 100))))
            return
        obj = self._popover_target_obj
        p_idx = self._popover_target_page
        if obj is None or not (0 <= p_idx < len(self._page_canvases)):
            return
        if isinstance(obj, (MarkupAnnotation, InkAnnotation)):
            obj.opacity = max(0.1, min(1.0, float(op)))
            self._page_canvases[p_idx].update()
            self._on_page_items_changed(p_idx)

    def _on_popover_comment_requested(self) -> None:
        obj = self._popover_target_obj
        p_idx = self._popover_target_page
        if isinstance(obj, MarkupAnnotation) and 0 <= p_idx < len(self._page_canvases):
            self._page_canvases[p_idx]._prompt_edit_markup_comment(obj)

    def _on_popover_delete_requested(self) -> None:
        obj = self._popover_target_obj
        p_idx = self._popover_target_page
        if obj is None or not (0 <= p_idx < len(self._page_canvases)):
            return
        self._page_canvases[p_idx].delete_selected_item()

    def _set_canvas_mode(self, mode: str) -> None:
        self._current_mode = mode
        for k, btn in self._mode_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(k == mode)
            btn.blockSignals(False)
        for c in self._page_canvases:
            c.set_mode(mode)
        self._update_contextual_fill_cards(mode)
        if mode == "sign":
            if hasattr(self, "_color_popover"):
                self._color_popover.hide()
            self._tabs.setTabVisible(self._fill_tab_idx, False)
            self._tabs.setTabVisible(self._sign_tab_idx, True)
            self._tabs.setTabVisible(self._inspector_tab_idx, True)
            self._tabs.tabBar().setVisible(True)
            self._tabs.setCurrentIndex(self._sign_tab_idx)
            self._sign_action_group.setVisible(True)
            self._set_side_panel_open(True)
        elif mode in ("highlight", "underline", "strikeout"):
            # Color-only tools use a compact dropdown popover beside the toolbar button
            self._sign_action_group.setVisible(False)
            self._set_side_panel_open(False)
            self._show_tool_color_popover(mode)
        elif mode in (
            "text",
            "check",
            "cross",
            "shape",
            "ink",
            "image",
            "comment",
        ):
            if hasattr(self, "_color_popover"):
                self._color_popover.hide()
            self._tabs.setTabVisible(self._fill_tab_idx, True)
            self._tabs.setTabVisible(self._sign_tab_idx, False)
            self._tabs.setTabVisible(self._inspector_tab_idx, False)
            self._tabs.tabBar().setVisible(False)
            self._tabs.setCurrentIndex(self._fill_tab_idx)
            self._sign_action_group.setVisible(False)
            self._set_side_panel_open(True)
        else:
            if hasattr(self, "_color_popover"):
                self._color_popover.hide()
            self._sign_action_group.setVisible(False)
            self._set_side_panel_open(False)

        hints = {
            "select": "Select mode: copy text, fill forms, click links/sign boxes, or drag annotations.",
            "text": "Text mode: click any gap on the page to type text.",
            "check": "Check mode: click anywhere to place a checkmark (✓).",
            "cross": "Cross mode: click anywhere to place an X mark (✗).",
            "highlight": "Highlight mode: select text with the mouse (or drag) to highlight in color.",
            "underline": "Underline mode: select text with the mouse (or drag) to underline in color.",
            "strikeout": "Strikeout mode: select text (or drag) to strike through in color.",
            "shape": "Shape mode: drag to draw rectangle, ellipse/circle (hold Shift), or arrow.",
            "ink": "Ink mode: draw freehand pen strokes directly on any page.",
            "image": "Image mode: choose or draw an image, then click or drag on a page to place it.",
            "comment": "Comment mode: click anywhere to place or edit a colored sticky-note comment.",
            "sign": "Sign mode: click a prescribed Sign box or drag on any page to place your signature.",
        }
        self.statusBar().showMessage(hints.get(mode, ""))

    def _all_overlays(self) -> list[TextOverlay]:
        items: list[TextOverlay] = []
        for p_idx in sorted(self._overlays_by_page):
            items.extend(self._overlays_by_page[p_idx])
        return items

    def _all_markups(self) -> list[MarkupAnnotation]:
        items: list[MarkupAnnotation] = []
        for p_idx in sorted(self._markups_by_page):
            items.extend(self._markups_by_page[p_idx])
        return items

    def _all_shapes(self) -> list[ShapeAnnotation]:
        items: list[ShapeAnnotation] = []
        for p_idx in sorted(self._shapes_by_page):
            items.extend(self._shapes_by_page[p_idx])
        return items

    def _all_inks(self) -> list[InkAnnotation]:
        items: list[InkAnnotation] = []
        for p_idx in sorted(self._inks_by_page):
            items.extend(self._inks_by_page[p_idx])
        return items

    def _all_images(self) -> list[ImageAnnotation]:
        items: list[ImageAnnotation] = []
        for p_idx in sorted(self._images_by_page):
            items.extend(self._images_by_page[p_idx])
        return items

    def _all_comments(self) -> list[CommentAnnotation]:
        items: list[CommentAnnotation] = []
        for p_idx in sorted(self._comments_by_page):
            items.extend(self._comments_by_page[p_idx])
        return items

    def _shapes_signature(self) -> list[tuple]:
        return [
            (
                s.page_index,
                s.kind,
                round(float(s.x0_pt), 1),
                round(float(s.y0_pt), 1),
                round(float(s.x1_pt), 1),
                round(float(s.y1_pt), 1),
                tuple(round(float(v), 3) for v in s.color_rgb),
                round(float(s.line_width), 1),
            )
            for s in self._all_shapes()
        ]

    def _inks_signature(self) -> list[tuple]:
        return [
            (
                ik.page_index,
                tuple(
                    tuple((round(float(px), 1), round(float(py), 1)) for px, py in st)
                    for st in ik.strokes
                ),
                tuple(round(float(v), 3) for v in ik.color_rgb),
                round(float(ik.line_width), 1),
                round(float(getattr(ik, "opacity", 1.0)), 2),
            )
            for ik in self._all_inks()
        ]

    def _comments_signature(self) -> list[tuple]:
        return [
            (
                c.page_index,
                round(float(c.x_pt), 1),
                round(float(c.y_pt), 1),
                c.text,
                tuple(round(float(v), 3) for v in c.color_rgb),
                c.author.strip(),
                bool(c.resolved),
                tuple((r.author.strip(), r.text.strip()) for r in c.replies),
            )
            for c in self._all_comments()
        ]

    def _markups_signature(self) -> list[tuple]:
        return [
            (
                m.page_index,
                m.kind,
                round(float(min(m.x0_pt, m.x1_pt)), 1),
                round(float(min(m.y0_pt, m.y1_pt)), 1),
                round(float(max(m.x0_pt, m.x1_pt)), 1),
                round(float(max(m.y0_pt, m.y1_pt)), 1),
                tuple(
                    tuple(round(float(v), 1) for v in r) for r in m.all_rects()
                ),
                m.comment.strip(),
                tuple(round(float(v), 3) for v in m.color_rgb),
                round(float(m.opacity), 2),
                m.author.strip(),
                bool(m.resolved),
                tuple((r.author.strip(), r.text.strip()) for r in m.replies),
            )
            for m in self._all_markups()
        ]

    def _is_item_readonly(self, item_obj: object) -> bool:
        cur_author = self._current_comment_author()
        if isinstance(item_obj, CommentAnnotation):
            return is_external_author(item_obj.author, cur_author)
        if isinstance(item_obj, MarkupAnnotation):
            return bool(
                (item_obj.comment.strip() or item_obj.replies)
                and is_external_author(item_obj.author, cur_author)
            )
        return False

    def _has_pending_edits(self) -> bool:
        return (
            bool(self._form_values)
            or bool(self._page_rotations)
            or self._toc_dirty
            or any(bool(v) for v in self._overlays_by_page.values())
            or self._markups_signature() != self._initial_markups_sig
            or self._shapes_signature() != self._initial_shapes_sig
            or self._inks_signature() != self._initial_inks_sig
            or any(bool(v) for v in self._images_by_page.values())
            or self._comments_signature() != self._initial_comments_sig
        )

    def _refresh_active_page_panel(self) -> None:
        if self._doc is None or not (0 <= self._page_index < len(self._doc)):
            self._lbl_form_fields.setText("Open a PDF to fill forms or annotate.")
            self._btn_clear_overlays.setEnabled(False)
            self._btn_del_overlay.setEnabled(False)
            self._btn_reset_page_forms.setVisible(False)
            return
        fields = list_page_form_fields(self._doc[self._page_index], self._page_index)
        sig_fields = list_page_sig_fields(self._doc[self._page_index], self._page_index)
        ov_count = (
            len(self._overlays_by_page.get(self._page_index, []))
            + len(self._markups_by_page.get(self._page_index, []))
            + len(self._shapes_by_page.get(self._page_index, []))
            + len(self._inks_by_page.get(self._page_index, []))
            + len(self._images_by_page.get(self._page_index, []))
            + len(self._comments_by_page.get(self._page_index, []))
        )
        field_text = f"{len(fields)} fillable field(s)" if fields else "no form fields"
        sig_text = f" · {len(sig_fields)} sign box(es)" if sig_fields else ""
        self._lbl_form_fields.setText(
            f"Page {self._page_index + 1}: {field_text}{sig_text} · {ov_count} added."
        )
        cur_author = self._current_comment_author()
        clearable_count = (
            len(self._overlays_by_page.get(self._page_index, []))
            + len(self._shapes_by_page.get(self._page_index, []))
            + len(self._inks_by_page.get(self._page_index, []))
            + len(self._images_by_page.get(self._page_index, []))
            + sum(
                1
                for m in self._markups_by_page.get(self._page_index, [])
                if not ((m.comment.strip() or m.replies) and is_external_author(m.author, cur_author))
            )
            + sum(
                1
                for cm in self._comments_by_page.get(self._page_index, [])
                if not is_external_author(cm.author, cur_author)
            )
        )
        self._btn_clear_overlays.setEnabled(clearable_count > 0)
        sel_obj = None
        if 0 <= self._page_index < len(self._page_canvases):
            c = self._page_canvases[self._page_index]
            if c._selected_item_id is not None:
                sel_obj = (
                    c._find_overlay(c._selected_item_id)
                    or c._find_markup(c._selected_item_id)
                    or c._find_shape(c._selected_item_id)
                    or c._find_ink(c._selected_item_id)
                    or c._find_image(c._selected_item_id)
                    or c._find_comment(c._selected_item_id)
                )
        self._btn_del_overlay.setEnabled(
            sel_obj is not None and not self._is_item_readonly(sel_obj)
        )
        self._btn_reset_page_forms.setVisible(bool(fields))
        has_dirty_form = any(
            (self._page_index, fld.xref) in self._form_values for fld in fields
        )
        self._btn_reset_page_forms.setEnabled(has_dirty_form)

    def _on_text_style_changed(self) -> None:
        font_key = str(self._combo_text_font.currentData() or "sans")
        size_pt = float(self._parse_int_combo(self._combo_text_size, 11, 6, 72))
        color_rgb = self._swatch_text_color.current_rgb()
        fam = qt_font_family(font_key)
        ital = font_key in ("calligraphy", "calligraphy_brush", "calligraphy_baroque")
        self._swatch_text_color.set_preview_font(fam, italic=ital)
        for idx, c in enumerate(self._page_canvases):
            c.set_text_style(
                font_key,
                size_pt,
                color_rgb,
                apply_to_selected=(idx == self._page_index),
            )

    def _on_mark_style_changed(self) -> None:
        size_pt = float(self._parse_int_combo(self._combo_mark_size, 14, 8, 72))
        color_rgb = self._swatch_mark_color.current_rgb()
        for idx, c in enumerate(self._page_canvases):
            c.set_mark_style(
                size_pt, color_rgb, apply_to_selected=(idx == self._page_index)
            )

    def _on_markup_style_changed(self) -> None:
        hl_rgb = self._swatch_hl_color.current_rgb()
        ul_rgb = self._swatch_ul_color.current_rgb()
        so_rgb = self._swatch_so_color.current_rgb()
        for idx, c in enumerate(self._page_canvases):
            c.set_markup_colors(
                hl_rgb,
                ul_rgb,
                apply_to_selected=(idx == self._page_index),
                strikeout_rgb=so_rgb,
            )
        self._refresh_comments_nav()

    def _on_highlight_opacity_changed(self, value: int) -> None:
        pct = max(15, min(85, int(value)))
        op = pct / 100.0
        self._lbl_hl_opacity.setText(f"{pct}%")
        self._swatch_hl_color.set_preview_opacity(op)
        for idx, c in enumerate(self._page_canvases):
            c.set_highlight_opacity(
                op, apply_to_selected=(idx == self._page_index)
            )

    def _on_shape_style_changed(self) -> None:
        kind = str(self._combo_shape_kind.currentData() or "rect")
        width = float(self._parse_int_combo(self._combo_shape_width, 2, 1, 12))
        color_rgb = self._swatch_shape_color.current_rgb()
        self._swatch_shape_color.set_preview_variant(kind)
        self._swatch_shape_color.set_preview_stroke_width(width)
        for idx, c in enumerate(self._page_canvases):
            c.set_shape_style(
                kind, color_rgb, width, apply_to_selected=(idx == self._page_index)
            )

    def _on_ink_style_changed(self) -> None:
        width = float(self._parse_int_combo(self._combo_ink_width, 2, 1, 14))
        color_rgb = self._swatch_ink_color.current_rgb()
        self._swatch_ink_color.set_preview_stroke_width(width)
        for idx, c in enumerate(self._page_canvases):
            c.set_ink_style(
                color_rgb, width, apply_to_selected=(idx == self._page_index)
            )

    def _on_ink_opacity_changed(self, value: int) -> None:
        pct = max(15, min(100, int(value)))
        op = pct / 100.0
        self._lbl_ink_opacity.setText(f"{pct}%")
        self._swatch_ink_color.set_preview_opacity(op)
        for idx, c in enumerate(self._page_canvases):
            c.set_ink_opacity(
                op, apply_to_selected=(idx == self._page_index)
            )

    def _set_pending_insert_image_bytes(self, raw_bytes: bytes, label: str, path: str = "") -> None:
        qimg = QImage.fromData(raw_bytes)
        if qimg.isNull() or qimg.height() <= 0:
            QMessageBox.warning(self, "Image Error", "Could not decode image file.")
            return
        aspect = float(qimg.width()) / float(qimg.height())
        self._pending_image_path = path
        self._pending_image_bytes = raw_bytes
        self._pending_image_aspect = aspect
        self._lbl_insert_image.setText(
            f"Ready: {label}\n"
            "Click or drag to place. Drag corners (proportional; Shift = free) or edges (H/V)."
        )
        for c in self._page_canvases:
            c.set_pending_image(path, raw_bytes, aspect)
        self._set_canvas_mode("image")

    def _on_pick_insert_image(self) -> None:
        start_dir = self._settings.last_dir or ""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Image to Insert",
            start_dir,
            "Images (*.png *.jpg *.jpeg *.webp *.bmp);;All Files (*)",
        )
        if not path:
            return
        try:
            raw = Path(path).read_bytes()
        except Exception as exc:
            QMessageBox.warning(self, "Image Error", str(exc))
            return
        self._set_pending_insert_image_bytes(raw, Path(path).name, path=path)

    def _on_draw_insert_image(self) -> None:
        dlg = SignaturePadDialog(dark_mode=self._dark_mode, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            raw = dlg.png_bytes()
            if raw:
                self._set_pending_insert_image_bytes(raw, "Drawn signature")

    def _on_comment_style_changed(self) -> None:
        color_rgb = self._swatch_comment_color.current_rgb()
        for idx, c in enumerate(self._page_canvases):
            c.set_comment_color(
                color_rgb, apply_to_selected=(idx == self._page_index)
            )
        self._refresh_comments_nav()

    def _on_page_items_changed(self, page_idx: int) -> None:
        self._commit_undo_state()
        if page_idx == self._page_index:
            self._refresh_active_page_panel()
        self._refresh_comments_nav()

    def _on_comment_selected_markup(self) -> None:
        if not (0 <= self._page_index < len(self._page_canvases)):
            return
        c = self._page_canvases[self._page_index]
        mk = c._find_markup(c._selected_item_id) if c._selected_item_id else None
        if mk is not None:
            c.edit_markup_comment_by_id(mk.id)

    def _sync_markup_comment_button(self, obj: object = None) -> None:
        if not hasattr(self, "_btn_markup_comment"):
            return
        if isinstance(obj, MarkupAnnotation):
            self._btn_markup_comment.setEnabled(True)
            if self._is_item_readonly(obj):
                self._btn_markup_comment.setText("Reply to Selected...")
            elif obj.comment.strip() or obj.replies:
                self._btn_markup_comment.setText("Edit Comment on Selected...")
            else:
                self._btn_markup_comment.setText("Add Comment to Selected...")
        else:
            self._btn_markup_comment.setEnabled(False)
            self._btn_markup_comment.setText("Add Comment to Selected...")

    def _on_item_properties_requested(self, page_idx: int, item_obj: object) -> None:
        """Open and sync the contextual tool/style panel for a clicked/double-clicked item."""
        if item_obj is None:
            return
        if 0 <= page_idx < len(self._page_canvases):
            self._page_index = page_idx

        if isinstance(item_obj, TextOverlay):
            if item_obj.kind == "text":
                self._combo_text_font.blockSignals(True)
                self._select_combo_data(self._combo_text_font, item_obj.font_family)
                self._combo_text_font.blockSignals(False)
                self._combo_text_size.blockSignals(True)
                self._combo_text_size.setCurrentText(str(round(item_obj.font_size)))
                self._combo_text_size.blockSignals(False)
                self._swatch_text_color.set_rgb(item_obj.color_rgb, emit_signal=False)
                self._on_text_style_changed()
            else:
                self._combo_mark_size.blockSignals(True)
                self._combo_mark_size.setCurrentText(str(round(item_obj.font_size)))
                self._combo_mark_size.blockSignals(False)
                self._swatch_mark_color.set_rgb(item_obj.color_rgb, emit_signal=False)
                self._on_mark_style_changed()
        elif isinstance(item_obj, MarkupAnnotation):
            if item_obj.kind == "highlight":
                self._swatch_hl_color.set_rgb(item_obj.color_rgb, emit_signal=False)
                pct = max(15, min(85, round(float(item_obj.opacity) * 100)))
                self._slider_hl_opacity.blockSignals(True)
                self._slider_hl_opacity.setValue(pct)
                self._slider_hl_opacity.blockSignals(False)
                self._lbl_hl_opacity.setText(f"{pct}%")
                self._swatch_hl_color.set_preview_opacity(pct / 100.0)
            elif item_obj.kind == "strikeout":
                self._swatch_so_color.set_rgb(item_obj.color_rgb, emit_signal=False)
            else:
                self._swatch_ul_color.set_rgb(item_obj.color_rgb, emit_signal=False)
        elif isinstance(item_obj, ShapeAnnotation):
            self._combo_shape_kind.blockSignals(True)
            self._select_combo_data(self._combo_shape_kind, item_obj.kind)
            self._combo_shape_kind.blockSignals(False)
            self._combo_shape_width.blockSignals(True)
            self._combo_shape_width.setCurrentText(str(round(item_obj.line_width)))
            self._combo_shape_width.blockSignals(False)
            self._swatch_shape_color.set_rgb(item_obj.color_rgb, emit_signal=False)
            self._swatch_shape_color.set_preview_variant(item_obj.kind)
            self._swatch_shape_color.set_preview_stroke_width(item_obj.line_width)
        elif isinstance(item_obj, InkAnnotation):
            self._combo_ink_width.blockSignals(True)
            self._combo_ink_width.setCurrentText(str(round(item_obj.line_width)))
            self._combo_ink_width.blockSignals(False)
            self._swatch_ink_color.set_rgb(item_obj.color_rgb, emit_signal=False)
            self._swatch_ink_color.set_preview_stroke_width(item_obj.line_width)
            pct = max(15, min(100, round(float(getattr(item_obj, "opacity", 1.0)) * 100)))
            self._slider_ink_opacity.blockSignals(True)
            self._slider_ink_opacity.setValue(pct)
            self._slider_ink_opacity.blockSignals(False)
            self._lbl_ink_opacity.setText(f"{pct}%")
            self._swatch_ink_color.set_preview_opacity(pct / 100.0)
        elif isinstance(item_obj, CommentAnnotation):
            self._swatch_comment_color.set_rgb(item_obj.color_rgb, emit_signal=False)

        self._tabs.setCurrentIndex(self._fill_tab_idx)
        self._tabs.tabBar().setVisible(False)
        self._sign_action_group.setVisible(False)
        self._update_contextual_fill_cards("select", selected_obj=item_obj)
        self._sync_markup_comment_button(item_obj)
        self._set_side_panel_open(True)

    def _on_overlay_selection_changed(self, page_idx: int, item_obj: object) -> None:
        if page_idx != self._page_index:
            return
        self._btn_del_overlay.setEnabled(
            item_obj is not None and not self._is_item_readonly(item_obj)
        )
        self._sync_markup_comment_button(item_obj)
        is_comment_entry = isinstance(item_obj, CommentAnnotation) or (
            isinstance(item_obj, MarkupAnnotation)
            and bool(item_obj.comment.strip() or item_obj.replies)
        )
        if self._current_mode == "select":
            if is_comment_entry:
                item_id = item_obj.id  # type: ignore[union-attr]
                self._set_comments_panel_open(True)
                for row in range(self._comments_list.count()):
                    it = self._comments_list.item(row)
                    data = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
                    if (
                        isinstance(data, tuple)
                        and len(data) == 3
                        and int(data[1]) == page_idx
                        and str(data[2]) == item_id
                    ):
                        self._comments_list.blockSignals(True)
                        self._comments_list.setCurrentRow(row)
                        self._comments_list.blockSignals(False)
                        break
            elif item_obj is None and self._comments_panel_open:
                self._set_comments_panel_open(False)
            if not isinstance(item_obj, CommentAnnotation):
                self._update_contextual_fill_cards("select", selected_obj=item_obj)

    def _on_delete_selected_overlay(self) -> None:
        if 0 <= self._page_index < len(self._page_canvases):
            self._page_canvases[self._page_index].delete_selected_item()

    def _on_clear_page_overlays(self) -> None:
        if not (0 <= self._page_index < len(self._page_canvases)):
            return
        cur_author = self._current_comment_author()
        self._overlays_by_page.get(self._page_index, []).clear()
        mk_list = self._markups_by_page.get(self._page_index, [])
        mk_list[:] = [
            m
            for m in mk_list
            if (m.comment.strip() or m.replies) and is_external_author(m.author, cur_author)
        ]
        self._shapes_by_page.get(self._page_index, []).clear()
        self._inks_by_page.get(self._page_index, []).clear()
        self._images_by_page.get(self._page_index, []).clear()
        cm_list = self._comments_by_page.get(self._page_index, [])
        cm_list[:] = [
            cm for cm in cm_list if is_external_author(cm.author, cur_author)
        ]
        c = self._page_canvases[self._page_index]
        c.select_item(None)
        c.update()
        self._commit_undo_state()
        self._refresh_active_page_panel()
        self._refresh_comments_nav()

    def _on_form_field_changed(self, page_idx: int, xref: int, new_value: object) -> None:
        if self._doc is None or not (0 <= page_idx < len(self._doc)):
            return
        self._form_values[(page_idx, xref)] = new_value
        page = self._doc[page_idx]
        for widget in page.widgets():
            if int(widget.xref) == xref:
                set_widget_value(self._doc, widget, new_value)
                break
        c = self._page_canvases[page_idx]
        c.set_form_fields(list_page_form_fields(page, page_idx))
        c.refresh_page_render()
        self._commit_undo_state()
        if page_idx == self._page_index:
            self._refresh_active_page_panel()
        self.statusBar().showMessage("Updated form field.")

    def _on_reset_page_forms(self) -> None:
        if self._doc is None or not (0 <= self._page_index < len(self._doc)):
            return
        page_idx = self._page_index
        page = self._doc[page_idx]
        changed = False
        for widget in page.widgets():
            if int(widget.field_type) in (
                pymupdf.PDF_WIDGET_TYPE_SIGNATURE,
                pymupdf.PDF_WIDGET_TYPE_BUTTON,
            ):
                continue
            xref = int(widget.xref)
            orig_val = self._initial_form_values.get((page_idx, xref), "")
            if (page_idx, xref) in self._form_values or widget.field_value != orig_val:
                set_widget_value(self._doc, widget, orig_val)
                changed = True
            self._form_values.pop((page_idx, xref), None)

        if changed:
            c = self._page_canvases[page_idx]
            c.set_form_fields(list_page_form_fields(page, page_idx))
            c.refresh_page_render()
            self._commit_undo_state()
        self._refresh_active_page_panel()
        self.statusBar().showMessage(
            f"Reset fillable form fields on page {page_idx + 1}."
        )

    def _on_form_tab_requested(self, page_idx: int, direction: int) -> None:
        if not self._page_canvases:
            return
        total = len(self._page_canvases)
        step = 1 if direction > 0 else -1
        target_idx = page_idx + step
        while 0 <= target_idx < total:
            target_canvas = self._page_canvases[target_idx]
            target_canvas.ensure_rendered()
            if target_canvas.open_text_form_field_at(0 if step > 0 else -1):
                self._scroll_to_page(target_idx)
                return
            target_idx += step

    def _on_page_activated(self, page_idx: int) -> None:
        if page_idx != self._page_index and 0 <= page_idx < len(self._page_canvases):
            self._page_index = page_idx
            self._update_controls()
            self._refresh_active_page_panel()
            self._sync_thumb_selection()

    def _update_window_title(self) -> None:
        if self._pdf_path:
            star = "*" if self._has_pending_edits() else ""
            name = Path(self._pdf_path).name
            self.setWindowTitle(f"{star}{name} — {APP_DISPLAY_NAME}")
            if 0 <= self._active_tab_idx < self._doc_tab_bar.count():
                self._doc_tab_bar.setTabText(self._active_tab_idx, f"{star}{name}")
        else:
            self.setWindowTitle(APP_DISPLAY_NAME)

    def _save_to_path(self, target_path: str) -> bool:
        if self._doc is None or self._pdf_path is None:
            return False
        for c in self._page_canvases:
            c.commit_active_editors()
        prev_scroll = self._scroll.verticalScrollBar().value()
        prev_page = self._page_index
        prev_comments_open = self._comments_panel_open

        if self._view_rotation:
            saved_rot = self._view_rotation
            self._on_rotate_view(0, absolute=True)
        else:
            saved_rot = 0
        target = Path(target_path)
        tmp_fd, tmp_name = tempfile.mkstemp(
            prefix=".pdf_signer_save_", suffix=".pdf", dir=str(target.parent)
        )
        os.close(tmp_fd)
        try:
            saved_incr = apply_form_and_overlays_to_pdf(
                input_pdf_path=self._pdf_path,
                output_pdf_path=tmp_name,
                form_values=self._form_values,
                overlays=self._all_overlays(),
                markups=self._all_markups(),
                shapes=self._all_shapes(),
                comments=self._all_comments(),
                page_rotations=self._page_rotations,
                replace_comment_xrefs=self._initial_comment_xrefs,
                replace_markup_xrefs=self._initial_markup_xrefs,
                inks=self._all_inks(),
                images=self._all_images(),
                replace_shape_xrefs=self._initial_shape_xrefs,
                replace_ink_xrefs=self._initial_ink_xrefs,
                password=self._pdf_password,
                toc_entries=(self._doc.get_toc(simple=False) if self._toc_dirty else None),
            )
            if os.path.abspath(target_path) == os.path.abspath(self._pdf_path):
                self._doc.close()
                self._doc = None
                if 0 <= self._active_tab_idx < len(self._doc_tabs):
                    self._doc_tabs[self._active_tab_idx].doc = None
            os.replace(tmp_name, target_path)
        except Exception as exc:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass
            if saved_rot:
                self._on_rotate_view(saved_rot, absolute=True)
            QMessageBox.critical(
                self, "Save Failed", f"Could not save PDF:\n{exc}"
            )
            return False

        saved_pw = self._pdf_password
        self.open_pdf(target_path, replace_current=True, password=saved_pw)
        if saved_rot:
            self._on_rotate_view(saved_rot, absolute=True)
        if 0 <= prev_page < len(self._page_canvases):
            self._page_index = prev_page
            self._scroll.verticalScrollBar().setValue(prev_scroll)
            self._sync_thumb_selection()
            self._update_controls()
        if prev_comments_open:
            self._set_comments_panel_open(True)
        incr_note = " (incremental — existing signatures preserved)" if saved_incr else ""
        self.statusBar().showMessage(f"Saved PDF: {target_path}{incr_note}")
        return True

    def _on_save_pdf(self) -> None:
        if self._doc is None or self._pdf_path is None:
            return
        if not os.access(self._pdf_path, os.W_OK):
            self._on_save_as_pdf()
            return
        self._save_to_path(self._pdf_path)

    def _on_save_as_pdf(self) -> None:
        if self._doc is None or self._pdf_path is None:
            return
        src = Path(self._pdf_path)
        suggested = str(src.with_name(f"{src.stem}_edited.pdf"))
        out_path, _ = QFileDialog.getSaveFileName(
            self, "Save PDF As", suggested, "PDF Files (*.pdf)"
        )
        if not out_path:
            return
        if not out_path.lower().endswith(".pdf"):
            out_path += ".pdf"
        self._save_to_path(out_path)

    def _on_save_filled_pdf(self) -> None:
        self._on_save_as_pdf()

    # ------------------------------------------------------------ Document Tabs & Scroll
    def _make_scroll_area(self) -> tuple[PdfScrollArea, QWidget, QGridLayout]:
        scroll = PdfScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll.setStyleSheet(
            "QScrollArea { background: #0d0d0f; border: none; }"
            if self._dark_mode
            else "QScrollArea { background: #e5e7eb; border: none; }"
        )
        scroll.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        scroll.zoomRequested.connect(self._adjust_zoom)

        container = QWidget()
        container.setObjectName("PagesContainer")
        container.setStyleSheet("QWidget#PagesContainer { background: transparent; }")
        layout = QGridLayout(container)
        layout.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(16)
        layout.setVerticalSpacing(14)
        scroll.setWidget(container)
        return scroll, container, layout

    def _relayout_pages_grid(
        self, layout: QGridLayout, canvases: list[PdfPageCanvas]
    ) -> None:
        while layout.count():
            layout.takeAt(0)
        cols = 2 if (self._two_page_view and len(canvases) > 1) else 1
        for idx, c in enumerate(canvases):
            row = idx // cols
            col = idx % cols
            layout.addWidget(c, row, col, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)

    def _save_active_tab_state(self) -> None:
        if not (0 <= self._active_tab_idx < len(self._doc_tabs)):
            return
        tab = self._doc_tabs[self._active_tab_idx]
        tab.doc = self._doc
        tab.page_index = self._page_index
        tab.sig_page_index = self._sig_page_index
        tab.sig_field_name = self._sig_field_name
        tab.zoom = self._zoom
        tab.view_rotation = self._view_rotation
        tab.undo_stack = list(self._undo_stack)
        tab.redo_stack = list(self._redo_stack)
        tab.current_snapshot = self._current_snapshot
        tab.comments_panel_open = self._comments_panel_open
        tab.toc_dirty = self._toc_dirty

    def _load_tab_state(self, idx: int) -> None:
        if not (0 <= idx < len(self._doc_tabs)):
            self._reset_to_empty_state()
            return
        self._active_tab_idx = idx
        tab = self._doc_tabs[idx]

        self._doc = tab.doc
        self._pdf_path = tab.pdf_path
        self._pdf_password = tab.pdf_password
        self._scroll = tab.scroll
        self._pages_container = tab.pages_container
        self._pages_layout = tab.pages_layout
        self._page_canvases = tab.page_canvases
        self._page_index = tab.page_index
        self._sig_page_index = tab.sig_page_index
        self._sig_field_name = tab.sig_field_name
        self._zoom = tab.zoom
        self._overlays_by_page = tab.overlays_by_page
        self._markups_by_page = tab.markups_by_page
        self._shapes_by_page = tab.shapes_by_page
        self._inks_by_page = tab.inks_by_page
        self._images_by_page = tab.images_by_page
        self._comments_by_page = tab.comments_by_page
        self._initial_comment_xrefs = tab.initial_comment_xrefs
        self._initial_comments_sig = tab.initial_comments_sig
        self._initial_markup_xrefs = tab.initial_markup_xrefs
        self._initial_markups_sig = tab.initial_markups_sig
        self._initial_shape_xrefs = tab.initial_shape_xrefs
        self._initial_shapes_sig = tab.initial_shapes_sig
        self._initial_ink_xrefs = tab.initial_ink_xrefs
        self._initial_inks_sig = tab.initial_inks_sig
        self._page_rotations = tab.page_rotations
        self._base_page_rotations = tab.base_page_rotations
        self._view_rotation = tab.view_rotation
        self._toc_dirty = tab.toc_dirty
        self._form_values = tab.form_values
        self._initial_form_values = tab.initial_form_values
        self._undo_stack = list(tab.undo_stack)
        self._redo_stack = list(tab.redo_stack)
        self._current_snapshot = tab.current_snapshot
        self._relayout_pages_grid(self._pages_layout, self._page_canvases)

        self._search_matches.clear()
        self._search_idx = -1
        self._search_bar.setVisible(False)
        for c in self._page_canvases:
            c.set_search_highlights([])

        self._doc_tab_bar_wrap.setVisible(True)
        self._doc_tab_bar.blockSignals(True)
        self._doc_tab_bar.setCurrentIndex(idx)
        self._doc_tab_bar.blockSignals(False)
        self._doc_stack.setCurrentWidget(tab.scroll)

        self._set_canvas_mode(self._current_mode)
        self._sync_markup_comment_button(None)
        if self._sig_page_index is not None:
            self._on_box_changed(self._sig_page_index, self._active_sig_rect())
        else:
            self._on_box_changed(self._page_index, None)

        self._set_comments_panel_open(tab.comments_panel_open)
        self._update_window_title()
        self._refresh_active_page_panel()
        self._update_controls()
        self._refresh_signature_inspector()
        self._refresh_thumbnails()
        self._sync_thumb_selection()
        self._refresh_toc()
        self._refresh_comments_nav()
        self._act_nav_panel.setEnabled(True)
        self._act_comments_panel.setEnabled(True)
        self._on_scroll_changed()

    def _reset_to_empty_state(self) -> None:
        self._active_tab_idx = -1
        self._doc = None
        self._pdf_path = None
        self._pdf_password = ""
        self._scroll = self._empty_scroll
        self._pages_container = self._empty_container
        self._pages_layout = self._empty_container.layout()  # type: ignore[assignment]
        self._page_canvases = []
        self._page_index = 0
        self._sig_page_index = None
        self._sig_field_name = None
        self._zoom = DEFAULT_BASE_ZOOM
        self._overlays_by_page = {}
        self._markups_by_page = {}
        self._shapes_by_page = {}
        self._inks_by_page = {}
        self._images_by_page = {}
        self._comments_by_page = {}
        self._initial_comment_xrefs = []
        self._initial_comments_sig = []
        self._initial_markup_xrefs = []
        self._initial_markups_sig = []
        self._initial_shape_xrefs = []
        self._initial_shapes_sig = []
        self._initial_ink_xrefs = []
        self._initial_inks_sig = []
        self._page_rotations = {}
        self._base_page_rotations = {}
        self._view_rotation = 0
        self._toc_dirty = False
        self._form_values = {}
        self._initial_form_values = {}
        self._undo_stack = []
        self._redo_stack = []
        self._current_snapshot = None
        self._search_matches.clear()
        self._search_idx = -1
        self._search_bar.setVisible(False)

        self._doc_tab_bar_wrap.setVisible(False)
        if self._empty_canvas is not None:
            self._empty_canvas.show()
        self._doc_stack.setCurrentWidget(self._empty_scroll)

        self._set_comments_panel_open(False)
        self._act_comments_panel.setEnabled(False)
        self._act_nav_panel.blockSignals(True)
        self._act_nav_panel.setChecked(False)
        self._act_nav_panel.setEnabled(False)
        self._act_nav_panel.blockSignals(False)
        self._nav_panel.setVisible(False)
        self._sync_markup_comment_button(None)
        self._on_box_changed(0, None)
        self._update_window_title()
        self._refresh_active_page_panel()
        self._update_controls()
        self._refresh_signature_inspector()
        self._refresh_thumbnails()
        self._refresh_toc()
        self._refresh_comments_nav()

    def _attach_tab_close_button(self, tab_idx: int) -> None:
        close_btn = QPushButton("✕")
        close_btn.setObjectName("DocTabCloseBtn")
        close_btn.setFlat(True)
        close_btn.setFixedSize(18, 18)
        close_btn.setToolTip("Close tab (Ctrl+W)")

        def _close_this_tab() -> None:
            for i in range(self._doc_tab_bar.count()):
                if self._doc_tab_bar.tabButton(i, QTabBar.ButtonPosition.RightSide) is close_btn:
                    self.close_tab(i, confirm=True)
                    return

        close_btn.clicked.connect(_close_this_tab)
        self._doc_tab_bar.setTabButton(
            tab_idx, QTabBar.ButtonPosition.RightSide, close_btn
        )

    def _on_doc_tab_changed(self, idx: int) -> None:
        if idx == self._active_tab_idx:
            return
        if 0 <= self._active_tab_idx < len(self._doc_tabs):
            self._save_active_tab_state()
        if 0 <= idx < len(self._doc_tabs):
            self._load_tab_state(idx)

    def _on_doc_tab_moved(self, from_idx: int, to_idx: int) -> None:
        if not (
            0 <= from_idx < len(self._doc_tabs) and 0 <= to_idx < len(self._doc_tabs)
        ) or from_idx == to_idx:
            return
        tab = self._doc_tabs.pop(from_idx)
        self._doc_tabs.insert(to_idx, tab)
        if self._active_tab_idx == from_idx:
            self._active_tab_idx = to_idx
        elif from_idx < self._active_tab_idx <= to_idx:
            self._active_tab_idx -= 1
        elif to_idx <= self._active_tab_idx < from_idx:
            self._active_tab_idx += 1

    def _cycle_doc_tab(self, delta: int) -> None:
        count = len(self._doc_tabs)
        if count <= 1:
            return
        nxt = (self._active_tab_idx + delta) % count
        self._doc_tab_bar.setCurrentIndex(nxt)

    def close_tab(self, idx: int, confirm: bool = True) -> bool:
        """Close an open PDF tab cleanly, prompting if unsaved edits exist."""
        if not (0 <= idx < len(self._doc_tabs)):
            return False
        if idx == self._active_tab_idx:
            self._save_active_tab_state()
        tab = self._doc_tabs[idx]

        prev_active = self._active_tab_idx
        if idx != prev_active:
            self._load_tab_state(idx)
        dirty = self._has_pending_edits()
        if confirm and dirty:
            name = Path(tab.pdf_path).name
            reply = QMessageBox.question(
                self,
                "Unsaved Changes",
                f"Save changes to '{name}' before closing this tab?",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if reply == QMessageBox.StandardButton.Cancel:
                if prev_active != idx and 0 <= prev_active < len(self._doc_tabs):
                    self._load_tab_state(prev_active)
                return False
            if reply == QMessageBox.StandardButton.Save:
                if not self._save_to_path(tab.pdf_path):
                    return False
                tab = self._doc_tabs[idx]

        # Re-read tab reference in case Save replaced it
        for c in tab.page_canvases:
            tab.pages_layout.removeWidget(c)
            c.deleteLater()
        tab.page_canvases.clear()
        if tab.doc is not None:
            try:
                tab.doc.close()
            except Exception:
                pass
            tab.doc = None
        self._doc_stack.removeWidget(tab.scroll)
        tab.scroll.deleteLater()

        self._doc_tabs.pop(idx)
        self._doc_tab_bar.blockSignals(True)
        self._doc_tab_bar.removeTab(idx)
        self._doc_tab_bar.blockSignals(False)

        if not self._doc_tabs:
            self._reset_to_empty_state()
            return True

        if idx == prev_active or idx == self._active_tab_idx:
            new_idx = min(idx, len(self._doc_tabs) - 1)
            self._load_tab_state(new_idx)
        else:
            if idx < prev_active:
                prev_active -= 1
            self._load_tab_state(min(prev_active, len(self._doc_tabs) - 1))
        return True

    def open_pdf(
        self, path: str, replace_current: bool = False, password: str = ""
    ) -> None:
        """Open a PDF file in a new document tab (or focus it if already open)."""
        abs_target = os.path.abspath(path)
        if not replace_current:
            for existing_idx, existing_tab in enumerate(self._doc_tabs):
                if os.path.abspath(existing_tab.pdf_path) == abs_target:
                    if existing_idx != self._active_tab_idx:
                        self._save_active_tab_state()
                        self._load_tab_state(existing_idx)
                    self.statusBar().showMessage(
                        f"Switched to open tab: {Path(path).name}"
                    )
                    return

        resolved_pw = password
        try:
            doc = pymupdf.open(path)
            if doc.needs_pass:
                authed = bool(resolved_pw and doc.authenticate(resolved_pw))
                retry_msg = ""
                while not authed:
                    dlg_pw = PdfPasswordDialog(
                        Path(path).name,
                        retry_message=retry_msg,
                        dark_mode=self._dark_mode,
                        parent=self,
                    )
                    if dlg_pw.exec() != QDialog.DialogCode.Accepted:
                        doc.close()
                        return
                    resolved_pw = dlg_pw.password()
                    if doc.authenticate(resolved_pw):
                        authed = True
                    else:
                        retry_msg = "Incorrect password. Please try again."
            if len(doc) == 0:
                doc.close()
                raise ValueError("The selected PDF has no pages.")
        except Exception as exc:
            QMessageBox.critical(self, "Failed to Open PDF", str(exc))
            return

        if not replace_current and 0 <= self._active_tab_idx < len(self._doc_tabs):
            self._save_active_tab_state()

        self._settings.last_dir = str(Path(path).parent)
        push_recent_file(self._settings, path)
        self._save_current_settings()
        self._rebuild_recent_menu()

        scroll, container, layout = self._make_scroll_area()
        overlays_by_page: dict[int, list[TextOverlay]] = {}
        markups_by_page: dict[int, list[MarkupAnnotation]] = {}
        shapes_by_page: dict[int, list[ShapeAnnotation]] = {}
        inks_by_page: dict[int, list[InkAnnotation]] = {}
        images_by_page: dict[int, list[ImageAnnotation]] = {}
        comments_by_page: dict[int, list[CommentAnnotation]] = {}
        initial_comment_xrefs: list[tuple[int, int]] = []
        initial_markup_xrefs: list[tuple[int, int]] = []
        initial_shape_xrefs: list[tuple[int, int]] = []
        initial_ink_xrefs: list[tuple[int, int]] = []
        base_page_rotations: dict[int, int] = {}
        initial_form_values: dict[tuple[int, int], object] = {}
        canvases: list[PdfPageCanvas] = []
        tab_zoom = (
            self._doc_tabs[self._active_tab_idx].zoom
            if (replace_current and 0 <= self._active_tab_idx < len(self._doc_tabs))
            else DEFAULT_BASE_ZOOM
        )

        stamp_cfg = self._build_stamp_config()
        current_mode = self._current_mode
        font_key = str(self._combo_text_font.currentData() or "sans")
        size_pt = float(self._parse_int_combo(self._combo_text_size, 11, 6, 72))
        tcol_rgb = self._swatch_text_color.current_rgb()
        mk_size_pt = float(self._parse_int_combo(self._combo_mark_size, 14, 8, 72))
        mk_rgb = self._swatch_mark_color.current_rgb()
        hl_rgb = self._swatch_hl_color.current_rgb()
        ul_rgb = self._swatch_ul_color.current_rgb()
        so_rgb = self._swatch_so_color.current_rgb()
        sh_kind = str(self._combo_shape_kind.currentData() or "rect")
        sh_w = float(self._parse_int_combo(self._combo_shape_width, 2, 1, 12))
        sh_rgb = self._swatch_shape_color.current_rgb()
        ink_w = float(self._parse_int_combo(self._combo_ink_width, 2, 1, 14))
        ink_rgb = self._swatch_ink_color.current_rgb()
        cm_rgb = self._swatch_comment_color.current_rgb()

        for idx in range(len(doc)):
            page = doc[idx]
            base_page_rotations[idx] = int(page.rotation) % 360
            overlays = overlays_by_page.setdefault(idx, [])
            markups = markups_by_page.setdefault(idx, [])
            shapes = shapes_by_page.setdefault(idx, [])
            inks = inks_by_page.setdefault(idx, [])
            images = images_by_page.setdefault(idx, [])
            comments = comments_by_page.setdefault(idx, [])
            existing_cm = list_page_comments(page, idx)
            comments.extend(existing_cm)
            for cm in existing_cm:
                if cm.source_xref is not None:
                    initial_comment_xrefs.append((idx, cm.source_xref))
                for rep in cm.replies:
                    if rep.source_xref is not None:
                        initial_comment_xrefs.append((idx, rep.source_xref))
            existing_mk = list_page_markup_comments(page, idx)
            markups.extend(existing_mk)
            hidden_mk_xrefs: set[int] = set()
            for mk in existing_mk:
                if mk.source_xref is not None:
                    initial_markup_xrefs.append((idx, mk.source_xref))
                    hidden_mk_xrefs.add(mk.source_xref)
                for rep in mk.replies:
                    if rep.source_xref is not None:
                        initial_comment_xrefs.append((idx, rep.source_xref))
            existing_sh = list_page_shapes(page, idx)
            shapes.extend(existing_sh)
            hidden_sh_xrefs: set[int] = set()
            for sh in existing_sh:
                if sh.source_xref is not None:
                    initial_shape_xrefs.append((idx, sh.source_xref))
                    hidden_sh_xrefs.add(sh.source_xref)
            existing_ik = list_page_inks(page, idx)
            inks.extend(existing_ik)
            hidden_ik_xrefs: set[int] = set()
            for ik in existing_ik:
                if ik.source_xref is not None:
                    initial_ink_xrefs.append((idx, ik.source_xref))
                    hidden_ik_xrefs.add(ik.source_xref)
            # Hide loaded interactive comments, markups, shapes & inks in viewing copy
            for annot in page.annots() or ():
                atype = int(annot.type[0])
                ax = int(annot.xref)
                if (
                    atype == pymupdf.PDF_ANNOT_TEXT
                    or (
                        atype in (
                            pymupdf.PDF_ANNOT_HIGHLIGHT,
                            pymupdf.PDF_ANNOT_UNDERLINE,
                            pymupdf.PDF_ANNOT_STRIKE_OUT,
                        )
                        and ax in hidden_mk_xrefs
                    )
                    or (
                        atype in (
                            pymupdf.PDF_ANNOT_SQUARE,
                            pymupdf.PDF_ANNOT_CIRCLE,
                            pymupdf.PDF_ANNOT_LINE,
                        )
                        and ax in hidden_sh_xrefs
                    )
                    or (atype == pymupdf.PDF_ANNOT_INK and ax in hidden_ik_xrefs)
                ):
                    annot.set_flags(annot.flags | pymupdf.PDF_ANNOT_IS_HIDDEN)

            c = PdfPageCanvas(container)
            c.set_zoom(tab_zoom, render_now=False)
            c.set_page(page, clear_box=True, page_index=idx, render_now=(idx < 2))
            c.set_mode(current_mode)
            c.set_dark_mode(self._dark_mode)
            c.set_stamp_config(stamp_cfg)
            c.set_text_style(font_key, size_pt, tcol_rgb, apply_to_selected=False)
            c.set_mark_style(mk_size_pt, mk_rgb, apply_to_selected=False)
            c.set_markup_colors(hl_rgb, ul_rgb, apply_to_selected=False, strikeout_rgb=so_rgb)
            c.set_highlight_opacity(self._slider_hl_opacity.value() / 100.0, apply_to_selected=False)
            c.set_shape_style(sh_kind, sh_rgb, sh_w, apply_to_selected=False)
            c.set_ink_style(ink_rgb, ink_w, apply_to_selected=False)
            c.set_ink_opacity(self._slider_ink_opacity.value() / 100.0, apply_to_selected=False)
            if self._pending_image_bytes:
                c.set_pending_image(
                    self._pending_image_path,
                    self._pending_image_bytes,
                    self._pending_image_aspect,
                )
            c.set_comment_color(cm_rgb, apply_to_selected=False)
            c.set_comment_author(self._current_comment_author())

            c.set_page_overlays(overlays)
            c.set_page_markups(markups)
            c.set_page_shapes(shapes)
            c.set_page_inks(inks)
            c.set_page_images(images)
            c.set_page_comments(comments)
            fields = list_page_form_fields(page, idx)
            for fld in fields:
                initial_form_values[(idx, fld.xref)] = fld.value
            c.set_form_fields(fields)
            c.set_sig_fields(list_page_sig_fields(page, idx))

            c.rectChanged.connect(lambda r, p=idx: self._on_box_changed(p, r))
            c.prescribedSigClicked.connect(
                lambda sf, p=idx: self._on_prescribed_sig_clicked(p, sf)
            )
            c.overlaysChanged.connect(lambda p=idx: self._on_page_items_changed(p))
            c.markupsChanged.connect(lambda p=idx: self._on_page_items_changed(p))
            c.shapesChanged.connect(lambda p=idx: self._on_page_items_changed(p))
            c.inksChanged.connect(lambda p=idx: self._on_page_items_changed(p))
            c.imagesChanged.connect(lambda p=idx: self._on_page_items_changed(p))
            c.commentsChanged.connect(lambda p=idx: self._on_page_items_changed(p))
            c.selectionChanged.connect(
                lambda obj, p=idx: self._on_overlay_selection_changed(p, obj)
            )
            c.elementClicked.connect(
                lambda obj, gpos, p=idx: self._on_canvas_element_clicked(p, obj, gpos)
            )
            c.itemPropertiesRequested.connect(
                lambda obj, p=idx: self._on_item_properties_requested(p, obj)
            )
            c.formFieldChanged.connect(
                lambda xref, val, p=idx: self._on_form_field_changed(p, xref, val)
            )
            c.formTabRequested.connect(self._on_form_tab_requested)
            c.linkActivated.connect(self._on_link_activated)
            c.activated.connect(self._on_page_activated)

            canvases.append(c)

        self._relayout_pages_grid(layout, canvases)

        new_tab = _DocTabState(
            doc=doc,
            pdf_path=path,
            scroll=scroll,
            pages_container=container,
            pages_layout=layout,
            page_canvases=canvases,
            zoom=tab_zoom,
            pdf_password=resolved_pw,
            overlays_by_page=overlays_by_page,
            markups_by_page=markups_by_page,
            shapes_by_page=shapes_by_page,
            inks_by_page=inks_by_page,
            images_by_page=images_by_page,
            comments_by_page=comments_by_page,
            initial_comment_xrefs=initial_comment_xrefs,
            initial_markup_xrefs=initial_markup_xrefs,
            initial_shape_xrefs=initial_shape_xrefs,
            initial_ink_xrefs=initial_ink_xrefs,
            base_page_rotations=base_page_rotations,
            initial_form_values=initial_form_values,
        )

        self._doc_stack.addWidget(scroll)
        if replace_current and 0 <= self._active_tab_idx < len(self._doc_tabs):
            old_tab = self._doc_tabs[self._active_tab_idx]
            for c in old_tab.page_canvases:
                old_tab.pages_layout.removeWidget(c)
                c.deleteLater()
            old_tab.page_canvases.clear()
            if old_tab.doc is not None:
                try:
                    old_tab.doc.close()
                except Exception:
                    pass
                old_tab.doc = None
            self._doc_stack.removeWidget(old_tab.scroll)
            old_tab.scroll.deleteLater()
            self._doc_tabs[self._active_tab_idx] = new_tab
            target_idx = self._active_tab_idx
            self._doc_tab_bar.setTabText(target_idx, Path(path).name)
            self._doc_tab_bar.setTabToolTip(target_idx, path)
            self._attach_tab_close_button(target_idx)
        else:
            self._doc_tabs.append(new_tab)
            self._doc_tab_bar.blockSignals(True)
            target_idx = self._doc_tab_bar.addTab(Path(path).name)
            self._doc_tab_bar.setTabToolTip(target_idx, path)
            self._attach_tab_close_button(target_idx)
            self._doc_tab_bar.blockSignals(False)

        self._load_tab_state(target_idx)
        self._scroll.verticalScrollBar().setValue(0)
        self._initial_comments_sig = self._comments_signature()
        self._initial_markups_sig = self._markups_signature()
        self._initial_shapes_sig = self._shapes_signature()
        self._initial_inks_sig = self._inks_signature()
        self._doc_tabs[target_idx].initial_comments_sig = list(self._initial_comments_sig)
        self._doc_tabs[target_idx].initial_markups_sig = list(self._initial_markups_sig)
        self._doc_tabs[target_idx].initial_shapes_sig = list(self._initial_shapes_sig)
        self._doc_tabs[target_idx].initial_inks_sig = list(self._initial_inks_sig)
        self._reset_undo_history()
        self._doc_tabs[target_idx].undo_stack = []
        self._doc_tabs[target_idx].redo_stack = []
        self._doc_tabs[target_idx].current_snapshot = self._current_snapshot
        self._update_window_title()
        self._act_nav_panel.blockSignals(True)
        self._act_nav_panel.setChecked(True)
        self._act_nav_panel.blockSignals(False)
        if not self._act_reader.isChecked():
            self._nav_panel.setVisible(True)
            scale_key = str(self._combo_ui_scale.currentData() or "compact")
            self._apply_splitter_sizes(UI_SCALES[scale_key][1])

    def _rebuild_recent_menu(self) -> None:
        self._recent_menu.clear()
        hdr = self._recent_menu.addAction("Recent Files...")
        hdr.setEnabled(False)
        self._recent_menu.addSeparator()

        existing = [p for p in self._settings.recent_files if Path(p).is_file()]
        if not existing:
            empty_act = self._recent_menu.addAction("No recent files")
            empty_act.setEnabled(False)
            return
        for p in existing[:10]:
            label = f"{Path(p).name}  ({Path(p).parent})"
            act = self._recent_menu.addAction(label)
            act.setToolTip(p)
            act.triggered.connect(lambda _chk=False, fp=p: self.open_pdf(fp))

        self._recent_menu.addSeparator()
        hist_act = self._recent_menu.addAction(f"Full History... ({len(existing)})")
        hist_act.triggered.connect(self._on_show_recent_history)

    def _build_recent_history_dialog(
        self,
    ) -> tuple[QDialog, QListWidget, QLineEdit]:
        dlg = QDialog(self)
        dlg.setWindowTitle("Recent Files History")
        dlg.resize(580, 440)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        search_edit = QLineEdit(dlg)
        search_edit.setPlaceholderText("Filter history by filename or folder...")
        lay.addWidget(search_edit)

        list_w = QListWidget(dlg)
        existing = [p for p in self._settings.recent_files if Path(p).is_file()]

        def _populate(query: str = "") -> None:
            list_w.clear()
            q = query.strip().lower()
            for p in existing[:100]:
                if q and q not in p.lower():
                    continue
                it = QListWidgetItem(f"{Path(p).name}  —  {Path(p).parent}")
                it.setData(Qt.ItemDataRole.UserRole, p)
                it.setToolTip(p)
                list_w.addItem(it)

        _populate()
        search_edit.textChanged.connect(_populate)
        lay.addWidget(list_w, stretch=1)

        btn_row = QHBoxLayout()
        btn_clear = QPushButton("Clear History", dlg)
        btn_open = QPushButton("Open Selected", dlg)
        btn_close = QPushButton("Close", dlg)
        btn_row.addWidget(btn_clear)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_open)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

        def _open_selected() -> None:
            it = list_w.currentItem()
            if it is None:
                return
            fp = str(it.data(Qt.ItemDataRole.UserRole) or "")
            if fp and Path(fp).is_file():
                dlg.accept()
                self.open_pdf(fp)

        def _clear_history() -> None:
            existing.clear()
            self._settings.recent_files.clear()
            self._save_current_settings()
            self._rebuild_recent_menu()
            _populate()

        list_w.itemDoubleClicked.connect(lambda _it: _open_selected())
        btn_open.clicked.connect(_open_selected)
        btn_clear.clicked.connect(_clear_history)
        btn_close.clicked.connect(dlg.reject)
        return dlg, list_w, search_edit

    def _on_show_recent_history(self) -> None:
        dlg, _list_w, _search = self._build_recent_history_dialog()
        dlg.exec()

    def _on_page_spin_changed(self, value: int) -> None:
        if self._doc is None or value <= 0:
            return
        target = max(0, min(len(self._doc) - 1, value - 1))
        if target != self._page_index:
            self._scroll_to_page(target)

    # ------------------------------------------------------------ Search (Ctrl+F)
    def _show_search_bar(self) -> None:
        if self._doc is None:
            return
        self._search_bar.setVisible(True)
        self._edit_search.setFocus()
        self._edit_search.selectAll()
        if self._edit_search.text().strip():
            self._run_search(self._edit_search.text())

    def _hide_search_bar(self) -> None:
        self._search_bar.setVisible(False)
        self._search_matches.clear()
        self._search_idx = -1
        self._lbl_search_count.setText("0 / 0")
        for c in self._page_canvases:
            c.set_search_highlights([], -1)

    def _apply_search_highlights(self) -> None:
        per_page: dict[int, list[tuple[float, float, float, float]]] = {}
        active_per_page: dict[int, int] = {}
        for global_idx, (p_idx, rect) in enumerate(self._search_matches):
            bucket = per_page.setdefault(p_idx, [])
            if global_idx == self._search_idx:
                active_per_page[p_idx] = len(bucket)
            bucket.append(rect)

        for idx, c in enumerate(self._page_canvases):
            c.set_search_highlights(
                per_page.get(idx, []), active_per_page.get(idx, -1)
            )

        if self._search_matches and 0 <= self._search_idx < len(self._search_matches):
            self._lbl_search_count.setText(
                f"{self._search_idx + 1} / {len(self._search_matches)}"
            )
            target_page, rect = self._search_matches[self._search_idx]
            if 0 <= target_page < len(self._page_canvases):
                target_c = self._page_canvases[target_page]
                target_c.ensure_rendered()
                y_scroll = max(
                    0,
                    target_c.y() + round(rect[1] * self._zoom) - 90,
                )
                self._scroll.verticalScrollBar().setValue(y_scroll)
                self._page_index = target_page
                self._update_controls()
        else:
            self._lbl_search_count.setText("0 / 0")

    def _run_search(self, query: str) -> None:
        self._search_matches.clear()
        self._search_idx = -1
        q = query.strip()
        if self._doc is None or not q:
            self._apply_search_highlights()
            return
        case_sensitive = bool(
            hasattr(self, "_chk_search_case") and self._chk_search_case.isChecked()
        )
        whole_word = bool(
            hasattr(self, "_chk_search_word") and self._chk_search_word.isChecked()
        )
        word_re = (
            re.compile(
                rf"\b{re.escape(q)}\b",
                0 if case_sensitive else re.IGNORECASE,
            )
            if whole_word
            else None
        )
        for p_idx in range(len(self._doc)):
            page = self._doc[p_idx]
            for r in page.search_for(q):
                if case_sensitive or whole_word:
                    snippet = " ".join(page.get_text("text", clip=r).split()).strip()
                    if case_sensitive and q not in snippet:
                        continue
                    if word_re is not None:
                        # Check slightly expanded horizontal clip to verify word boundaries
                        exp = pymupdf.Rect(
                            max(0.0, r.x0 - 8.0),
                            r.y0,
                            min(float(page.rect.width), r.x1 + 8.0),
                            r.y1,
                        )
                        ctx_txt = " ".join(page.get_text("text", clip=exp).split())
                        if not word_re.search(ctx_txt):
                            continue
                self._search_matches.append(
                    (p_idx, (float(r.x0), float(r.y0), float(r.x1), float(r.y1)))
                )
        if self._search_matches:
            self._search_idx = 0
        self._apply_search_highlights()

    def _search_step(self, delta: int) -> None:
        if not self._search_matches:
            return
        self._search_idx = (self._search_idx + delta) % len(self._search_matches)
        self._apply_search_highlights()

    # ------------------------------------------------------------ Thumbnails & Contents (TOC)
    @staticmethod
    def _make_thumb_icon(
        page: pymupdf.Page, max_w: int = 124, max_h: int = 164
    ) -> QIcon:
        rect = page.rect
        pw = max(1.0, float(rect.width))
        ph = max(1.0, float(rect.height))
        scale = min(max_w / pw, max_h / ph)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        qimg = QImage(
            pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
        ).copy()
        page_pix = QPixmap.fromImage(qimg)

        canvas_pix = QPixmap(max_w, max_h)
        canvas_pix.fill(Qt.GlobalColor.transparent)
        ox = max(0, (max_w - page_pix.width()) // 2)
        oy = max(0, (max_h - page_pix.height()) // 2)
        p = QPainter(canvas_pix)
        p.drawPixmap(ox, oy, page_pix)
        p.setPen(QColor("#94a3b8"))
        p.drawRect(ox, oy, max(1, page_pix.width() - 1), max(1, page_pix.height() - 1))
        p.end()
        return QIcon(canvas_pix)

    def _center_thumb_list(self) -> None:
        """Keep page thumbnails horizontally centered inside the Pages column."""
        if not hasattr(self, "_thumb_list"):
            return
        sb = self._thumb_list.verticalScrollBar()
        sb_w = sb.sizeHint().width() if (sb is not None and sb.isVisible()) else 0
        avail_w = self._thumb_list.width() - sb_w - 4
        item_block_w = self._thumb_list.iconSize().width() + 2 * self._thumb_list.spacing() + 16
        left_pad = max(0, (avail_w - item_block_w) // 2)
        self._thumb_list.setViewportMargins(left_pad, 0, 0, 0)

    def _refresh_thumbnails(self) -> None:
        self._thumb_list.blockSignals(True)
        self._thumb_list.clear()
        if self._doc is None:
            self._nav_tabs.setTabText(self._pages_tab_idx, "Pages")
            self._thumb_list.blockSignals(False)
            self._center_thumb_list()
            return

        total = len(self._doc)
        self._nav_tabs.setTabText(self._pages_tab_idx, f"Pages ({total})")
        for idx in range(total):
            item = QListWidgetItem(
                self._make_thumb_icon(self._doc[idx]), f"Page {idx + 1}"
            )
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            item.setData(Qt.ItemDataRole.UserRole, idx)
            self._thumb_list.addItem(item)
        self._thumb_list.blockSignals(False)
        self._center_thumb_list()

    def _update_single_thumbnail(self, page_idx: int) -> None:
        if self._doc is None or not (0 <= page_idx < self._thumb_list.count()):
            return
        item = self._thumb_list.item(page_idx)
        if item is not None:
            item.setIcon(self._make_thumb_icon(self._doc[page_idx]))
            self._thumb_list.doItemsLayout()
            self._thumb_list.viewport().update()

    def _sync_thumb_selection(self) -> None:
        if not (0 <= self._page_index < self._thumb_list.count()):
            return
        self._thumb_list.blockSignals(True)
        self._thumb_list.setCurrentRow(self._page_index)
        item = self._thumb_list.item(self._page_index)
        if item is not None:
            self._thumb_list.scrollToItem(item)
        self._thumb_list.blockSignals(False)

    def _on_thumb_clicked(self, item: QListWidgetItem) -> None:
        page_idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(page_idx, int):
            self._scroll_to_page(page_idx)

    # ------------------------------------------------------------ Page Organizer
    def _ensure_saved_before_page_op(self) -> bool:
        if not self._has_pending_edits():
            return True
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return self._save_to_path(self._pdf_path) if self._pdf_path else False
        reply = QMessageBox.question(
            self,
            "Unsaved Changes",
            "Save pending edits before reorganizing pages?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if reply == QMessageBox.StandardButton.Cancel:
            return False
        if reply == QMessageBox.StandardButton.Save and self._pdf_path:
            return self._save_to_path(self._pdf_path)
        return True

    def _apply_page_op_replace_current(
        self, op_fn, focus_page: int, status_msg: str
    ) -> bool:
        if self._doc is None or not self._pdf_path:
            return False
        if not self._ensure_saved_before_page_op():
            return False
        target_path = self._pdf_path
        saved_pw = self._pdf_password
        target = Path(target_path)
        tmp_fd, tmp_name = tempfile.mkstemp(
            prefix=".pdf_signer_pg_", suffix=".pdf", dir=str(target.parent)
        )
        os.close(tmp_fd)
        try:
            op_fn(target_path, tmp_name)
            self._doc.close()
            self._doc = None
            if 0 <= self._active_tab_idx < len(self._doc_tabs):
                self._doc_tabs[self._active_tab_idx].doc = None
            os.replace(tmp_name, target_path)
        except Exception as exc:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass
            QMessageBox.critical(self, "Page Operation Failed", str(exc))
            if self._doc is None:
                self.open_pdf(target_path, replace_current=True, password=saved_pw)
            return False

        self.open_pdf(target_path, replace_current=True, password=saved_pw)
        if self._page_canvases:
            clamped = max(0, min(focus_page, len(self._page_canvases) - 1))
            self._scroll_to_page(clamped)
        self.statusBar().showMessage(status_msg)
        return True

    def _on_move_page(self, delta: int) -> None:
        if self._doc is None or len(self._doc) < 2:
            return
        total = len(self._doc)
        cur = self._page_index
        dest = cur + delta
        if not (0 <= dest < total):
            return
        order = list(range(total))
        order[cur], order[dest] = order[dest], order[cur]
        self._apply_page_op_replace_current(
            lambda src, dst: reorder_pages_in_pdf(
                src, dst, order, password=self._pdf_password
            ),
            focus_page=dest,
            status_msg=f"Moved page {cur + 1} to position {dest + 1}.",
        )

    def _on_thumbs_reordered(self, *_args) -> None:
        if self._doc is None or len(self._doc) < 2:
            return
        new_order: list[int] = []
        for row in range(self._thumb_list.count()):
            it = self._thumb_list.item(row)
            val = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
            if isinstance(val, int):
                new_order.append(val)
        if len(new_order) != len(self._doc) or new_order == list(range(len(self._doc))):
            return
        cur_row = max(0, self._thumb_list.currentRow())
        QTimer.singleShot(
            0,
            lambda: self._apply_page_op_replace_current(
                lambda src, dst: reorder_pages_in_pdf(
                    src, dst, new_order, password=self._pdf_password
                ),
                focus_page=cur_row,
                status_msg="Reordered PDF pages.",
            ),
        )

    def _on_delete_current_page(self, page_idx: Optional[int] = None) -> None:
        if self._doc is None or len(self._doc) <= 1:
            return
        idx = self._page_index if page_idx is None else page_idx
        if not (0 <= idx < len(self._doc)):
            return
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            reply = QMessageBox.question(
                self,
                "Delete Page",
                f"Permanently delete page {idx + 1} from this PDF?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self._apply_page_op_replace_current(
            lambda src, dst: delete_pages_from_pdf(
                src, dst, [idx], password=self._pdf_password
            ),
            focus_page=max(0, idx - 1),
            status_msg=f"Deleted page {idx + 1}.",
        )

    def _on_extract_pages(self) -> None:
        if self._doc is None or not self._pdf_path:
            return
        dlg = PageRangeDialog(
            "Extract Pages",
            "Enter pages to extract into a new PDF",
            page_count=len(self._doc),
            default_spec=str(self._page_index + 1),
            dark_mode=self._dark_mode,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        indices = dlg.selected_indices()
        src = Path(self._pdf_path)
        suggested = str(src.with_name(f"{src.stem}_extracted.pdf"))
        out_path, _ = QFileDialog.getSaveFileName(
            self, "Save Extracted Pages", suggested, "PDF Files (*.pdf)"
        )
        if not out_path:
            return
        if not out_path.lower().endswith(".pdf"):
            out_path += ".pdf"
        try:
            count = extract_pages_from_pdf(
                self._pdf_path, out_path, indices, password=self._pdf_password
            )
        except Exception as exc:
            QMessageBox.critical(self, "Extract Failed", str(exc))
            return
        self.statusBar().showMessage(f"Extracted {count} page(s) to {out_path}.")
        self.open_pdf(out_path)

    def _on_merge_pdf(self, insert_after: Optional[int] = None) -> None:
        if self._doc is None or not self._pdf_path:
            return
        start_dir = self._settings.last_dir or str(Path(self._pdf_path).parent)
        merge_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select PDF to Merge",
            start_dir,
            "PDF Files (*.pdf);;All Files (*)",
        )
        if not merge_path:
            return
        insert_at = (
            None if insert_after is None else min(len(self._doc), insert_after + 1)
        )
        self._apply_page_op_replace_current(
            lambda src, dst: merge_pdf_into(
                src,
                merge_path,
                dst,
                insert_at=insert_at,
                password=self._pdf_password,
            ),
            focus_page=self._page_index,
            status_msg=f"Merged '{Path(merge_path).name}' into document.",
        )

    def _on_thumb_context_menu(self, pos) -> None:
        if self._doc is None:
            return
        item = self._thumb_list.itemAt(pos)
        idx = (
            item.data(Qt.ItemDataRole.UserRole)
            if item is not None and isinstance(item.data(Qt.ItemDataRole.UserRole), int)
            else self._page_index
        )
        menu = QMenu(self)
        act_up = menu.addAction("Move Page Up")
        act_up.setEnabled(idx > 0)
        act_dn = menu.addAction("Move Page Down")
        act_dn.setEnabled(idx < len(self._doc) - 1)
        act_rot_cw = menu.addAction("Rotate Page Permanently (+90°)")
        act_rot_ccw = menu.addAction("Rotate Page Permanently (-90°)")
        menu.addSeparator()
        act_ext = menu.addAction("Extract Pages...")
        act_mrg = menu.addAction("Insert / Merge PDF After This Page...")
        menu.addSeparator()
        act_del = menu.addAction("Delete Page")
        act_del.setEnabled(len(self._doc) > 1)
        chosen = menu.exec(self._thumb_list.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_up:
            self._page_index = idx
            self._on_move_page(-1)
        elif chosen is act_dn:
            self._page_index = idx
            self._on_move_page(1)
        elif chosen is act_rot_cw:
            self._page_index = idx
            self._on_rotate_page(90)
        elif chosen is act_rot_ccw:
            self._page_index = idx
            self._on_rotate_page(-90)
        elif chosen is act_ext:
            self._page_index = idx
            self._on_extract_pages()
        elif chosen is act_mrg:
            self._on_merge_pdf(insert_after=idx)
        elif chosen is act_del:
            self._on_delete_current_page(idx)

    def _refresh_toc(self) -> None:
        self._toc_tree.clear()
        if self._doc is None:
            self._nav_tabs.setTabText(self._toc_tab_idx, "Contents")
            self._lbl_toc_info.setText("Open a PDF to view bookmarks.")
            return
        toc = self._doc.get_toc(simple=False)
        if not toc:
            self._nav_tabs.setTabText(self._toc_tab_idx, "Contents")
            self._lbl_toc_info.setText("No bookmarks yet — click Bookmark in the toolbar to add one.")
            self._update_controls()
            return

        self._nav_tabs.setTabText(self._toc_tab_idx, f"Contents ({len(toc)})")
        self._lbl_toc_info.setText(f"{len(toc)} bookmark(s) — click to jump, right-click to edit.")
        stack: list[tuple[int, QTreeWidgetItem]] = []
        for toc_idx, entry in enumerate(toc):
            lvl = int(entry[0])
            title = str(entry[1] or "").strip() or "(Untitled)"
            page_num = int(entry[2]) if len(entry) >= 3 and entry[2] else 1
            page_idx = max(0, min(len(self._doc) - 1, page_num - 1))
            dest_y = self._toc_entry_y_pt(entry)

            item = QTreeWidgetItem([f"{title}  (p. {page_idx + 1})"])
            item.setData(0, Qt.ItemDataRole.UserRole, page_idx)
            item.setData(0, Qt.ItemDataRole.UserRole + 1, toc_idx)
            item.setData(0, Qt.ItemDataRole.UserRole + 2, dest_y)
            item.setData(0, Qt.ItemDataRole.UserRole + 3, title)
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            if stack:
                stack[-1][1].addChild(item)
            else:
                self._toc_tree.addTopLevelItem(item)
            stack.append((lvl, item))
        self._toc_tree.expandToDepth(1)
        self._update_controls()

    def _resolve_toc_target_y_pt(self, page_idx: int, title: str, dest_y: float) -> float:
        """Snap TOC jump y_pt cleanly to the heading text's top y0 so the title appears first."""
        base_y = max(0.0, float(dest_y))
        if self._doc is None or not (0 <= page_idx < len(self._doc)):
            return base_y
        clean_title = " ".join((title or "").split()).strip()
        if not clean_title:
            return base_y

        candidates: list[str] = [clean_title]
        no_num = re.sub(r"^(?:Section|Chapter|Part)?\s*\d+(?:\.\d+)*\.?\s*", "", clean_title, flags=re.IGNORECASE).strip()
        if no_num and no_num not in candidates:
            candidates.append(no_num)
        words = (no_num or clean_title).split()
        if len(words) > 5:
            prefix = " ".join(words[:5])
            if prefix not in candidates:
                candidates.append(prefix)

        page = self._doc[page_idx]
        for query in candidates:
            if len(query) < 3:
                continue
            try:
                hits = page.search_for(query)
            except Exception:
                hits = []
            if not hits:
                continue
            if base_y > 0.0:
                nearby = [r for r in hits if abs(float(r.y0) - base_y) <= 120.0]
                if nearby:
                    best = min(nearby, key=lambda r: abs(float(r.y0) - base_y))
                    return max(0.0, float(best.y0))
            else:
                return max(0.0, float(hits[0].y0))
        return base_y

    def _on_toc_item_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        page_idx = item.data(0, Qt.ItemDataRole.UserRole)
        dest_y = item.data(0, Qt.ItemDataRole.UserRole + 2)
        title = item.data(0, Qt.ItemDataRole.UserRole + 3)
        if isinstance(page_idx, int):
            raw_y = float(dest_y) if isinstance(dest_y, (int, float)) else 0.0
            resolved_y = self._resolve_toc_target_y_pt(
                page_idx,
                str(title or ""),
                raw_y,
            )
            self._scroll_to_page(page_idx, y_pt=resolved_y)

    @staticmethod
    def _toc_entry_y_pt(entry: object) -> float:
        """Return vertical destination coordinate in PDF points for a TOC entry."""
        if not isinstance(entry, (list, tuple)) or len(entry) < 4:
            return 0.0
        dest = entry[3]
        if isinstance(dest, (int, float)):
            return max(0.0, float(dest))
        if isinstance(dest, dict):
            to_pt = dest.get("to")
            if to_pt is not None and hasattr(to_pt, "y"):
                return max(0.0, float(to_pt.y))
        return 0.0

    def _current_page_scroll_y_pt(self, page_index: int) -> float:
        """Return the current viewport top offset on page_index in PDF points."""
        if not (0 <= page_index < len(self._page_canvases)):
            return 0.0
        target = self._page_canvases[page_index]
        container = self._scroll.widget()
        page_top = (
            target.mapTo(container, QPoint(0, 0)).y()
            if container is not None and container.isAncestorOf(target)
            else target.y()
        )
        vp_top = self._scroll.verticalScrollBar().value()
        dy_px = max(0, vp_top - page_top)
        y_pt = dy_px / max(0.1, float(self._zoom))
        if target._page_h_pt > 0:
            y_pt = min(y_pt, float(target._page_h_pt))
        return round(y_pt, 1)

    @staticmethod
    def _normalize_toc_levels(toc: list[list]) -> list[list]:
        """Ensure PDF outline hierarchy levels satisfy PyMuPDF constraints (start=1, step<=+1)."""
        prev_lvl = 0
        out: list[list] = []
        for row in toc:
            lvl = max(1, int(row[0]))
            if prev_lvl == 0:
                lvl = 1
            elif lvl > prev_lvl + 1:
                lvl = prev_lvl + 1
            norm_row = [lvl, str(row[1]), int(row[2])]
            if len(row) >= 4 and row[3] is not None:
                norm_row.append(row[3])
            out.append(norm_row)
            prev_lvl = lvl
        return out

    def add_bookmark(
        self,
        title: str,
        page_index: Optional[int] = None,
        level: int = 1,
        y_pt: Optional[float] = None,
    ) -> bool:
        """Insert a bookmark in document (page, y) order and mark dirty."""
        if self._doc is None or len(self._doc) == 0:
            return False
        clean = (title or "").strip()
        if not clean:
            return False
        p_idx = self._page_index if page_index is None else int(page_index)
        p_idx = max(0, min(len(self._doc) - 1, p_idx))
        eff_y = (
            self._current_page_scroll_y_pt(p_idx)
            if y_pt is None
            else max(0.0, float(y_pt))
        )
        target_key = (p_idx + 1, eff_y)
        toc = [list(e) for e in self._doc.get_toc(simple=False)]
        ins_idx = len(toc)
        for idx, entry in enumerate(toc):
            e_page = int(entry[2]) if len(entry) >= 3 and entry[2] else 1
            if (e_page, self._toc_entry_y_pt(entry)) > target_key:
                ins_idx = idx
                break
        eff_lvl = max(1, int(level))
        if eff_lvl == 1 and 0 < ins_idx < len(toc):
            prev_lvl = max(1, int(toc[ins_idx - 1][0]))
            next_lvl = max(1, int(toc[ins_idx][0]))
            if next_lvl > 1:
                eff_lvl = min(next_lvl, prev_lvl + 1)
        toc.insert(ins_idx, [eff_lvl, clean, p_idx + 1, eff_y])
        self._doc.set_toc(self._normalize_toc_levels(toc))
        self._toc_dirty = True
        self._refresh_toc()
        self._update_window_title()
        self.statusBar().showMessage(f"Added bookmark '{clean}' on page {p_idx + 1}.")
        return True

    def rename_bookmark(self, toc_idx: int, new_title: str) -> bool:
        """Rename the bookmark at toc_idx and mark document dirty."""
        if self._doc is None:
            return False
        clean = (new_title or "").strip()
        if not clean:
            return False
        toc = [list(e) for e in self._doc.get_toc(simple=False)]
        if not (0 <= toc_idx < len(toc)):
            return False
        toc[toc_idx][1] = clean
        self._doc.set_toc(toc)
        self._toc_dirty = True
        self._refresh_toc()
        self._update_window_title()
        self.statusBar().showMessage(f"Renamed bookmark to '{clean}'.")
        return True

    def delete_bookmark(self, toc_idx: int) -> bool:
        """Delete the bookmark at toc_idx and mark document dirty."""
        if self._doc is None:
            return False
        toc = [list(e) for e in self._doc.get_toc(simple=False)]
        if not (0 <= toc_idx < len(toc)):
            return False
        removed = str(toc.pop(toc_idx)[1])
        self._doc.set_toc(self._normalize_toc_levels(toc))
        self._toc_dirty = True
        self._refresh_toc()
        self._update_window_title()
        self.statusBar().showMessage(f"Deleted bookmark '{removed}'.")
        return True

    def _on_add_bookmark(self) -> None:
        if self._doc is None:
            return
        sel_txt = ""
        sel_y: Optional[float] = None
        if 0 <= self._page_index < len(self._page_canvases):
            c = self._page_canvases[self._page_index]
            raw_sel = " ".join(getattr(c, "_text_selection_str", "").split()).strip()
            raw_rects = getattr(c, "_text_selection_rects", ()) or ()
            if raw_sel and raw_rects:
                sel_txt = raw_sel[:80]
                sel_y = min(float(r[1]) for r in raw_rects)

        dlg = QDialog(self)
        dlg.setWindowTitle("Add Bookmark")
        dlg.setModal(True)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        lbl = QLabel(
            f"Bookmark name for selected text on Page {self._page_index + 1}:"
            if sel_txt
            else f"Bookmark name for Page {self._page_index + 1}:"
        )
        lay.addWidget(lbl)

        edit = QLineEdit()
        edit.setMinimumWidth(320)
        edit.setPlaceholderText(f"e.g. Section on Page {self._page_index + 1}")
        if sel_txt:
            edit.setText(sel_txt)
            edit.selectAll()
        edit.setFocus()
        lay.addWidget(edit)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = btns.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("Add Bookmark")
            ok_btn.setEnabled(bool(sel_txt))
        edit.textChanged.connect(
            lambda txt: ok_btn.setEnabled(bool(txt.strip())) if ok_btn is not None else None
        )
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)

        if dlg.exec() == QDialog.DialogCode.Accepted and edit.text().strip():
            self.add_bookmark(edit.text().strip(), self._page_index, y_pt=sel_y)

    def _on_rename_bookmark(self) -> None:
        if self._doc is None:
            return
        it = self._toc_tree.currentItem()
        if it is None:
            return
        toc_idx = it.data(0, Qt.ItemDataRole.UserRole + 1)
        if not isinstance(toc_idx, int):
            return
        toc = self._doc.get_toc(simple=True)
        cur_title = str(toc[toc_idx][1]) if 0 <= toc_idx < len(toc) else ""
        title, ok = QInputDialog.getText(
            self, "Rename Bookmark", "New bookmark title:", QLineEdit.EchoMode.Normal, cur_title
        )
        if ok and title.strip():
            self.rename_bookmark(toc_idx, title.strip())

    def _on_delete_bookmark(self) -> None:
        it = self._toc_tree.currentItem()
        if it is None:
            return
        toc_idx = it.data(0, Qt.ItemDataRole.UserRole + 1)
        if isinstance(toc_idx, int):
            self.delete_bookmark(toc_idx)

    def _on_toc_context_menu(self, pos) -> None:
        if self._doc is None:
            return
        it = self._toc_tree.itemAt(pos)
        if it is not None:
            self._toc_tree.setCurrentItem(it)
        has_sel = it is not None and isinstance(it.data(0, Qt.ItemDataRole.UserRole + 1), int)
        menu = QMenu(self)
        act_add = menu.addAction(f"Add Bookmark at Page {self._page_index + 1}...")
        act_ren = menu.addAction("Rename Bookmark...") if has_sel else None
        act_del = menu.addAction("Delete Bookmark") if has_sel else None
        chosen = menu.exec(self._toc_tree.viewport().mapToGlobal(pos))
        if chosen is act_add:
            self._on_add_bookmark()
        elif act_ren is not None and chosen is act_ren:
            self._on_rename_bookmark()
        elif act_del is not None and chosen is act_del:
            self._on_delete_bookmark()

    def _sorted_comment_entries(
        self,
    ) -> list[tuple[str, int, float, float, str, str, str, tuple[float, float, float], str, bool, list]]:
        """Return unified comment-history entries: sticky notes + markups with comments or replies."""
        entries: list[
            tuple[str, int, float, float, str, str, str, tuple[float, float, float], str, bool, list]
        ] = []
        for cm in self._all_comments():
            entries.append(
                (
                    "comment",
                    cm.page_index,
                    float(cm.y_pt),
                    float(cm.x_pt),
                    cm.id,
                    cm.text,
                    "",
                    cm.color_rgb,
                    cm.author.strip(),
                    bool(cm.resolved),
                    list(cm.replies),
                )
            )
        for mk in self._all_markups():
            note = mk.comment.strip()
            if not note and not mk.replies:
                continue
            entries.append(
                (
                    f"markup:{mk.kind}",
                    mk.page_index,
                    float(min(mk.y0_pt, mk.y1_pt)),
                    float(min(mk.x0_pt, mk.x1_pt)),
                    mk.id,
                    note,
                    mk.quoted_text.strip(),
                    mk.color_rgb,
                    mk.author.strip(),
                    bool(mk.resolved),
                    list(mk.replies),
                )
            )
        entries.sort(key=lambda e: (e[1], e[2], e[3]))
        return entries

    def _refresh_comments_nav(self) -> None:
        selected_id: Optional[str] = None
        if 0 <= self._page_index < len(self._page_canvases):
            selected_id = self._page_canvases[self._page_index]._selected_item_id

        self._comments_list.blockSignals(True)
        self._comments_list.clear()

        if self._doc is None:
            if self._lbl_comments_card_title is not None:
                self._lbl_comments_card_title.setText("Comments")
            self._lbl_comments_info.setText("Open a PDF to view comments.")
            self._btn_comment_prev.setEnabled(False)
            self._btn_comment_next.setEnabled(False)
            self._comments_list.blockSignals(False)
            return

        entries = self._sorted_comment_entries()
        if not entries:
            if self._lbl_comments_card_title is not None:
                self._lbl_comments_card_title.setText("Comments")
            self._lbl_comments_info.setText(
                "No comments yet. Add a sticky note or comment on a highlight/underline."
            )
            self._btn_comment_prev.setEnabled(False)
            self._btn_comment_next.setEnabled(False)
            self._comments_list.blockSignals(False)
            return

        if self._lbl_comments_card_title is not None:
            self._lbl_comments_card_title.setText(f"Comments ({len(entries)})")
        self._lbl_comments_info.setText(
            f"{len(entries)} comment(s) — click to jump, right-click to reply or resolve."
        )
        self._btn_comment_prev.setEnabled(True)
        self._btn_comment_next.setEnabled(True)

        cur_author = self._current_comment_author()
        active_row = -1
        for row_idx, (
            kind,
            p_idx,
            _y,
            _x,
            item_id,
            text,
            quote,
            col,
            author,
            resolved,
            replies,
        ) in enumerate(entries):
            first_line = " ".join(text.splitlines()).strip()
            prefix = ""
            if kind == "markup:highlight":
                prefix = "[Highlight] "
            elif kind == "markup:underline":
                prefix = "[Underline] "
            snippet = (
                first_line[:76] + "..." if len(first_line) > 79 else first_line
            )
            auth_tag = f"[{author}] " if author else ""
            res_tag = "✓ " if resolved else ""
            rep_tag = (
                f" ({len(replies)} repl{'y' if len(replies) == 1 else 'ies'})"
                if replies
                else ""
            )
            ro = is_external_author(author, cur_author)
            if quote:
                q_short = quote[:36] + ("..." if len(quote) > 36 else "")
                display_txt = f"{res_tag}P{p_idx + 1} {auth_tag}{prefix}“{q_short}”: {snippet}{rep_tag}"
            else:
                display_txt = f"{res_tag}P{p_idx + 1} {auth_tag}{snippet}{rep_tag}"

            meta_lines = [f"Page {p_idx + 1} {prefix.strip()}".strip()]
            if author:
                meta_lines.append(f"Author: {author}" + (" (Read-only)" if ro else ""))
            if resolved:
                meta_lines.append("Status: Resolved ✓")
            if quote:
                meta_lines.append(f"“{quote}”")
            if text.strip():
                meta_lines.append(text.strip())
            for r_item in replies:
                r_who = (r_item.author or "").strip() or "Reply"
                meta_lines.append(f"↳ {r_who}: {r_item.text.strip()}")
            tip_txt = "\n".join(meta_lines)

            pix = QPixmap(12, 12)
            r, g, b = col
            pix.fill(QColor.fromRgbF(r, g, b))
            entry_type = "markup" if kind.startswith("markup:") else "comment"
            item = QListWidgetItem(QIcon(pix), display_txt)
            item.setData(Qt.ItemDataRole.UserRole, (entry_type, p_idx, item_id))
            item.setToolTip(tip_txt)
            if resolved:
                item.setForeground(QColor("#a1a1aa" if self._dark_mode else "#64748b"))
            self._comments_list.addItem(item)
            if selected_id and item_id == selected_id:
                active_row = row_idx

        if active_row >= 0:
            self._comments_list.setCurrentRow(active_row)
        self._comments_list.blockSignals(False)

    def _on_comment_nav_context_menu(self, pos) -> None:
        item = self._comments_list.itemAt(pos)
        if item is None:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if not (isinstance(data, tuple) and len(data) == 3):
            return
        entry_type, p_idx, item_id = str(data[0]), int(data[1]), str(data[2])
        if not (0 <= p_idx < len(self._page_canvases)):
            return
        self._jump_to_comment(p_idx, item_id, open_editor=False, entry_type=entry_type)
        target_c = self._page_canvases[p_idx]
        if entry_type == "markup":
            obj = target_c._find_markup(item_id)
            if obj is None:
                return
            ro = target_c.is_markup_readonly(obj)
            resolved = obj.resolved
            copy_txt = obj.comment
            author_name = obj.author
        else:
            obj = target_c._find_comment(item_id)
            if obj is None:
                return
            ro = target_c.is_comment_readonly(obj)
            resolved = obj.resolved
            copy_txt = obj.text
            author_name = obj.author

        menu = QMenu(self)
        if ro and author_name:
            act_ro = menu.addAction(f"Read-only ({author_name})")
            act_ro.setEnabled(False)
            menu.addSeparator()
        act_reply = menu.addAction("Reply...")
        act_resolve = menu.addAction("Reopen" if resolved else "Mark Resolved")
        act_edit = None if ro else menu.addAction("Edit Comment...")
        act_copy = menu.addAction("Copy Text") if copy_txt.strip() else None
        chosen = menu.exec(self._comments_list.viewport().mapToGlobal(pos))
        if chosen is act_reply:
            if entry_type == "markup":
                target_c.reply_to_markup_by_id(item_id)
            else:
                target_c.reply_to_comment_by_id(item_id)
        elif chosen is act_resolve:
            if entry_type == "markup":
                target_c.toggle_markup_resolved_by_id(item_id)
            else:
                target_c.toggle_comment_resolved_by_id(item_id)
        elif act_edit is not None and chosen is act_edit:
            self._jump_to_comment(p_idx, item_id, open_editor=True, entry_type=entry_type)
        elif act_copy is not None and chosen is act_copy:
            QApplication.clipboard().setText(copy_txt)

    def _jump_to_comment(
        self,
        page_idx: int,
        comment_id: str,
        open_editor: bool = False,
        entry_type: str = "comment",
    ) -> None:
        if not (0 <= page_idx < len(self._page_canvases)):
            return
        for i, c in enumerate(self._page_canvases):
            if i != page_idx:
                c.select_item(None)

        target_c = self._page_canvases[page_idx]
        target_c.ensure_rendered()
        self._page_index = page_idx

        if entry_type == "markup":
            mk = target_c.select_markup(comment_id)
            if mk is None:
                return
            y_anchor = float(min(mk.y0_pt, mk.y1_pt))
            note_text = mk.comment
        else:
            cm = target_c.select_comment(comment_id)
            if cm is None:
                return
            y_anchor = float(cm.y_pt)
            note_text = cm.text

        y_scroll = max(
            0, target_c.y() + round(y_anchor * self._zoom) - 100
        )
        self._scroll.verticalScrollBar().setValue(y_scroll)
        self._sync_thumb_selection()
        self._update_controls()
        self._refresh_active_page_panel()

        for row in range(self._comments_list.count()):
            it = self._comments_list.item(row)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) == (
                entry_type,
                page_idx,
                comment_id,
            ):
                self._comments_list.blockSignals(True)
                self._comments_list.setCurrentRow(row)
                self._comments_list.blockSignals(False)
                break

        preview = " ".join(note_text.splitlines()).strip()
        if len(preview) > 80:
            preview = preview[:77] + "..."
        self.statusBar().showMessage(
            f"Comment (Page {page_idx + 1}): {preview} — double-click to edit."
        )
        if open_editor:
            if entry_type == "markup":
                target_c.edit_markup_comment_by_id(comment_id)
            else:
                target_c.edit_comment_by_id(comment_id)

    def _on_comment_nav_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and len(data) == 3:
            self._jump_to_comment(
                int(data[1]), str(data[2]), open_editor=False, entry_type=str(data[0])
            )

    def _on_comment_nav_double_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and len(data) == 3:
            self._jump_to_comment(
                int(data[1]), str(data[2]), open_editor=True, entry_type=str(data[0])
            )

    def _step_comment(self, delta: int) -> None:
        count = self._comments_list.count()
        if count <= 0:
            return
        cur = self._comments_list.currentRow()
        if cur < 0:
            nxt = 0 if delta >= 0 else count - 1
        else:
            nxt = (cur + delta) % count
        it = self._comments_list.item(nxt)
        if it is not None:
            self._comments_list.setCurrentRow(nxt)
            self._on_comment_nav_clicked(it)

    def _on_link_activated(self, lnk: object) -> None:
        if not isinstance(lnk, dict) or self._doc is None:
            return
        uri = lnk.get("uri")
        if isinstance(uri, str) and uri.strip():
            QDesktopServices.openUrl(QUrl(uri.strip()))
            return
        target_page = lnk.get("page")
        if isinstance(target_page, int) and 0 <= target_page < len(self._doc):
            self._scroll_to_page(target_page)

    # ------------------------------------------------------------ Rotate & Print
    def _rotate_page_items_cw(self, page_idx: int, old_w: float, old_h: float, steps: int) -> None:
        w, h = old_w, old_h
        for _ in range(steps % 4):
            for ov in self._overlays_by_page.get(page_idx, []):
                ov.x_pt, ov.y_pt = max(0.0, h - ov.y_pt), ov.x_pt
            for mk in self._markups_by_page.get(page_idx, []):
                nx0, ny0 = h - mk.y0_pt, mk.x0_pt
                nx1, ny1 = h - mk.y1_pt, mk.x1_pt
                mk.x0_pt, mk.x1_pt = min(nx0, nx1), max(nx0, nx1)
                mk.y0_pt, mk.y1_pt = min(ny0, ny1), max(ny0, ny1)
            for sh in self._shapes_by_page.get(page_idx, []):
                sh.x0_pt, sh.y0_pt = h - sh.y0_pt, sh.x0_pt
                sh.x1_pt, sh.y1_pt = h - sh.y1_pt, sh.x1_pt
            for ik in self._inks_by_page.get(page_idx, []):
                ik.strokes = [
                    [(h - py, px) for px, py in st] for st in ik.strokes
                ]
            for im in self._images_by_page.get(page_idx, []):
                nx0, ny0 = h - im.y0_pt, im.x0_pt
                nx1, ny1 = h - im.y1_pt, im.x1_pt
                im.x0_pt, im.x1_pt = min(nx0, nx1), max(nx0, nx1)
                im.y0_pt, im.y1_pt = min(ny0, ny1), max(ny0, ny1)
            for cm in self._comments_by_page.get(page_idx, []):
                cm.x_pt, cm.y_pt = max(0.0, h - (cm.y_pt + 18.0)), cm.x_pt
            w, h = h, w

    @staticmethod
    def _rotate_rect_pt_cw(
        rect_pt: tuple[float, float, float, float],
        pw: float,
        ph: float,
        steps_cw: int,
    ) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = rect_pt
        w, h = pw, ph
        for _ in range(steps_cw % 4):
            nx0, ny0 = h - y0, x0
            nx1, ny1 = h - y1, x1
            x0, x1 = min(nx0, nx1), max(nx0, nx1)
            y0, y1 = min(ny0, ny1), max(ny0, ny1)
            w, h = h, w
        return (x0, y0, x1, y1)

    def _on_rotate_view(self, delta: int = 90, absolute: bool = False) -> None:
        if self._doc is None or not self._page_canvases:
            return
        old_view = self._view_rotation
        new_view = (delta % 360) if absolute else (old_view + delta) % 360
        steps_cw = ((new_view - old_view) // 90) % 4
        if steps_cw == 0:
            return
        self._view_rotation = new_view

        page_dims_before: list[tuple[float, float]] = []
        for idx, c in enumerate(self._page_canvases):
            page = self._doc[idx]
            old_w, old_h = float(page.rect.width), float(page.rect.height)
            page_dims_before.append((old_w, old_h))
            doc_rot = self._page_rotations.get(
                idx, self._base_page_rotations.get(idx, 0)
            )
            page.set_rotation((doc_rot + self._view_rotation) % 360)
            c._close_inline_editor()
            old_sig_rect = c.get_signature_rect_pt()
            old_sig_name = c._active_sig_field_name
            self._rotate_page_items_cw(idx, old_w, old_h, steps_cw)
            c.refresh_page_render()
            c.set_form_fields(list_page_form_fields(page, idx))
            sig_fields = list_page_sig_fields(page, idx)
            c.set_sig_fields(sig_fields)
            if old_sig_rect is not None:
                matched_sf = (
                    next((sf for sf in sig_fields if sf.field_name == old_sig_name), None)
                    if old_sig_name
                    else None
                )
                if matched_sf is not None:
                    c.set_prescribed_sig_field(matched_sf)
                else:
                    c.set_signature_rect_pt(
                        self._rotate_rect_pt_cw(old_sig_rect, old_w, old_h, steps_cw)
                    )
            self._update_single_thumbnail(idx)

        if self._initial_comments_sig:
            new_sig: list[tuple] = []
            for p_i, cx, cy, *c_rest in self._initial_comments_sig:
                if 0 <= p_i < len(page_dims_before):
                    pw, ph = page_dims_before[p_i]
                    for _ in range(steps_cw):
                        cx, cy = max(0.0, ph - (cy + 18.0)), cx
                        pw, ph = ph, pw
                new_sig.append((p_i, round(float(cx), 1), round(float(cy), 1), *c_rest))
            self._initial_comments_sig = new_sig
        if self._initial_markups_sig:
            new_msig: list[tuple] = []
            for p_i, mk_kind, mx0, my0, mx1, my1, *m_rest in self._initial_markups_sig:
                if 0 <= p_i < len(page_dims_before):
                    pw, ph = page_dims_before[p_i]
                    for _ in range(steps_cw):
                        nx0, ny0 = ph - my0, mx0
                        nx1, ny1 = ph - my1, mx1
                        mx0, mx1 = min(nx0, nx1), max(nx0, nx1)
                        my0, my1 = min(ny0, ny1), max(ny0, ny1)
                        pw, ph = ph, pw
                new_msig.append(
                    (
                        p_i,
                        mk_kind,
                        round(float(mx0), 1),
                        round(float(my0), 1),
                        round(float(mx1), 1),
                        round(float(my1), 1),
                        *m_rest,
                    )
                )
            self._initial_markups_sig = new_msig
        self._on_scroll_changed()
        self._refresh_active_page_panel()
        self._refresh_comments_nav()
        self._update_window_title()
        if self._view_rotation == 0:
            self.statusBar().showMessage("View rotation reset to 0° (PDF unchanged).")
        else:
            self.statusBar().showMessage(
                f"Rotated view to {self._view_rotation}° (display only — PDF unchanged)."
            )

    def _on_rotate_page(self, delta: int = 90) -> None:
        if self._doc is None or not (0 <= self._page_index < len(self._page_canvases)):
            return
        steps_cw = (int(delta) // 90) % 4
        if steps_cw == 0:
            return
        page_idx = self._page_index
        page = self._doc[page_idx]
        old_w, old_h = float(page.rect.width), float(page.rect.height)
        base_rot = self._base_page_rotations.get(page_idx, 0)
        prev_perm = self._page_rotations.get(page_idx, base_rot)
        new_perm = (prev_perm + int(delta)) % 360
        if new_perm == base_rot:
            self._page_rotations.pop(page_idx, None)
        else:
            self._page_rotations[page_idx] = new_perm
        page.set_rotation((new_perm + self._view_rotation) % 360)

        c = self._page_canvases[page_idx]
        c._close_inline_editor()
        old_sig_rect = c.get_signature_rect_pt()
        old_sig_name = c._active_sig_field_name

        self._rotate_page_items_cw(page_idx, old_w, old_h, steps_cw)

        c.refresh_page_render()
        c.set_form_fields(list_page_form_fields(page, page_idx))
        sig_fields = list_page_sig_fields(page, page_idx)
        c.set_sig_fields(sig_fields)
        if old_sig_rect is not None:
            matched_sf = (
                next((sf for sf in sig_fields if sf.field_name == old_sig_name), None)
                if old_sig_name
                else None
            )
            if matched_sf is not None:
                c.set_prescribed_sig_field(matched_sf)
            else:
                c.set_signature_rect_pt(
                    self._rotate_rect_pt_cw(old_sig_rect, old_w, old_h, steps_cw)
                )
        self._update_single_thumbnail(page_idx)
        self._on_scroll_changed()
        self._refresh_active_page_panel()
        self._refresh_comments_nav()
        self._update_window_title()
        self.statusBar().showMessage(
            f"Rotated page {page_idx + 1} permanently to {new_perm}°."
        )

    def _build_printable_doc(self) -> tuple[pymupdf.Document, bool]:
        """Return (document_to_print, should_close) with all pending edits baked in."""
        assert self._doc is not None
        if not self._has_pending_edits() or not self._pdf_path:
            return self._doc, False
        with tempfile.TemporaryDirectory(prefix="pdf-print-") as tmp_dir:
            tmp_pdf = Path(tmp_dir) / "printable.pdf"
            apply_form_and_overlays_to_pdf(
                input_pdf_path=self._pdf_path,
                output_pdf_path=str(tmp_pdf),
                form_values=self._form_values,
                overlays=self._all_overlays(),
                markups=self._all_markups(),
                shapes=self._all_shapes(),
                comments=self._all_comments(),
                page_rotations=self._page_rotations,
                replace_comment_xrefs=self._initial_comment_xrefs,
                replace_markup_xrefs=self._initial_markup_xrefs,
                inks=self._all_inks(),
                images=self._all_images(),
                replace_shape_xrefs=self._initial_shape_xrefs,
                replace_ink_xrefs=self._initial_ink_xrefs,
                password=self._pdf_password,
                preserve_signatures=False,
            )
            mem_bytes = tmp_pdf.read_bytes()
        doc_print = pymupdf.open(stream=mem_bytes, filetype="pdf")
        if doc_print.needs_pass and self._pdf_password:
            doc_print.authenticate(self._pdf_password)
        return doc_print, True

    def _on_print_pdf(self) -> None:
        if self._doc is None or len(self._doc) == 0:
            return
        if sys.platform.startswith("linux") and shutil.which("lp"):
            display_name = Path(self._pdf_path).name if self._pdf_path else "document.pdf"
            pdlg = PrintDialog(
                pdf_display_name=display_name,
                total_pages=len(self._doc),
                current_page=self._page_index + 1,
                dark_mode=self._dark_mode,
                parent=self,
            )
            if pdlg.exec() != QDialog.DialogCode.Accepted:
                return
            cfg = pdlg.config()
            if cfg.page_range_mode == "custom" and not sanitize_page_range(
                cfg.page_range_text, len(self._doc)
            ):
                QMessageBox.warning(
                    self,
                    "Invalid Page Range",
                    f"Enter a valid page range within 1–{len(self._doc)} (e.g. 1-3, 5).",
                )
                return

            tmp_ctx = None
            try:
                needs_tmp = bool(
                    self._has_pending_edits()
                    or not self._pdf_path
                    or not Path(self._pdf_path).is_file()
                    or self._pdf_password
                )
                if needs_tmp:
                    tmp_ctx = tempfile.TemporaryDirectory(prefix="pdf-lp-")
                    tmp_pdf = Path(tmp_ctx.name) / display_name
                    if self._pdf_path and Path(self._pdf_path).is_file():
                        apply_form_and_overlays_to_pdf(
                            input_pdf_path=self._pdf_path,
                            output_pdf_path=str(tmp_pdf),
                            form_values=self._form_values,
                            overlays=self._all_overlays(),
                            markups=self._all_markups(),
                            shapes=self._all_shapes(),
                            comments=self._all_comments(),
                            page_rotations=self._page_rotations,
                            replace_comment_xrefs=self._initial_comment_xrefs,
                            replace_markup_xrefs=self._initial_markup_xrefs,
                            inks=self._all_inks(),
                            images=self._all_images(),
                            replace_shape_xrefs=self._initial_shape_xrefs,
                            replace_ink_xrefs=self._initial_ink_xrefs,
                            password=self._pdf_password,
                            preserve_signatures=False,
                            toc_entries=(
                                self._doc.get_toc(simple=False) if self._toc_dirty else None
                            ),
                        )
                    else:
                        self._doc.save(
                            str(tmp_pdf),
                            garbage=0,
                            deflate=True,
                            encryption=pymupdf.PDF_ENCRYPT_NONE,
                        )
                    target_path = str(tmp_pdf)
                else:
                    target_path = str(self._pdf_path)

                cmd = build_lp_command(
                    cfg,
                    target_path,
                    current_page=self._page_index + 1,
                    total_pages=len(self._doc),
                )
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    timeout=30,
                )
            except Exception as exc:
                QMessageBox.warning(self, "Print Error", f"Failed to run lp:\n{exc}")
                return
            finally:
                if tmp_ctx is not None:
                    tmp_ctx.cleanup()

            if proc.returncode != 0:
                err_txt = (proc.stderr or proc.stdout or f"Exit code {proc.returncode}").strip()
                QMessageBox.warning(
                    self,
                    "Print Error",
                    f"CUPS print command failed:\n{shlex.join(cmd)}\n\n{err_txt}",
                )
                return
            job_msg = (proc.stdout or "").strip()
            self.statusBar().showMessage(
                f"Submitted to printer ({job_msg})." if job_msg else "Sent document to printer."
            )
            return

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() != QPrintDialog.DialogCode.Accepted:
            return

        doc_to_print, should_close = self._build_printable_doc()
        try:
            total = len(doc_to_print)
            from_p = max(1, printer.fromPage()) if printer.fromPage() > 0 else 1
            to_p = min(total, printer.toPage()) if printer.toPage() > 0 else total

            painter = QPainter()
            if not painter.begin(printer):
                QMessageBox.warning(self, "Print Error", "Could not start print job.")
                return
            try:
                scale = 300.0 / 72.0
                mat = pymupdf.Matrix(scale, scale)
                target_rect = printer.pageRect(QPrinter.Unit.DevicePixel)
                for p_idx in range(from_p - 1, to_p):
                    if p_idx > from_p - 1:
                        printer.newPage()
                    pix = doc_to_print[p_idx].get_pixmap(matrix=mat, alpha=False)
                    qimg = QImage(
                        pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
                    ).copy()
                    scaled = qimg.scaled(
                        target_rect.size().toSize(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    x = int((target_rect.width() - scaled.width()) / 2)
                    y = int((target_rect.height() - scaled.height()) / 2)
                    painter.drawImage(x, y, scaled)
            finally:
                painter.end()
        finally:
            if should_close:
                doc_to_print.close()
        self.statusBar().showMessage("Sent document to printer.")

    def _on_show_properties(self) -> None:
        if self._doc is None or not self._pdf_path:
            return
        props = get_document_properties(self._doc, self._pdf_path)
        dlg = DocumentPropertiesDialog(props, dark_mode=self._dark_mode, parent=self)
        dlg.exec()

    def _on_open_pdf(self) -> None:
        start_dir = self._settings.last_dir or ""
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Open PDF", start_dir, "PDF Files (*.pdf);;All Files (*)"
        )
        for p in paths:
            self.open_pdf(p)

    def _scroll_to_page(self, idx: int, y_pt: Optional[float] = None) -> None:
        if not (0 <= idx < len(self._page_canvases)):
            return
        self._page_index = idx
        target = self._page_canvases[idx]
        target.ensure_rendered()
        container = self._scroll.widget()
        page_top = (
            target.mapTo(container, QPoint(0, 0)).y()
            if container is not None and container.isAncestorOf(target)
            else target.y()
        )
        if y_pt is not None and y_pt > 0.0:
            clamped_y = (
                min(float(y_pt), float(target._page_h_pt))
                if target._page_h_pt > 0
                else float(y_pt)
            )
            scroll_y = max(0, page_top + round(clamped_y * self._zoom) - 8)
        else:
            scroll_y = max(0, page_top - 12)
        self._scroll.verticalScrollBar().setValue(scroll_y)
        self._update_controls()
        self._refresh_active_page_panel()
        self._sync_thumb_selection()

    def _on_prev_page(self) -> None:
        if self._page_index > 0:
            self._scroll_to_page(self._page_index - 1)

    def _on_next_page(self) -> None:
        if self._doc is not None and self._page_index < len(self._doc) - 1:
            self._scroll_to_page(self._page_index + 1)

    def _on_scroll_changed(self, defer_render: bool = False) -> None:
        if not self._page_canvases:
            return
        vp_top = self._scroll.verticalScrollBar().value()
        vp_h = max(100, self._scroll.viewport().height())
        vp_bot = vp_top + vp_h
        evict_top = vp_top - 2.0 * vp_h
        evict_bot = vp_bot + 2.0 * vp_h

        best_idx = self._page_index
        best_overlap = -1
        for idx, c in enumerate(self._page_canvases):
            c_top = c.y()
            c_bot = c_top + c.height()
            if c_bot < evict_top or c_top > evict_bot:
                c.release_pixmap()
            elif not defer_render and c_bot >= vp_top and c_top <= vp_bot:
                c.ensure_rendered()
            overlap = min(vp_bot, c_bot) - max(vp_top, c_top)
            if overlap > best_overlap:
                best_overlap = overlap
                best_idx = idx

        if not defer_render:
            self._scroll_prefetch_timer.start(45)

        if best_idx != self._page_index:
            self._page_index = best_idx
            self._update_controls()
            self._refresh_active_page_panel()
            self._sync_thumb_selection()

    def _prefetch_buffer_pages(self) -> None:
        if self._doc is None or not self._page_canvases:
            return
        vp_top = self._scroll.verticalScrollBar().value()
        vp_h = max(100, self._scroll.viewport().height())
        vp_bot = vp_top + vp_h
        buf_top = vp_top - vp_h
        buf_bot = vp_bot + vp_h
        for c in self._page_canvases:
            c_top = c.y()
            c_bot = c_top + c.height()
            if c_bot >= buf_top and c_top <= buf_bot:
                c.ensure_rendered()

    def _render_visible_pages_crisp(self) -> None:
        if self._doc is None or not self._page_canvases:
            return
        vp_top = self._scroll.verticalScrollBar().value()
        vp_h = max(100, self._scroll.viewport().height())
        vp_bot = vp_top + vp_h
        for c in self._page_canvases:
            c_top = c.y()
            c_bot = c_top + c.height()
            if c_bot >= vp_top and c_top <= vp_bot:
                c.ensure_rendered()
        self._scroll_prefetch_timer.start(45)

    def _apply_zoom_to_all(self, new_zoom: float) -> None:
        old_zoom = self._zoom
        min_z = round(0.35 * DEFAULT_BASE_ZOOM, 3)
        max_z = round(8.0 * DEFAULT_BASE_ZOOM, 3)
        target_zoom = max(min_z, min(max_z, round(new_zoom, 3)))
        if abs(target_zoom - old_zoom) < 1e-4:
            self._update_controls()
            return

        vbar = self._scroll.verticalScrollBar()
        hbar = self._scroll.horizontalScrollBar()
        vp_w = float(max(1, self._scroll.viewport().width()))
        vp_h = float(max(1, self._scroll.viewport().height()))
        center_y = vbar.value() + vp_h * 0.5
        center_x = hbar.value() + vp_w * 0.5

        anchor_idx = max(0, min(self._page_index, len(self._page_canvases) - 1))
        best_dist = float("inf")
        for idx, c in enumerate(self._page_canvases):
            top = float(c.y())
            bot = top + float(c.height())
            if top <= center_y <= bot:
                anchor_idx = idx
                break
            dist = top - center_y if center_y < top else center_y - bot
            if dist < best_dist:
                best_dist = dist
                anchor_idx = idx

        anchor_c = self._page_canvases[anchor_idx] if self._page_canvases else None
        rel_y = (
            (center_y - anchor_c.y()) / max(1.0, float(anchor_c.height()))
            if anchor_c is not None
            else 0.0
        )
        rel_x = (
            (center_x - anchor_c.x()) / max(1.0, float(anchor_c.width()))
            if anchor_c is not None
            else 0.5
        )

        self._zoom = target_zoom
        zoom_gen = getattr(self, "_zoom_gen", 0) + 1
        self._zoom_gen = zoom_gen

        for c in self._page_canvases:
            c.set_zoom(self._zoom, render_now=False)

        if self._pages_layout is not None:
            self._pages_layout.activate()
        if self._pages_container is not None:
            self._pages_container.adjustSize()

        def _restore_scroll(
            gen: int = zoom_gen, a_idx: int = anchor_idx, defer: bool = True
        ) -> None:
            if gen != getattr(self, "_zoom_gen", 0):
                return
            if not (0 <= a_idx < len(self._page_canvases)):
                return
            ac = self._page_canvases[a_idx]
            cur_vp_w = float(max(1, self._scroll.viewport().width()))
            cur_vp_h = float(max(1, self._scroll.viewport().height()))
            target_vy = round(ac.y() + rel_y * ac.height() - cur_vp_h * 0.5)
            target_hx = round(ac.x() + rel_x * ac.width() - cur_vp_w * 0.5)
            vb = self._scroll.verticalScrollBar()
            hb = self._scroll.horizontalScrollBar()
            vb.setValue(max(vb.minimum(), min(vb.maximum(), target_vy)))
            hb.setValue(max(hb.minimum(), min(hb.maximum(), target_hx)))
            self._on_scroll_changed(defer_render=defer)

        _restore_scroll(defer=True)
        QTimer.singleShot(0, lambda g=zoom_gen, a=anchor_idx: _restore_scroll(g, a, defer=True))
        self._zoom_render_timer.start(80)
        self._update_controls()

    def _on_zoom_combo_committed(self) -> None:
        if not self._page_canvases:
            return
        current_pct = round((self._zoom / DEFAULT_BASE_ZOOM) * 100)
        pct = self._parse_clamped_int(
            self._combo_zoom.currentText(), current_pct, 35, 800
        )
        if not re.search(r"-?\d+(?:[.,]\d+)?", self._combo_zoom.currentText()):
            self._update_controls()
            return
        self._apply_zoom_to_all(DEFAULT_BASE_ZOOM * (pct / 100.0))

    def _adjust_zoom(self, delta: float) -> None:
        if not self._page_canvases:
            return
        step_mag = max(0.15, abs(delta))
        factor = (1.0 + step_mag) if delta > 0 else (1.0 / (1.0 + step_mag))
        cur_pct = (self._zoom / DEFAULT_BASE_ZOOM) * 100.0
        target_pct = cur_pct * factor
        if target_pct > 100.0:
            target_pct = round(target_pct / 5.0) * 5.0
        else:
            target_pct = round(target_pct)
        if delta > 0 and target_pct <= round(cur_pct):
            target_pct = round(cur_pct) + 5
        elif delta < 0 and target_pct >= round(cur_pct):
            target_pct = max(35, round(cur_pct) - 5)
        target_pct = max(35, min(800, int(target_pct)))
        self._apply_zoom_to_all(DEFAULT_BASE_ZOOM * (target_pct / 100.0))

    def _on_fit_width(self) -> None:
        if self._doc is None or not self._page_canvases:
            return
        page_w = self._page_canvases[self._page_index].page_width_pt
        if page_w <= 0:
            return
        cols = 2 if (self._two_page_view and len(self._page_canvases) > 1) else 1
        avail_w = max(200, (self._scroll.viewport().width() - 48 - (16 if cols == 2 else 0)) / cols)
        self._apply_zoom_to_all(avail_w / page_w)

    def _on_fit_page(self) -> None:
        if self._doc is None or not self._page_canvases:
            return
        c = self._page_canvases[self._page_index]
        if c.page_width_pt <= 0 or c.page_height_pt <= 0:
            return
        cols = 2 if (self._two_page_view and len(self._page_canvases) > 1) else 1
        avail_w = max(200, (self._scroll.viewport().width() - 48 - (16 if cols == 2 else 0)) / cols)
        avail_h = max(200, self._scroll.viewport().height() - 36)
        self._apply_zoom_to_all(min(avail_w / c.page_width_pt, avail_h / c.page_height_pt))

    def _on_toggle_two_page(self, checked: bool) -> None:
        self._two_page_view = bool(checked)
        for tab in self._doc_tabs:
            self._relayout_pages_grid(tab.pages_layout, tab.page_canvases)
        if self._page_canvases:
            self._on_scroll_changed()
        self._save_current_settings()
        self.statusBar().showMessage(
            "Two-page facing view enabled." if checked else "Single-page view enabled."
        )

    # -------------------------------------------------------- Certificate Loading
    def _clear_active_cert(self, message: str = "No certificate loaded.") -> None:
        self._cert_info = None
        self._cert_password = ""
        self._nss_p12_bytes = None
        self._nss_p12_password = ""
        self._pkcs11_module = None
        self._pkcs11_pin = ""
        self._pkcs11_token = None
        self._win_cert_thumbprint = None
        self._lbl_cert_info.setText(message)
        self._update_stamp_preview()
        self._update_controls()

    def _display_loaded_cert(self, info: CertificateInfo) -> None:
        valid_until = info.not_after.strftime("%Y-%m-%d")
        issuer = info.issuer_cn or "Unknown Issuer"
        serial_line = f"\nID / Serial: {info.serial_number}" if info.serial_number else ""
        src_line = f"\nSource: {info.source_label}" if info.source_label else ""
        self._lbl_cert_info.setText(
            f"Signer: {info.display_name}{serial_line}\n"
            f"Issuer: {issuer}\n"
            f"Valid until: {valid_until}{src_line}"
        )
        self._update_stamp_preview()
        self._update_controls()
        self.statusBar().showMessage(f"Loaded certificate for {info.display_name}.")

    def _on_cert_source_changed(self) -> None:
        idx = self._combo_cert_source.currentIndex()
        self._cert_stack.setCurrentIndex(max(0, idx))
        self._save_current_settings()

    def _rebuild_saved_certs_combo(self, select_path: str = "") -> None:
        was_suppressed = self._suppress_save
        self._suppress_save = True
        self._combo_saved_certs.blockSignals(True)
        self._combo_saved_certs.clear()

        for entry in self._settings.saved_certs:
            name = entry.label or Path(entry.path).name
            suffix = " ★" if entry.remember_password else ""
            self._combo_saved_certs.addItem(
                f"{name} ({Path(entry.path).name}){suffix}",
                userData=entry.path,
            )

        if self._combo_saved_certs.count() == 0:
            self._combo_saved_certs.addItem(
                "No saved certificates — click Add...", userData=""
            )

        if select_path:
            idx = self._combo_saved_certs.findData(select_path)
            if idx >= 0:
                self._combo_saved_certs.setCurrentIndex(idx)

        self._combo_saved_certs.blockSignals(False)
        self._suppress_save = was_suppressed

        has_real = bool(self._combo_saved_certs.currentData())
        self._btn_remove_p12.setEnabled(has_real)

    def _saved_cert_entry(self, path: str):
        for entry in self._settings.saved_certs:
            if entry.path == path:
                return entry
        return None

    def _on_saved_cert_selected(self) -> None:
        p12_path = str(self._combo_saved_certs.currentData() or "")
        self._btn_remove_p12.setEnabled(bool(p12_path))
        if not p12_path:
            self._edit_password.clear()
            self._suppress_save = True
            self._chk_remember_pw.setChecked(True)
            self._suppress_save = False
            self._clear_active_cert()
            return

        entry = self._saved_cert_entry(p12_path)
        remember = bool(entry and entry.remember_password) if entry else True
        self._suppress_save = True
        self._chk_remember_pw.setChecked(remember)
        self._suppress_save = False

        if remember:
            stored_pw = get_cert_password(p12_path)
            if stored_pw is not None:
                self._edit_password.setText(stored_pw)
                self._load_p12_path(p12_path, stored_pw, silent=True)
                return

        self._edit_password.clear()
        self._clear_active_cert("Enter password and click Load Certificate.")

    def _on_remember_pw_toggled(self, checked: bool) -> None:
        if self._suppress_save:
            return
        p12_path = str(self._combo_saved_certs.currentData() or "")
        if not p12_path:
            return
        norm = str(Path(p12_path).resolve())
        entry = self._saved_cert_entry(norm) or self._saved_cert_entry(p12_path)
        label = (
            self._cert_info.display_name
            if (self._cert_info is not None and self._cert_info.p12_path == p12_path)
            else (entry.label if entry else Path(norm).name)
        )
        upsert_saved_cert(
            self._settings,
            path=norm,
            label=label,
            remember_password=checked,
        )
        if checked:
            if self._cert_info is not None and self._cert_info.source_type == "p12":
                save_cert_password(norm, self._cert_password)
            elif self._edit_password.text():
                save_cert_password(norm, self._edit_password.text())
        else:
            delete_cert_password(norm)
        self._save_current_settings()
        self._rebuild_saved_certs_combo(select_path=norm)

    def _try_autoload_last_cert(self) -> None:
        mode = self._settings.cert_source_mode
        if mode == "win_store" and IS_WINDOWS:
            thumb = self._settings.last_win_cert_thumbprint
            if thumb:
                idx = self._combo_win_cert.findData(thumb)
                if idx >= 0:
                    self._combo_win_cert.setCurrentIndex(idx)
                    try:
                        info = load_windows_store_cert_info(thumb)
                        self._win_cert_thumbprint = thumb
                        self._cert_info = info
                        self._display_loaded_cert(info)
                    except Exception:
                        pass
            return
        if mode == "nss" and not IS_WINDOWS:
            db_dir = self._settings.last_nss_db
            nick = self._settings.last_nss_nickname
            if db_dir and nick:
                db_idx = self._combo_nss_db.findData(db_dir)
                if db_idx >= 0:
                    self._combo_nss_db.setCurrentIndex(db_idx)
                    cert_idx = self._combo_nss_cert.findData(nick)
                    if cert_idx >= 0:
                        self._combo_nss_cert.setCurrentIndex(cert_idx)
                        try:
                            info, p12_bytes, ephem_pw = load_nss_certificate(
                                nss_dir=db_dir,
                                nickname=nick,
                                db_password="",
                            )
                            self._nss_p12_bytes = p12_bytes
                            self._nss_p12_password = ephem_pw
                            self._cert_info = info
                            self._display_loaded_cert(info)
                        except Exception:
                            pass
            return

        if mode != "p12":
            return
        last = self._settings.last_cert_path
        if not last or not Path(last).is_file():
            return

        entry = self._saved_cert_entry(last)
        remember = bool(entry and entry.remember_password)
        self._suppress_save = True
        self._chk_remember_pw.setChecked(remember)
        self._suppress_save = False

        if remember:
            stored_pw = get_cert_password(last)
            if stored_pw is not None:
                self._edit_password.setText(stored_pw)
                self._load_p12_path(last, stored_pw, silent=True)
                return

        try:
            load_certificate_info(last, "")
            self._edit_password.setText("")
            self._load_p12_path(last, "", silent=True)
            return
        except ValueError:
            label = entry.label if entry else Path(last).name
            self._clear_active_cert(
                f"Saved certificate ready: {label}\nEnter password and click Load Certificate."
            )

    def _on_browse_p12(self) -> None:
        start_dir = self._settings.last_dir or ""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Certificate",
            start_dir,
            "PKCS#12 Certificates (*.p12 *.pfx);;All Files (*)",
        )
        if not path:
            return

        norm = str(Path(path).resolve())
        upsert_saved_cert(
            self._settings,
            path=norm,
            label=Path(norm).name,
            remember_password=self._chk_remember_pw.isChecked(),
        )
        self._save_current_settings()
        self._rebuild_saved_certs_combo(select_path=norm)
        self._edit_password.clear()
        self._edit_password.setFocus()
        self._clear_active_cert("Enter password and click Load Certificate.")

    def _on_remove_saved_cert(self) -> None:
        p12_path = str(self._combo_saved_certs.currentData() or "")
        if not p12_path:
            return
        remove_saved_cert(self._settings, p12_path)
        delete_cert_password(p12_path)
        self._save_current_settings()
        self._rebuild_saved_certs_combo(select_path=self._settings.last_cert_path)
        self._edit_password.clear()
        self._clear_active_cert()

    def _load_p12_path(self, p12_path: str, password: str, silent: bool = False) -> None:
        try:
            info = load_certificate_info(p12_path, password)
        except ValueError as exc:
            self._clear_active_cert(f"Error: {exc}")
            if not silent:
                QMessageBox.warning(self, "Certificate Error", str(exc))
            return

        self._nss_p12_bytes = None
        self._nss_p12_password = ""
        self._pkcs11_module = None
        self._pkcs11_pin = ""
        self._pkcs11_token = None

        self._cert_info = info
        self._cert_password = password

        remember = self._chk_remember_pw.isChecked()
        upsert_saved_cert(
            self._settings,
            path=p12_path,
            label=info.display_name,
            remember_password=remember,
        )
        if remember:
            if not save_cert_password(str(Path(p12_path).resolve()), password):
                self.statusBar().showMessage(
                    "Note: Could not store password in system keyring."
                )
        else:
            delete_cert_password(str(Path(p12_path).resolve()))

        self._save_current_settings()
        self._rebuild_saved_certs_combo(select_path=str(Path(p12_path).resolve()))
        self._display_loaded_cert(info)

    def _on_load_certificate(self) -> None:
        p12_path = str(self._combo_saved_certs.currentData() or "").strip()
        if not p12_path:
            QMessageBox.warning(
                self,
                "No Certificate Selected",
                "Click 'Add...' to select a .p12 or .pfx file.",
            )
            return
        self._load_p12_path(p12_path, self._edit_password.text(), silent=False)

    # -------------------------------------------------------- Windows Store, NSS & PKCS#11
    def _refresh_windows_store_certs(self) -> None:
        if not IS_WINDOWS:
            return
        self._combo_win_cert.blockSignals(True)
        self._combo_win_cert.clear()
        entries = list_windows_store_certs()
        for ent in entries:
            self._combo_win_cert.addItem(ent.label, userData=ent.thumbprint)
        if self._combo_win_cert.count() == 0:
            self._combo_win_cert.addItem("No personal certificates found", userData="")
        elif self._settings.last_win_cert_thumbprint:
            self._select_combo_data(
                self._combo_win_cert, self._settings.last_win_cert_thumbprint
            )
        self._combo_win_cert.blockSignals(False)

    def _on_load_windows_cert(self) -> None:
        thumb = str(self._combo_win_cert.currentData() or "").strip()
        if not thumb:
            QMessageBox.warning(
                self,
                "Windows Certificate Store",
                "No personal certificate with a private key is selected.",
            )
            return
        try:
            info = load_windows_store_cert_info(thumb)
        except Exception as exc:
            self._clear_active_cert(f"Error: {exc}")
            QMessageBox.warning(self, "Windows Store Error", str(exc))
            return
        self._cert_password = ""
        self._nss_p12_bytes = None
        self._nss_p12_password = ""
        self._pkcs11_module = None
        self._pkcs11_pin = ""
        self._pkcs11_token = None
        self._win_cert_thumbprint = thumb
        self._cert_info = info
        self._settings.cert_source_mode = "win_store"
        self._settings.last_win_cert_thumbprint = thumb
        self._save_current_settings()
        self._display_loaded_cert(info)

    def _refresh_nss_databases(self) -> None:
        self._combo_nss_db.blockSignals(True)
        self._combo_nss_db.clear()
        for label, db_dir in find_nss_databases():
            self._combo_nss_db.addItem(label, userData=db_dir)
        if self._combo_nss_db.count() == 0:
            self._combo_nss_db.addItem("No NSS databases found", userData="")
        self._combo_nss_db.blockSignals(False)
        self._on_nss_db_changed()

    def _on_nss_db_changed(self) -> None:
        self._combo_nss_cert.clear()
        db_dir = str(self._combo_nss_db.currentData() or "")
        if not db_dir:
            return
        try:
            certs = list_nss_personal_certs(db_dir)
        except Exception as exc:
            self._combo_nss_cert.addItem(f"Error: {exc}", userData="")
            return
        if not certs:
            self._combo_nss_cert.addItem("No personal certificates found", userData="")
        else:
            for nick in certs:
                self._combo_nss_cert.addItem(nick, userData=nick)

    def _on_load_nss(self) -> None:
        db_dir = str(self._combo_nss_db.currentData() or "")
        nick = str(self._combo_nss_cert.currentData() or "")
        if not db_dir or not nick:
            QMessageBox.warning(
                self, "NSS Certificate", "No personal certificate selected."
            )
            return
        try:
            info, p12_bytes, ephem_pw = load_nss_certificate(
                nss_dir=db_dir,
                nickname=nick,
                db_password=self._edit_nss_db_pw.text(),
            )
        except Exception as exc:
            self._clear_active_cert(f"Error: {exc}")
            QMessageBox.warning(self, "NSS Certificate Error", str(exc))
            return

        self._cert_password = ""
        self._pkcs11_module = None
        self._pkcs11_pin = ""
        self._pkcs11_token = None
        self._nss_p12_bytes = p12_bytes
        self._nss_p12_password = ephem_pw
        self._cert_info = info
        self._settings.cert_source_mode = "nss"
        self._settings.last_nss_db = db_dir
        self._settings.last_nss_nickname = nick
        self._save_current_settings()
        self._display_loaded_cert(info)

    def _refresh_pkcs11_modules(self) -> None:
        self._combo_pkcs11_module.clear()
        modules = find_pkcs11_modules()
        saved_mod = self._settings.pkcs11_module_path.strip()
        if saved_mod and saved_mod not in modules:
            modules.insert(0, saved_mod)
        for mod in modules:
            self._combo_pkcs11_module.addItem(mod)
        if saved_mod:
            self._combo_pkcs11_module.setCurrentText(saved_mod)

    def _on_browse_pkcs11_module(self) -> None:
        if IS_WINDOWS:
            title = "Select PKCS#11 Library (.dll)"
            start_dir = str(Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32")
            flt = "PKCS#11 Libraries (*.dll);;All Files (*)"
        else:
            title = "Select PKCS#11 Library (.so)"
            start_dir = "/usr/lib"
            flt = "Shared Libraries (*.so);;All Files (*)"
        path, _ = QFileDialog.getOpenFileName(self, title, start_dir, flt)
        if path:
            self._combo_pkcs11_module.setCurrentText(path)
            self._save_current_settings()
            self._on_refresh_pkcs11_tokens()

    def _on_refresh_pkcs11_tokens(self) -> None:
        self._combo_pkcs11_token.clear()
        mod = self._combo_pkcs11_module.currentText().strip()
        if not mod:
            return
        try:
            tokens = list_pkcs11_tokens(mod)
        except Exception as exc:
            QMessageBox.warning(self, "PKCS#11 Error", str(exc))
            return
        if not tokens:
            self._combo_pkcs11_token.addItem("No tokens detected", userData="")
        else:
            for tok in tokens:
                self._combo_pkcs11_token.addItem(tok, userData=tok)

    def _on_load_pkcs11(self) -> None:
        mod = self._combo_pkcs11_module.currentText().strip()
        if not mod:
            QMessageBox.warning(
                self, "PKCS#11", "Select or enter a PKCS#11 library (.so) path."
            )
            return
        token = str(self._combo_pkcs11_token.currentData() or "").strip() or None
        pin = self._edit_pkcs11_pin.text()
        try:
            info = load_pkcs11_cert_info(
                module_path=mod,
                pin=pin,
                token_label=token,
            )
        except Exception as exc:
            self._clear_active_cert(f"Error: {exc}")
            QMessageBox.warning(self, "Smartcard Error", str(exc))
            return

        self._cert_password = ""
        self._nss_p12_bytes = None
        self._nss_p12_password = ""
        self._pkcs11_module = mod
        self._pkcs11_pin = pin
        self._pkcs11_token = token
        self._cert_info = info
        self._settings.cert_source_mode = "pkcs11"
        self._settings.pkcs11_token_label = token or ""
        self._save_current_settings()
        self._display_loaded_cert(info)

    # -------------------------------------------------------- Signature Inspector
    def _clear_inspector_cards(self) -> None:
        while self._insp_cards_layout.count() > 1:
            item = self._insp_cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    @staticmethod
    def _build_signature_card(
        item: SignatureInspection, dark: bool = False, factor: float = 1.2
    ) -> QFrame:
        card = QFrame()
        card.setFrameShape(QFrame.Shape.StyledPanel)
        if dark:
            card.setStyleSheet(
                "QFrame { background: #1e1e20; border: 1px solid #2e2e32; "
                "border-radius: 8px; padding: 6px; }"
            )
            badge_colors = {
                "valid": ("#14532d", "#86efac"),
                "warning": ("#78350f", "#fcd34d"),
                "invalid": ("#7f1d1d", "#fca5a5"),
            }
            bg, fg = badge_colors.get(item.status_level, ("#2e2e32", "#e4e4e7"))
            body_fg = "#e4e4e7"
            detail_fg = "#a1a1aa"
        else:
            card.setStyleSheet(
                "QFrame { background: #ffffff; border: 1px solid #cbd5e1; "
                "border-radius: 8px; padding: 6px; }"
            )
            badge_colors = {
                "valid": ("#dcfce7", "#166534"),
                "warning": ("#fef3c7", "#92400e"),
                "invalid": ("#fee2e2", "#991b1b"),
            }
            bg, fg = badge_colors.get(item.status_level, ("#e2e8f0", "#334155"))
            body_fg = "#1e293b"
            detail_fg = "#475569"

        card_px = round(12.5 * factor)
        detail_px = round(11.5 * factor)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        badge = QLabel(item.status_label)
        badge.setWordWrap(True)
        badge.setStyleSheet(
            f"background: {bg}; color: {fg}; font-weight: bold; "
            f"font-size: {card_px}px; border-radius: 4px; padding: 3px 6px; border: none;"
        )
        lay.addWidget(badge)

        body = QLabel(
            f"<b>{html.escape(str(item.field_name))}</b><br>"
            f"<b>Signer:</b> {html.escape(str(item.signer_cn))}<br>"
            f"<b>Issuer:</b> {html.escape(str(item.issuer_cn))}<br>"
            f"<b>Date:</b> {html.escape(str(item.signing_time))}<br>"
            f"<b>Algorithm:</b> {html.escape(str(item.md_algorithm))} ({html.escape(str(item.subfilter))})<br>"
            f"<span style='color:{detail_fg}; font-size:{detail_px}px;'>{html.escape(str(item.details))}</span>"
        )
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setStyleSheet(f"border: none; font-size: {card_px}px; color: {body_fg};")
        lay.addWidget(body)
        return card

    def _refresh_signature_inspector(self, allow_fetching: bool = False) -> None:
        self._clear_inspector_cards()
        if not self._pdf_path:
            self._tabs.setTabText(self._inspector_tab_idx, "Signatures (0)")
            self._lbl_insp_summary.setText("Open a PDF to inspect existing signatures.")
            return

        try:
            if allow_fetching and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                items = run_with_progress(
                    self,
                    "Verifying Signatures",
                    "Checking cryptographic integrity and online OCSP/CRL revocation status...",
                    lambda: inspect_pdf_signatures(
                        self._pdf_path,
                        allow_fetching=True,
                        password=self._pdf_password,
                    ),
                    dark_mode=self._dark_mode,
                )
            else:
                items = inspect_pdf_signatures(
                    self._pdf_path,
                    allow_fetching=allow_fetching,
                    password=self._pdf_password,
                )
        except Exception as exc:
            self._tabs.setTabText(self._inspector_tab_idx, "Signatures (?)")
            self._lbl_insp_summary.setText(f"Could not inspect signatures: {exc}")
            return

        self._tabs.setTabText(self._inspector_tab_idx, f"Signatures ({len(items)})")
        if not items:
            self._lbl_insp_summary.setText(
                "No digital signatures found in this PDF."
            )
            return

        intact_count = sum(1 for i in items if i.intact)
        self._lbl_insp_summary.setText(
            f"Found {len(items)} signature(s) — {intact_count} intact."
        )
        scale_key = str(self._combo_ui_scale.currentData() or "compact")
        factor = UI_SCALES.get(scale_key, UI_SCALES["compact"])[1]
        for item in items:
            card = self._build_signature_card(item, dark=self._dark_mode, factor=factor)
            self._insp_cards_layout.insertWidget(
                self._insp_cards_layout.count() - 1, card
            )

    # -------------------------------------------------------- Image & Signing
    def _on_browse_image(self) -> None:
        start_dir = self._settings.last_dir or ""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Signature Image",
            start_dir,
            "Images (*.png *.jpg *.jpeg *.webp);;All Files (*)",
        )
        if path:
            self._sig_image_path = path
            self._edit_image.setText(Path(path).name)
            self._on_appearance_changed()

    def _on_draw_signature_image(self) -> None:
        dlg = SignaturePadDialog(dark_mode=self._dark_mode, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        raw = dlg.png_bytes()
        if not raw:
            return
        sig_dir = get_config_path().parent
        sig_dir.mkdir(parents=True, exist_ok=True)
        out_png = sig_dir / "drawn_signature.png"
        out_png.write_bytes(raw)
        self._sig_image_path = str(out_png)
        self._edit_image.setText(out_png.name)
        self._on_appearance_changed()
        self.statusBar().showMessage("Attached drawn handwritten signature.")

    def _on_clear_image(self) -> None:
        self._sig_image_path = None
        self._edit_image.clear()
        self._on_appearance_changed()

    def _clear_all_signature_boxes(self) -> None:
        self._syncing_boxes = True
        for c in self._page_canvases:
            c.set_signature_rect_pt(None)
        self._syncing_boxes = False
        self._sig_page_index = None
        self._sig_field_name = None
        self._lbl_box_info.setText(
            "Switch to Sign in the left bar and drag on any page to place your signature."
        )
        self._update_controls()

    def _on_prescribed_sig_clicked(self, page_idx: int, sf: SigFieldInfo) -> None:
        if not (0 <= page_idx < len(self._page_canvases)):
            return
        self._syncing_boxes = True
        for i, c in enumerate(self._page_canvases):
            if i != page_idx and c.get_signature_rect_pt() is not None:
                c.set_signature_rect_pt(None)
        self._syncing_boxes = False

        self._sig_page_index = page_idx
        self._page_index = page_idx
        self._sig_field_name = sf.field_name
        self._tabs.setTabVisible(self._fill_tab_idx, False)
        self._tabs.setTabVisible(self._sign_tab_idx, True)
        self._tabs.setTabVisible(self._inspector_tab_idx, True)
        self._tabs.tabBar().setVisible(True)
        self._tabs.setCurrentIndex(self._sign_tab_idx)
        self._sign_action_group.setVisible(True)
        self._set_side_panel_open(True)

        x0, y0, x1, y1 = sf.rect_pt
        w_pt = abs(x1 - x0)
        h_pt = abs(y1 - y0)
        self._lbl_box_info.setText(
            f"Prescribed box '{sf.field_name}' (Page {page_idx + 1}, {w_pt:.0f} × {h_pt:.0f} pt)"
        )
        self._update_controls()

        if self._cert_info is not None:
            self.statusBar().showMessage(
                f"Prescribed box '{sf.field_name}' selected — adjust style & click Sign & Save PDF when ready."
            )
        else:
            self.statusBar().showMessage(
                f"Prescribed box '{sf.field_name}' selected — load a certificate in the Sign tab to sign."
            )

    def _on_box_changed(self, page_idx: int, rect: object) -> None:
        if self._syncing_boxes:
            return

        if rect is not None:
            self._syncing_boxes = True
            for i, c in enumerate(self._page_canvases):
                if i != page_idx and c.get_signature_rect_pt() is not None:
                    c.set_signature_rect_pt(None)
            self._syncing_boxes = False
            self._sig_page_index = page_idx
            self._page_index = page_idx
            self._sig_field_name = self._page_canvases[page_idx].get_active_sig_field_name()

            x0, y0, x1, y1 = rect  # type: ignore[misc]
            w_pt = x1 - x0
            h_pt = y1 - y0
            w_mm = w_pt * 25.4 / 72.0
            h_mm = h_pt * 25.4 / 72.0
            if self._sig_field_name:
                self._lbl_box_info.setText(
                    f"Prescribed box '{self._sig_field_name}' (Page {page_idx + 1}, {w_pt:.0f} × {h_pt:.0f} pt)"
                )
            else:
                self._lbl_box_info.setText(
                    f"Page {page_idx + 1} box: {w_pt:.0f} × {h_pt:.0f} pt ({w_mm:.1f} × {h_mm:.1f} mm)\n"
                    "Drag inside box to move; drag corner to resize."
                )
        else:
            if self._sig_page_index == page_idx:
                self._sig_page_index = None
                self._sig_field_name = None
            if self._sig_page_index is None:
                self._lbl_box_info.setText(
                    "Switch to Sign in the left bar and drag on any page to place your signature."
                )
        self._update_controls()

    def _on_sign_pdf(self) -> None:
        if self._doc is None or self._pdf_path is None or self._cert_info is None:
            return
        for c in self._page_canvases:
            c.commit_active_editors()
        vis_rect = self._active_sig_rect()
        if vis_rect is None or self._sig_page_index is None:
            return

        target_page = self._sig_page_index
        src = Path(self._pdf_path)
        suggested = str(src.with_name(f"{src.stem}_signed.pdf"))
        out_path, _ = QFileDialog.getSaveFileName(
            self, "Save Signed PDF", suggested, "PDF Files (*.pdf)"
        )
        if not out_path:
            return
        if not out_path.lower().endswith(".pdf"):
            out_path += ".pdf"

        stamp_cfg = self._build_stamp_config()
        tsa_preset = str(self._combo_tsa.currentData() or "none")
        tsa_url = resolve_tsa_url(tsa_preset, self._edit_tsa.text())
        embed_ltv = bool(tsa_url and self._chk_ltv.isChecked())

        saved_view_rot = self._view_rotation
        if saved_view_rot:
            pw = float(self._doc[target_page].rect.width)
            ph = float(self._doc[target_page].rect.height)
            x0, y0, x1, y1 = vis_rect
            for _ in range((4 - (saved_view_rot // 90)) % 4):
                nx0, ny0 = ph - y1, x0
                nx1, ny1 = ph - y0, x1
                x0, y0, x1, y1 = nx0, ny0, nx1, ny1
                pw, ph = ph, pw
            vis_rect = (x0, y0, x1, y1)

        def _do_sign_work() -> str:
            with tempfile.TemporaryDirectory(prefix="pdf-fill-") as tmp_dir:
                effective_input = self._pdf_path
                assert effective_input is not None
                if self._has_pending_edits():
                    filled_tmp = str(Path(tmp_dir) / "filled.pdf")
                    apply_form_and_overlays_to_pdf(
                        input_pdf_path=effective_input,
                        output_pdf_path=filled_tmp,
                        form_values=self._form_values,
                        overlays=self._all_overlays(),
                        markups=self._all_markups(),
                        shapes=self._all_shapes(),
                        comments=self._all_comments(),
                        page_rotations=self._page_rotations,
                        replace_comment_xrefs=self._initial_comment_xrefs,
                        replace_markup_xrefs=self._initial_markup_xrefs,
                        inks=self._all_inks(),
                        images=self._all_images(),
                        replace_shape_xrefs=self._initial_shape_xrefs,
                        replace_ink_xrefs=self._initial_ink_xrefs,
                        password=self._pdf_password,
                        toc_entries=(self._doc.get_toc(simple=False) if self._toc_dirty else None),
                    )
                    effective_input = filled_tmp

                assert self._cert_info is not None
                if self._cert_info.source_type == "win_store":
                    return sign_pdf(
                        input_pdf_path=effective_input,
                        output_pdf_path=out_path,
                        page_index=target_page,
                        vis_rect=vis_rect,
                        stamp_config=stamp_cfg,
                        tsa_url=tsa_url,
                        windows_cert_thumbprint=self._win_cert_thumbprint,
                        embed_ltv=embed_ltv,
                        existing_field_name=self._sig_field_name,
                        pdf_password=self._pdf_password,
                    )
                if self._cert_info.source_type == "nss":
                    return sign_pdf(
                        input_pdf_path=effective_input,
                        output_pdf_path=out_path,
                        password=self._nss_p12_password,
                        page_index=target_page,
                        vis_rect=vis_rect,
                        stamp_config=stamp_cfg,
                        tsa_url=tsa_url,
                        p12_bytes=self._nss_p12_bytes,
                        embed_ltv=embed_ltv,
                        existing_field_name=self._sig_field_name,
                        pdf_password=self._pdf_password,
                    )
                if self._cert_info.source_type == "pkcs11":
                    return sign_pdf(
                        input_pdf_path=effective_input,
                        output_pdf_path=out_path,
                        page_index=target_page,
                        vis_rect=vis_rect,
                        stamp_config=stamp_cfg,
                        tsa_url=tsa_url,
                        pkcs11_module=self._pkcs11_module,
                        pkcs11_pin=self._pkcs11_pin,
                        pkcs11_token_label=self._pkcs11_token,
                        embed_ltv=embed_ltv,
                        existing_field_name=self._sig_field_name,
                        pdf_password=self._pdf_password,
                    )
                return sign_pdf(
                    input_pdf_path=effective_input,
                    output_pdf_path=out_path,
                    p12_path=self._cert_info.p12_path,
                    password=self._cert_password,
                    page_index=target_page,
                    vis_rect=vis_rect,
                    stamp_config=stamp_cfg,
                    tsa_url=tsa_url,
                    embed_ltv=embed_ltv,
                    existing_field_name=self._sig_field_name,
                    pdf_password=self._pdf_password,
                )

        try:
            if saved_view_rot:
                self._on_rotate_view(0, absolute=True)
            use_async = (
                os.environ.get("QT_QPA_PLATFORM") != "offscreen"
                and (
                    bool(tsa_url)
                    or embed_ltv
                    or self._cert_info.source_type in ("pkcs11", "win_store")
                )
            )
            if use_async:
                field_name = run_with_progress(
                    self,
                    "Signing PDF",
                    "Applying cryptographic signature and timestamp...",
                    _do_sign_work,
                    dark_mode=self._dark_mode,
                )
            else:
                field_name = _do_sign_work()
        except Exception as exc:
            QMessageBox.critical(self, "Signing Failed", f"Could not sign PDF:\n{exc}")
            return
        finally:
            if saved_view_rot:
                self._on_rotate_view(saved_view_rot, absolute=True)

        self._save_current_settings()
        self.statusBar().showMessage(f"Signed successfully ({field_name}): {out_path}")
        reply = QMessageBox.question(
            self,
            "PDF Signed",
            f"PDF signed successfully!\n\nField: {field_name}\nSaved to: {out_path}\n\n"
            "Open the signed PDF in the viewer now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.open_pdf(out_path)
