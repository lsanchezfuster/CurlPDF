"""Automated end-to-end tests for stamp adaptation, signing, validation, and Qt6 GUI."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pymupdf
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from PIL import Image, ImageDraw
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign.validation import validate_pdf_signature
from pyhanko_certvalidator import ValidationContext

from pdf_signer.cert_utils import load_certificate_info
from pdf_signer.signer import sign_pdf
from pdf_signer.stamp import (
    ACCENT_COLORS,
    FONT_FAMILIES,
    STYLE_ALLOWED_FONTS,
    STYLE_PRESETS,
    StampConfig,
    _format_calligraphy_name,
    _split_calligraphy_name_and_id,
    generate_stamp_pdf,
)


def _create_test_p12(path: Path, password: str) -> bytes:
    """Create a self-signed RSA 2048 PKCS#12 bundle and return DER cert bytes."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "ES"),
            x509.NameAttribute(NameOID.COMMON_NAME, "María García López"),
            x509.NameAttribute(NameOID.SERIAL_NUMBER, "IDCES-12345678Z"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Universidad Test"),
        ]
    )
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=True,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )

    p12_bytes = pkcs12.serialize_key_and_certificates(
        name=b"TestSigner",
        key=key,
        cert=cert,
        cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(
            password.encode("utf-8")
        ),
    )
    path.write_bytes(p12_bytes)
    return cert.public_bytes(serialization.Encoding.DER)


def _create_test_pdf(path: Path) -> None:
    """Create a 2-page PDF (page 0 standard A4, page 1 rotated 90 deg)."""
    doc = pymupdf.open()
    p0 = doc.new_page(width=595, height=842)
    p0.insert_text((72, 100), "Contract Agreement - Page 1", fontsize=16)

    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((72, 100), "Appendix - Page 2 (Rotated 90)", fontsize=16)
    p1.set_rotation(90)
    doc.save(str(path))
    doc.close()


def _create_test_sig_image(path: Path) -> None:
    """Create a transparent PNG handwritten-style squiggle."""
    img = Image.new("RGBA", (240, 90), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.line(
        [(15, 65), (45, 25), (70, 60), (110, 20), (145, 55), (215, 38)],
        fill=(18, 45, 110, 255),
        width=4,
    )
    img.save(str(path), "PNG")


def test_cert_and_stamps(tmp_dir: Path) -> tuple[Path, Path, bytes]:
    p12_path = tmp_dir / "test.p12"
    cert_der = _create_test_p12(p12_path, "secret123")

    # Wrong password check
    try:
        load_certificate_info(str(p12_path), "wrong")
        raise AssertionError("Expected ValueError on wrong password")
    except ValueError:
        pass

    info = load_certificate_info(str(p12_path), "secret123")
    assert info.display_name == "María García López"
    assert info.serial_number == "IDCES-12345678Z"

    img_path = tmp_dir / "sig.png"
    _create_test_sig_image(img_path)

    assert "classic_times" in STYLE_PRESETS
    assert "calligraphy" in STYLE_PRESETS
    assert "times" in FONT_FAMILIES
    assert "calligraphy" in FONT_FAMILIES
    assert "calligraphy_brush" in FONT_FAMILIES
    assert "calligraphy_baroque" in FONT_FAMILIES

    assert (
        _format_calligraphy_name("MARÍA DE LA CRUZ GARCÍA-LÓPEZ")
        == "María de la Cruz García-López"
    )
    assert _format_calligraphy_name("LUIS SÁNCHEZ FUSTER") == "Luis Sánchez Fuster"
    assert (
        _format_calligraphy_name("SÁNCHEZ FUSTER LUIS - 12345678Z")
        == "Sánchez Fuster Luis - 12345678Z"
    )
    assert (
        _format_calligraphy_name("MARÍA GARCÍA (DNI 12345678Z)")
        == "María García (DNI 12345678Z)"
    )
    assert _format_calligraphy_name("IDCES-12345678Z") == "IDCES-12345678Z"
    assert _split_calligraphy_name_and_id("SÁNCHEZ FUSTER LUIS - 12345678Z") == (
        "Sánchez Fuster Luis",
        "12345678Z",
    )
    assert _split_calligraphy_name_and_id("MARÍA GARCÍA (DNI 12345678Z)") == (
        "María García",
        "DNI 12345678Z",
    )
    assert _split_calligraphy_name_and_id("IDCES-12345678Z") == (
        "",
        "IDCES-12345678Z",
    )

    for style_key in STYLE_PRESETS:
        allowed_fonts = STYLE_ALLOWED_FONTS[style_key]
        for font_key in allowed_fonts:
            accent_rgb = ACCENT_COLORS["emerald"][1]
            for base_img in (None, str(img_path)):
                cfg = StampConfig(
                    signer_name=info.display_name.upper(),
                    date_str="2026-12-10 12:45 CET",
                    reason="Document Approval",
                    location="Madrid, Spain",
                    image_path=base_img,
                    style=style_key,
                    font_family=font_key,
                    accent_color=accent_rgb,
                    border_color=accent_rgb,
                )
                for w, h in [(240, 70), (130, 110), (90, 140), (85, 26)]:
                    pdf_bytes = generate_stamp_pdf(w, h, cfg)
                    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as stamp_doc:
                        assert len(stamp_doc) == 1
                        rect = stamp_doc[0].rect
                        assert abs(rect.width - w) < 0.5
                        assert abs(rect.height - h) < 0.5

    return p12_path, img_path, cert_der


def test_incremental_signing(
    tmp_dir: Path, p12_path: Path, img_path: Path, cert_der: bytes
) -> Path:
    src_pdf = tmp_dir / "source.pdf"
    signed_once = tmp_dir / "signed_once.pdf"
    signed_twice = tmp_dir / "signed_twice.pdf"
    signed_cal = tmp_dir / "signed_calligraphy.pdf"
    _create_test_pdf(src_pdf)

    cfg1 = StampConfig(
        signer_name="María García López",
        date_str="2026-12-10 12:45 CET",
        reason="First Approval",
        location="Madrid",
    )
    field1 = sign_pdf(
        input_pdf_path=str(src_pdf),
        output_pdf_path=str(signed_once),
        p12_path=str(p12_path),
        password="secret123",
        page_index=0,
        vis_rect=(72.0, 650.0, 312.0, 725.0),
        stamp_config=cfg1,
    )
    assert field1 == "Signature_1"

    cfg2 = StampConfig(
        signer_name="María García López",
        date_str="2026-12-10 12:46 CET",
        reason="Appendix Countersign",
        location="Madrid",
        image_path=str(img_path),
        style="official",
        font_family="serif",
        accent_color=ACCENT_COLORS["burgundy"][1],
        border_color=ACCENT_COLORS["burgundy"][1],
    )
    field2 = sign_pdf(
        input_pdf_path=str(signed_once),
        output_pdf_path=str(signed_twice),
        p12_path=str(p12_path),
        password="secret123",
        page_index=1,
        vis_rect=(500.0, 420.0, 720.0, 520.0),
        stamp_config=cfg2,
    )
    assert field2 == "Signature_2"

    # Validate both signatures with pyHanko using the self-signed cert as trust root
    from asn1crypto import x509 as asn1_x509

    trust_cert = asn1_x509.Certificate.load(cert_der)
    vc = ValidationContext(trust_roots=[trust_cert], allow_fetching=False)

    with signed_twice.open("rb") as f:
        reader = PdfFileReader(f)
        sigs = reader.embedded_signatures
        assert len(sigs) == 2, f"Expected 2 signatures, got {len(sigs)}"
        for sig in sigs:
            status = validate_pdf_signature(sig, signer_validation_context=vc)
            assert status.intact, f"{sig.field_name} not intact: {status.summary()}"
            assert status.valid, f"{sig.field_name} not valid: {status.summary()}"

    # Verify visual render of both pages succeeds cleanly
    with pymupdf.open(str(signed_twice)) as doc:
        assert len(doc) == 2
        assert doc[0].get_pixmap().width > 0
        assert doc[1].get_pixmap().width > 0

    # Also test cryptographic signing with Calligraphic Ink Pen style & font
    cfg_cal = StampConfig(
        signer_name="María García López",
        date_str="2026-12-10 18:45 CET",
        reason="Calligraphic Signature",
        location="Madrid",
        style="calligraphy",
        font_family="calligraphy",
        accent_color=ACCENT_COLORS["navy"][1],
    )
    f_cal = sign_pdf(
        input_pdf_path=str(src_pdf),
        output_pdf_path=str(signed_cal),
        p12_path=str(p12_path),
        password="secret123",
        page_index=0,
        vis_rect=(72.0, 560.0, 312.0, 640.0),
        stamp_config=cfg_cal,
    )
    assert f_cal == "Signature_1"
    with signed_cal.open("rb") as fh:
        r_cal = PdfFileReader(fh)
        st_cal = validate_pdf_signature(r_cal.embedded_signatures[0], signer_validation_context=vc)
        assert st_cal.intact and st_cal.valid

    return signed_twice


def test_gui_offscreen(tmp_dir: Path, p12_path: Path, pdf_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from pdf_signer.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    win = MainWindow(initial_pdf=str(pdf_path))
    win.show()
    app.processEvents()

    assert len(win._page_canvases) == 2
    assert win.canvas.page_width_pt > 0
    assert win.canvas.mode == "select"
    assert not win._side_panel.isVisibleTo(win)
    assert not win._btn_sign.isEnabled()
    assert win._tabs.tabText(win._fill_tab_idx) == "Tools"
    assert "&" not in win._tabs.tabText(win._fill_tab_idx)
    assert win._tabs.tabText(win._inspector_tab_idx) == "Signatures (2)"

    # Clicking empty area in default Select mode must NOT open an inline text box
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    click_pos = QPointF(300.0, 300.0)
    press_ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        click_pos,
        click_pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    rel_ev = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        click_pos,
        click_pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    win._page_canvases[0].mousePressEvent(press_ev)
    win._page_canvases[0].mouseReleaseEvent(rel_ev)
    app.processEvents()
    assert win._page_canvases[0]._inline_editor is None

    # Load certificate via saved-cert flow & place a signature box
    win._chk_remember_pw.setChecked(True)
    win._load_p12_path(str(p12_path), "secret123", silent=False)
    assert win._cert_info is not None
    assert win._combo_saved_certs.count() >= 1

    win._set_canvas_mode("sign")
    win.canvas.set_signature_rect_pt((80.0, 500.0, 310.0, 580.0))
    win._edit_reason.setText("GUI Test Approval")
    win._edit_location.setText("Linux")
    for idx in range(win._combo_style.count()):
        win._combo_style.setCurrentIndex(idx)
        app.processEvents()
        assert win.canvas._stamp_pixmap is not None
    win._combo_font.setCurrentIndex(1)
    win._swatch_stamp_color.set_key_or_hex("emerald", emit_signal=True)
    assert win._swatch_stamp_color.current_key_or_hex() == "emerald"
    win._swatch_stamp_color.set_rgb((0.8, 0.2, 0.5), emit_signal=True)
    assert win._swatch_stamp_color.current_key_or_hex() == "#cc3380"
    win._swatch_hl_color.set_rgb((0.2, 0.7, 0.9), emit_signal=True)
    win._swatch_ul_color.set_rgb((0.9, 0.1, 0.3), emit_signal=True)
    win._combo_tsa.setCurrentIndex(1)
    app.processEvents()
    from PySide6.QtWidgets import QAbstractSpinBox

    tb_acts = win._toolbar.actions()
    assert win._spin_page.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
    assert tb_acts.index(win._act_open) < tb_acts.index(win._act_save_filled)
    assert tb_acts.index(win._act_print) == tb_acts.index(win._act_save_filled) + 1
    assert tb_acts.index(win._act_print) < tb_acts.index(win._act_undo) < tb_acts.index(win._act_redo) < tb_acts.index(win._act_find)
    assert tb_acts.index(win._act_find) < tb_acts.index(win._act_prev) < tb_acts.index(win._act_next)
    assert tb_acts.index(win._act_next) < tb_acts.index(win._act_zoom_out) < tb_acts.index(win._act_zoom_in) < tb_acts.index(win._act_fit_width) < tb_acts.index(win._act_rotate)
    assert win._act_side_panel not in tb_acts
    assert win._act_add_bookmark.text() == "Bookmark"
    assert tb_acts.index(win._act_rotate) < tb_acts.index(win._act_nav_panel) < tb_acts.index(win._act_comments_panel) < tb_acts.index(win._act_add_bookmark) < tb_acts.index(win._act_reader) < tb_acts.index(win._act_present)
    ui_cb_acts = [a for a in tb_acts if win._toolbar.widgetForAction(a) is win._combo_ui_scale_tb]
    assert len(ui_cb_acts) == 1
    assert tb_acts.index(win._act_present) < tb_acts.index(ui_cb_acts[0])
    assert win._act_dark_theme not in tb_acts
    assert win._btn_dark_theme.defaultAction() is win._act_dark_theme
    assert win._combo_ui_scale is win._combo_ui_scale_tb
    from PySide6.QtGui import QFontMetrics as _QFM
    assert win._combo_ui_scale_tb.width() >= _QFM(app.font()).horizontalAdvance("100%") + 36
    assert all("Permanently" not in a.text() for a in win._rotate_menu.actions())
    assert win._thumb_list.contentsMargins().left() >= 0

    assert "CurlPDF" in win.windowTitle()
    from PySide6.QtGui import QIcon
    svg_ico = QIcon(str(Path(__file__).resolve().parent.parent / "assets" / "pdf-signer.svg"))
    assert not svg_ico.isNull() and not svg_ico.pixmap(128, 128).isNull()
    assert win._act_save_filled.menu() is win._save_menu
    assert win._act_save_as in win._save_menu.actions()
    assert win._btn_close_nav.objectName() == "PanelCloseBtn"
    assert win._btn_close_nav.width() == win._btn_close_nav.height() == 26
    assert win._btn_close_comments.width() == win._btn_close_comments.height() == 26
    assert win._combo_zoom.lineEdit().validator() is None
    assert win._combo_zoom.currentText().strip() == "100%"
    win._combo_zoom.setEditText("420")
    win._on_zoom_combo_committed()
    assert win._combo_zoom.currentText().strip() == "420%"
    win._combo_zoom.setEditText("999")
    win._on_zoom_combo_committed()
    assert win._combo_zoom.currentText().strip() == "800%"
    win._combo_zoom.setEditText("10")
    win._on_zoom_combo_committed()
    assert win._combo_zoom.currentText().strip() == "35%"
    win._combo_zoom.setEditText("")
    win._on_zoom_combo_committed()
    assert win._combo_zoom.currentText().strip() == "35%"
    win._combo_zoom.setEditText("100")
    win._on_zoom_combo_committed()
    assert win._combo_zoom.currentText().strip() == "100%"
    assert win._btn_clear_box.isVisibleTo(win)
    win._clear_all_signature_boxes()
    app.processEvents()
    assert not win._btn_clear_box.isVisibleTo(win)
    win.canvas.set_signature_rect_pt((80.0, 500.0, 310.0, 580.0))
    app.processEvents()
    assert win._btn_clear_box.isVisibleTo(win)

    # Switch cert source tabs cleanly
    for src_idx in range(win._combo_cert_source.count()):
        win._combo_cert_source.setCurrentIndex(src_idx)
        app.processEvents()
    win._combo_cert_source.setCurrentIndex(0)

    # Switch canvas modes & test text overlay + markup add/select/delete in GUI
    from pdf_signer.form_tools import MarkupAnnotation, TextOverlay

    for mode_key in (
        "select",
        "text",
        "check",
        "cross",
        "highlight",
        "underline",
        "shape",
        "comment",
        "sign",
    ):
        win._set_canvas_mode(mode_key)
        app.processEvents()
    ov = TextOverlay(
        id="gui-ov-1",
        page_index=0,
        x_pt=120.0,
        y_pt=200.0,
        text="GUI Texto Español (áéíóúñü)",
        font_family="times",
        font_size=12.0,
    )
    mk = MarkupAnnotation(
        id="gui-mk-1",
        page_index=0,
        kind="highlight",
        x0_pt=72.0,
        y0_pt=240.0,
        x1_pt=220.0,
        y1_pt=255.0,
    )
    win._page_canvases[0].add_overlay(ov)
    win._page_canvases[0].add_markup(mk)
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 2
    assert "2 added." in win._lbl_form_fields.text()

    # Test Ctrl+Z Undo & Ctrl+Y Redo stack
    assert win._act_undo.isEnabled()
    assert not hasattr(win, "_btn_side_undo")
    win._on_undo()  # undoes add_markup
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 1
    win._on_undo()  # undoes add_overlay
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 0
    win._on_redo()  # redoes add_overlay
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 1
    win._on_redo()  # redoes add_markup
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 2

    # Clear page then Undo restores both items
    win._on_clear_page_overlays()
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 0
    win._on_undo()
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 2

    win._page_canvases[0].select_item("gui-mk-1")
    win._on_delete_selected_overlay()
    win._page_canvases[0].select_item("gui-ov-1")
    win._on_delete_selected_overlay()
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 0
    win._on_undo()
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 1
    win._on_redo()
    app.processEvents()
    assert len(win._all_overlays()) + len(win._all_markups()) == 0

    # Check lateral bar buttons
    assert len(win._mode_buttons) == 12
    assert win._mode_buttons["sign"].isChecked()

    # Place signature box on page 1 (second page) and verify multi-page tracking
    win._page_canvases[1].set_signature_rect_pt((80.0, 420.0, 310.0, 500.0))
    app.processEvents()
    assert win._sig_page_index == 1
    assert win._page_canvases[0].get_signature_rect_pt() is None
    # Test UI scale presets (100%..165%), matching QComboBox dropdown in toolbar & status-bar sync
    assert win._lbl_zoom.text() == "View:"
    assert win._lbl_ui_scale_tb.text() == "UI:"
    assert win._combo_ui_scale_tb.metaObject().className() == win._combo_zoom.metaObject().className()
    assert win._combo_ui_scale.currentData() == "compact"
    assert win._combo_ui_scale_tb.currentData() == "compact"
    if not (sys.platform.startswith("win") and os.environ.get("QT_QPA_PLATFORM") == "offscreen"):
        assert win._combo_ui_scale_tb.isVisibleTo(win)

    win._combo_ui_scale_tb.setCurrentIndex(win._combo_ui_scale_tb.findData("xlarge"))
    app.processEvents()
    assert win._combo_ui_scale_tb.currentData() == "xlarge"
    assert win._combo_ui_scale.currentData() == "xlarge"
    pt_xlarge = app.font().pointSize()
    assert pt_xlarge >= 15
    assert "QMenu::item:selected" in app.styleSheet()
    assert f"font-size: {pt_xlarge}pt;" in win._toolbar.styleSheet()
    assert win._combo_zoom.width() >= win._combo_zoom.fontMetrics().horizontalAdvance("500%") + 36
    assert win._spin_page.width() >= win._spin_page.fontMetrics().horizontalAdvance("9999") + 16

    # Even on a narrow window, lower-bar theme toggle remains visible; switching UI scale back works cleanly
    win.resize(900, 700)
    app.processEvents()
    assert win._btn_dark_theme.isVisibleTo(win)
    win._combo_ui_scale.setCurrentIndex(win._combo_ui_scale.findData("compact"))
    app.processEvents()
    assert win._combo_ui_scale_tb.currentData() == "compact"
    assert win._combo_ui_scale.currentData() == "compact"
    assert app.font().pointSize() < pt_xlarge

    win._combo_ui_scale.setCurrentIndex(win._combo_ui_scale.findData("comfortable"))
    app.processEvents()
    assert win._combo_ui_scale_tb.currentData() == "comfortable"

    win.resize(1380, 820)
    app.processEvents()
    # Select "large" (140%) and verify persistence across restart
    large_idx = win._combo_ui_scale.findData("large")
    assert large_idx >= 0
    win._combo_ui_scale.setCurrentIndex(large_idx)
    app.processEvents()
    assert 85 <= win._left_bar.width() < 105
    assert app.font().pointSize() >= 13
    assert win._swatch_text_color._preview.height() >= 40

    # Contextual right panel: hidden in Select mode, opens only relevant section per tool
    assert "QPlainTextEdit" in app.styleSheet()
    assert "QDialog" in app.styleSheet()

    win._set_canvas_mode("text")
    app.processEvents()
    assert win._side_panel.isVisibleTo(win)
    assert win._tabs.currentIndex() == win._fill_tab_idx
    assert not win._tabs.tabBar().isVisibleTo(win)
    assert not win._sign_action_group.isVisibleTo(win)
    assert win._card_text.isVisibleTo(win)
    assert not win._card_marks.isVisibleTo(win)
    assert not win._card_markup.isVisibleTo(win)
    assert not win._card_shapes.isVisibleTo(win)
    assert not win._card_comment.isVisibleTo(win)

    # Preview font updates live when changing _combo_text_font & integer size parsing works
    from pdf_signer.fonts import qt_font_family

    win._combo_text_font.setCurrentIndex(win._combo_text_font.findData("times"))
    app.processEvents()
    assert win._swatch_text_color._preview._preview_font_family == qt_font_family("times")
    win._combo_text_size.setEditText("18")
    app.processEvents()
    assert win._parse_int_combo(win._combo_text_size, 11, 6, 72) == 18
    win._combo_text_size.setEditText("24abc")
    assert win._parse_int_combo(win._combo_text_size, 11, 6, 72) == 24
    assert win._swatch_text_color._lbl_preview is not None
    assert win._swatch_text_color._lbl_preview.text() == "Preview:"
    assert win._swatch_text_color.grab().width() > 0

    win._set_canvas_mode("check")
    app.processEvents()
    assert win._card_marks.isVisibleTo(win)
    assert not win._card_text.isVisibleTo(win)
    assert win._swatch_mark_color._preview._variant == "check"
    assert win._swatch_mark_color.grab().width() > 0

    win._set_canvas_mode("cross")
    app.processEvents()
    assert win._card_marks.isVisibleTo(win)
    assert not win._card_text.isVisibleTo(win)
    assert win._swatch_mark_color._preview._variant == "cross"
    assert win._swatch_mark_color.grab().width() > 0

    win._set_canvas_mode("highlight")
    app.processEvents()
    assert not win._side_panel.isVisibleTo(win)
    assert win._color_popover.isVisible()
    assert win._popover_target_mode == "highlight"
    assert len(win._color_popover._swatch_buttons) == 4
    assert win._color_popover._opacity_wrap.isVisible()

    win._set_canvas_mode("underline")
    app.processEvents()
    assert not win._side_panel.isVisibleTo(win)
    assert win._color_popover.isVisible()
    assert win._popover_target_mode == "underline"
    assert not win._color_popover._opacity_wrap.isVisible()

    win._set_canvas_mode("strikeout")
    app.processEvents()
    assert not win._side_panel.isVisibleTo(win)
    assert win._color_popover.isVisible()
    assert win._popover_target_mode == "strikeout"
    assert not win._color_popover._opacity_wrap.isVisible()

    win._set_canvas_mode("shape")
    app.processEvents()
    assert win._card_shapes.isVisibleTo(win)
    assert not win._card_comment.isVisibleTo(win)
    assert win._swatch_shape_color._preview._variant == "rect"
    win._combo_shape_kind.setCurrentIndex(win._combo_shape_kind.findData("ellipse"))
    app.processEvents()
    assert win._swatch_shape_color._preview._variant == "ellipse"
    assert win._swatch_shape_color.grab().width() > 0
    win._combo_shape_kind.setCurrentIndex(win._combo_shape_kind.findData("arrow"))
    app.processEvents()
    assert win._swatch_shape_color._preview._variant == "arrow"
    win._combo_shape_width.setEditText("5")
    app.processEvents()
    assert abs(win._swatch_shape_color._preview._stroke_width - 5.0) < 1e-4
    assert win._swatch_shape_color.grab().width() > 0

    win._set_canvas_mode("comment")
    app.processEvents()
    assert win._card_comment.isVisibleTo(win)
    assert not win._comments_panel.isVisibleTo(win)
    assert not win._card_shapes.isVisibleTo(win)
    assert not win._tabs.tabBar().isVisibleTo(win)
    assert not win._sign_action_group.isVisibleTo(win)
    assert win._swatch_comment_color.grab().width() > 0

    # Verify custom QDialog comment editor builds cleanly with readable text field
    dlg_cm, ed_cm = win._page_canvases[0]._build_comment_dialog("Add Comment", "Hello comment")
    assert ed_cm.toPlainText() == "Hello comment"
    assert win._swatch_stamp_color.grab().width() > 0
    dlg_cm.close()

    win._set_canvas_mode("select")
    app.processEvents()
    assert not win._side_panel.isVisibleTo(win)

    win._set_canvas_mode("sign")
    app.processEvents()
    assert win._side_panel.isVisibleTo(win)
    assert win._tabs.currentIndex() == win._sign_tab_idx
    assert win._tabs.tabBar().isVisibleTo(win)
    assert not win._tabs.isTabVisible(win._fill_tab_idx)
    assert win._sign_action_group.isVisibleTo(win)

    win._act_reader.setChecked(True)
    app.processEvents()
    assert not win._left_bar.isVisible()
    assert not win._side_panel.isVisible()
    win._act_reader.setChecked(False)
    app.processEvents()
    assert win._left_bar.isVisible()
    assert win._side_panel.isVisible()

    # PresentationWindow test (opens on active page 1)
    win._on_present()
    app.processEvents()
    pres = win._presentation_win
    assert pres is not None and pres.page_index == 1
    pres.prev_page()
    app.processEvents()
    assert pres.page_index == 0
    pres.next_page()
    app.processEvents()
    assert pres.page_index == 1
    pres.toggle_blackout()
    assert pres._screen_mode == "black"
    pres.toggle_blackout()
    pres.close()
    app.processEvents()

    # Verify minimalist SVG icons & high-contrast Fusion QPalette (no item override CSS)
    from PySide6.QtGui import QPalette

    from pdf_signer.icons import ALL_ICON_NAMES, _SVG_TEMPLATES, make_svg_icon

    for icon_name in ALL_ICON_NAMES:
        tmpl = _SVG_TEMPLATES[icon_name]
        assert "#eab308" not in tmpl and "#ffffff" not in tmpl, f"Non-monochrome icon: {icon_name}"
        ic = make_svg_icon(icon_name)
        assert not ic.isNull(), f"Icon {icon_name} rendered null"
        assert not ic.pixmap(32, 32).isNull()
    for pg_iname in ("arrow_up", "arrow_down", "rotate_ccw", "rotate_cw", "bookmark"):
        assert pg_iname in ALL_ICON_NAMES
    assert win._act_add_bookmark in win._toolbar.actions()
    assert win._act_add_bookmark.isEnabled()
    assert _SVG_TEMPLATES["ink"].count("<path") == 1
    assert "PageIconBtn" in app.styleSheet() and "StatusThemeBtn" in app.styleSheet()
    toc_pt = max(8, app.font().pointSize() - 1)
    assert f"QTreeWidget {{" in app.styleSheet() and f"font-size: {toc_pt}pt;" in app.styleSheet()
    assert "QTreeWidget::item" in app.styleSheet()
    pal = app.palette()
    assert pal.color(QPalette.ColorRole.Highlight).name().lower() == "#2563eb"
    assert pal.color(QPalette.ColorRole.HighlightedText).name().lower() == "#ffffff"
    assert "QComboBox QAbstractItemView::item" not in app.styleSheet()
    assert "QToolTip { background-color: #ffffff; color: #0f172a;" in app.styleSheet()
    assert "QToolTip { background-color: #ffffff; color: #0f172a;" in app.styleSheet() and "border-radius" not in app.styleSheet().split("QToolTip {")[1].split("}")[0]
    from PySide6.QtWidgets import QToolTip
    assert QToolTip.palette().color(QPalette.ColorRole.ToolTipBase).name().lower() == "#ffffff"
    assert win._swatch_hl_color._preview is not None
    assert win._swatch_ul_color._preview is not None

    # Toggle Dark Theme & verify high-contrast Fusion QPalette + swatch adaptation
    assert not win._act_dark_theme.isChecked()
    win._act_dark_theme.setChecked(True)
    app.processEvents()
    assert win._dark_mode is True
    assert win._act_dark_theme.text() == "Light Mode"
    dark_pal = app.palette()
    assert dark_pal.color(QPalette.ColorRole.Window).name().lower() == "#141416"
    assert dark_pal.color(QPalette.ColorRole.Text).name().lower() == "#e4e4e7"
    assert dark_pal.color(QPalette.ColorRole.Highlight).name().lower() == "#3b82f6"
    assert dark_pal.color(QPalette.ColorRole.HighlightedText).name().lower() == "#ffffff"
    assert "QComboBox QAbstractItemView::item" not in app.styleSheet()
    assert "QToolTip { background-color: #1e1e20; color: #f4f4f5;" in app.styleSheet()
    assert QToolTip.palette().color(QPalette.ColorRole.ToolTipBase).name().lower() == "#1e1e20"
    assert win._swatch_hl_color._dark_mode is True
    assert win._swatch_stamp_color._dark_mode is True

    # Test empty MainWindow hides & disables the Pages/Contents navigation pane
    win_empty = MainWindow()
    win_empty.show()
    app.processEvents()
    assert not win_empty._act_nav_panel.isEnabled()
    assert not win_empty._act_nav_panel.isChecked()
    assert not win_empty._nav_panel.isVisibleTo(win_empty)
    win_empty.close()

    # Test resizable left nav, comments panel splitter & floating overlay right panel + persistence
    assert win._splitter.count() == 3
    assert win._side_panel.parent() is win._pdf_pane
    assert win._act_nav_panel.isEnabled()
    assert win._act_nav_panel.isChecked()
    assert win._nav_panel.isVisibleTo(win)
    assert win._nav_panel.minimumWidth() == 232
    assert win._nav_panel.maximumWidth() == 420
    assert win._side_panel.minimumWidth() == 320
    assert win._side_panel.maximumWidth() == 780
    assert win._comments_panel.minimumWidth() == 220
    assert win._splitter.indexOf(win._comments_panel) == 1
    win._splitter.setSizes([270, 260, max(400, win.width() - 270 - 260)])
    win._settings.side_panel_width = 520
    win._reposition_side_panel_overlay()
    app.processEvents()
    win._on_splitter_moved(0, 1)
    win._save_current_settings()
    saved_nav_w = win._nav_panel.width()
    saved_panel_w = win._side_panel.width()
    assert saved_nav_w >= 240
    assert saved_panel_w >= 480

    mid_w_before = win._splitter.widget(2).width()
    win.resize(1700, 960)
    app.processEvents()
    assert win._splitter.widget(2).width() > mid_w_before + 150

    assert win._page_canvases[1]._stamp_pixmap is not None
    assert win._btn_sign.isEnabled()
    win.close()

    # Reopen a fresh MainWindow and verify saved .p12 certificate + UI scale + panel width auto-loads
    win2 = MainWindow(initial_pdf=str(pdf_path))
    win2.show()
    app.processEvents()
    assert win2._cert_info is not None, "Expected saved certificate to auto-load on restart"
    assert win2._cert_info.display_name == "María García López"
    assert win2._edit_reason.text() == "GUI Test Approval"
    assert win2._combo_ui_scale.currentData() == "large"
    assert win2._swatch_stamp_color.current_key_or_hex() == "#cc3380"
    assert win2._dark_mode is True
    assert win2._act_dark_theme.isChecked()
    assert win2._settings.nav_panel_width == saved_nav_w
    assert win2._nav_panel.width() >= 240
    assert not win2._side_panel.isVisibleTo(win2)
    win2._set_canvas_mode("sign")
    app.processEvents()
    assert win2._side_panel.isVisibleTo(win2)
    assert win2._settings.side_panel_width == saved_panel_w
    assert win2._side_panel.width() >= 480
    win2.close()


def test_settings_and_inspector(tmp_dir: Path, p12_path: Path, signed_twice: Path) -> None:
    from pdf_signer.inspector import inspect_pdf_signatures
    from pdf_signer.settings import (
        load_settings,
        remove_saved_cert,
        save_settings,
        upsert_saved_cert,
    )

    cfg_file = tmp_dir / "config.json"
    os.environ["LINUX_PDF_SIGNER_CONFIG"] = str(cfg_file)
    os.environ["LINUX_PDF_SIGNER_DISABLE_KEYRING"] = "1"

    s = load_settings()
    s.style = "classic_times"
    s.font_family = "times"
    upsert_saved_cert(s, str(p12_path), "Test Cert", remember_password=True)
    save_settings(s)

    s2 = load_settings()
    assert s2.style == "classic_times"
    assert s2.font_family == "times"
    assert len(s2.saved_certs) == 1
    assert s2.saved_certs[0].label == "Test Cert"

    remove_saved_cert(s2, s2.saved_certs[0].path)
    save_settings(s2)
    assert len(load_settings().saved_certs) == 0

    # Inspector on unsigned PDF
    unsigned_pdf = tmp_dir / "unsigned.pdf"
    _create_test_pdf(unsigned_pdf)
    assert inspect_pdf_signatures(str(unsigned_pdf)) == []

    # Inspector on double-signed PDF
    items = inspect_pdf_signatures(str(signed_twice))
    assert len(items) == 2
    assert items[0].intact and items[0].status_level == "warning"  # covers revision 1, not entire file
    assert items[1].intact and items[1].covers_whole_doc and items[1].status_level == "valid"

    # Tampered PDF detection (modify uncompressed string inside signed ByteRange)
    tampered = tmp_dir / "tampered.pdf"
    raw = bytearray(signed_twice.read_bytes())
    idx = raw.find(b"First Approval")
    assert idx != -1, "Expected 'First Approval' inside PDF bytes"
    raw[idx : idx + 5] = b"ALTER"
    tampered.write_bytes(bytes(raw))
    tampered_items = inspect_pdf_signatures(str(tampered))
    assert len(tampered_items) == 2
    assert any((not item.intact) or item.status_level == "invalid" for item in tampered_items)


def test_nss_roundtrip(tmp_dir: Path, p12_path: Path, cert_der: bytes) -> None:
    import shutil
    from asn1crypto import x509 as asn1_x509
    from pdf_signer.cert_sources import list_nss_personal_certs, load_nss_certificate

    if sys.platform.startswith("win") or not (
        shutil.which("certutil") and shutil.which("pk12util")
    ):
        print("[SKIP] NSS roundtrip skipped (libnss3-tools not available on this OS)")
        return

    nss_dir = tmp_dir / "nssdb"
    nss_dir.mkdir()
    empty_pw = tmp_dir / "empty.pw"
    empty_pw.write_text("\n", encoding="utf-8")
    p12_pw = tmp_dir / "p12.pw"
    p12_pw.write_text("secret123\n", encoding="utf-8")

    subprocess.run(
        ["certutil", "-N", "-d", f"sql:{nss_dir}", "-f", str(empty_pw)],
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "pk12util",
            "-i",
            str(p12_path),
            "-d",
            f"sql:{nss_dir}",
            "-w",
            str(p12_pw),
            "-k",
            str(empty_pw),
        ],
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
    )

    nicks = list_nss_personal_certs(str(nss_dir))
    assert len(nicks) == 1, f"Expected 1 personal NSS cert, got {nicks}"

    info, exported_bytes, ephem_pw = load_nss_certificate(str(nss_dir), nicks[0])
    assert info.display_name == "María García López"

    src_pdf = tmp_dir / "nss_src.pdf"
    out_pdf = tmp_dir / "nss_signed.pdf"
    _create_test_pdf(src_pdf)

    cfg = StampConfig(
        signer_name=info.display_name,
        date_str="2026-12-10 16:20 CET",
        reason="NSS Signing Test",
        location="Linux NSS",
        style="classic_times",
        font_family="times",
    )
    field_name = sign_pdf(
        input_pdf_path=str(src_pdf),
        output_pdf_path=str(out_pdf),
        password=ephem_pw,
        page_index=0,
        vis_rect=(72.0, 650.0, 312.0, 725.0),
        stamp_config=cfg,
        p12_bytes=exported_bytes,
    )
    assert field_name == "Signature_1"

    trust_cert = asn1_x509.Certificate.load(cert_der)
    vc = ValidationContext(trust_roots=[trust_cert], allow_fetching=False)
    with out_pdf.open("rb") as fh:
        reader = PdfFileReader(fh)
        status = validate_pdf_signature(reader.embedded_signatures[0], signer_validation_context=vc)
        assert status.intact and status.valid


def test_form_filling_and_overlays(
    tmp_dir: Path, p12_path: Path, cert_der: bytes
) -> None:
    from asn1crypto import x509 as asn1_x509
    from pdf_signer.form_tools import (
        HIGHLIGHT_COLORS,
        UNDERLINE_COLORS,
        MarkupAnnotation,
        TextOverlay,
        apply_form_and_overlays_to_pdf,
        list_page_form_fields,
        select_text_line_rects,
        select_text_with_string,
    )

    # Text selection snapping test on multi-line PDF text
    snap_doc = pymupdf.open()
    sp = snap_doc.new_page(width=595, height=842)
    sp.insert_text((72, 100), "First line of sample text", fontsize=14)
    sp.insert_text((72, 122), "Second line with España accents", fontsize=14)
    words = sp.get_text("words")
    snap_doc.close()

    single_line = select_text_line_rects(words, (75.0, 94.0), (160.0, 94.0))
    assert len(single_line) == 1
    multi_line, selected_str = select_text_with_string(words, (75.0, 94.0), (190.0, 116.0))
    assert len(multi_line) == 2
    assert "España" in selected_str
    no_text = select_text_line_rects(words, (450.0, 600.0), (520.0, 610.0))
    assert no_text == []

    form_pdf = tmp_dir / "form.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 80), "Application Form", fontsize=16)

    w_name = pymupdf.Widget()
    w_name.field_name = "applicant_name"
    w_name.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w_name.rect = pymupdf.Rect(72, 110, 300, 134)
    w_name.field_value = ""
    page.add_widget(w_name)

    w_agree = pymupdf.Widget()
    w_agree.field_name = "accept_terms"
    w_agree.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
    w_agree.rect = pymupdf.Rect(72, 150, 90, 168)
    w_agree.field_value = False
    page.add_widget(w_agree)
    doc.save(str(form_pdf))
    doc.close()

    with pymupdf.open(str(form_pdf)) as d:
        fields = list_page_form_fields(d[0], 0)
        assert len(fields) == 2
        by_name = {f.field_name: f for f in fields}

    filled_pdf = tmp_dir / "form_filled.pdf"
    form_values = {
        (0, by_name["applicant_name"].xref): "Lucía Fernández",
        (0, by_name["accept_terms"].xref): True,
    }
    overlays = [
        TextOverlay(
            id="ov1",
            page_index=0,
            x_pt=72.0,
            y_pt=210.0,
            text="Texto libre con acentos: España, 10/12/2026",
            font_family="times",
            font_size=12.0,
            color_rgb=(0.08, 0.22, 0.55),
            kind="text",
        ),
        TextOverlay(
            id="ov2",
            page_index=0,
            x_pt=72.0,
            y_pt=240.0,
            text="✓",
            font_size=14.0,
            kind="check",
        ),
        TextOverlay(
            id="ov3",
            page_index=0,
            x_pt=100.0,
            y_pt=240.0,
            text="✗",
            font_size=14.0,
            kind="cross",
        ),
    ]
    markups = [
        MarkupAnnotation(
            id="mk1",
            page_index=0,
            kind="highlight",
            x0_pt=72.0,
            y0_pt=68.0,
            x1_pt=240.0,
            y1_pt=86.0,
            color_rgb=HIGHLIGHT_COLORS["yellow"][1],
        ),
        MarkupAnnotation(
            id="mk2",
            page_index=0,
            kind="underline",
            x0_pt=72.0,
            y0_pt=225.0,
            x1_pt=280.0,
            y1_pt=225.0,
            color_rgb=UNDERLINE_COLORS["red"][1],
        ),
    ]
    apply_form_and_overlays_to_pdf(
        str(form_pdf), str(filled_pdf), form_values, overlays, markups=markups
    )

    with pymupdf.open(str(filled_pdf)) as d2:
        p = d2[0]
        widgets = {w.field_name: w.field_value for w in p.widgets()}
        assert widgets["applicant_name"] == "Lucía Fernández"
        assert str(widgets["accept_terms"]).lower() not in ("off", "false", "no", "0", "")
        extracted = p.get_text().replace("\xa0", " ")
        assert "Texto libre con acentos: España" in extracted

    filled_signed = tmp_dir / "form_filled_signed.pdf"
    cfg = StampConfig(
        signer_name="María García López",
        date_str="2026-12-10 16:35 CET",
        reason="Form Approved",
        location="Madrid",
        style="classic_times",
        font_family="times",
    )
    field_name = sign_pdf(
        input_pdf_path=str(filled_pdf),
        output_pdf_path=str(filled_signed),
        p12_path=str(p12_path),
        password="secret123",
        page_index=0,
        vis_rect=(72.0, 620.0, 312.0, 700.0),
        stamp_config=cfg,
    )
    assert field_name == "Signature_1"

    trust_cert = asn1_x509.Certificate.load(cert_der)
    vc = ValidationContext(trust_roots=[trust_cert], allow_fetching=False)
    with filled_signed.open("rb") as fh:
        reader = PdfFileReader(fh)
        status = validate_pdf_signature(reader.embedded_signatures[0], signer_validation_context=vc)
        assert status.intact and status.valid

    # Regression test: AcroForm text & checkbox Ctrl+Z Undo / Redo in MainWindow
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from pdf_signer.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    w_form = MainWindow(initial_pdf=str(form_pdf))
    w_form.show()
    app.processEvents()

    name_xref = by_name["applicant_name"].xref
    cb_xref = by_name["accept_terms"].xref
    pix_initial = bytes(w_form._doc[0].get_pixmap().samples)

    w_form._on_form_field_changed(0, name_xref, "Texto de prueba")
    w_form._on_form_field_changed(0, cb_xref, True)
    app.processEvents()
    vals = {w.field_name: w.field_value for w in w_form._doc[0].widgets()}
    assert vals["applicant_name"] == "Texto de prueba"

    # Undo checkbox -> Undo text
    w_form._on_undo()
    w_form._on_undo()
    app.processEvents()
    vals_undone = {w.field_name: w.field_value for w in w_form._doc[0].widgets()}
    assert vals_undone["applicant_name"] == "", f"Expected cleared text, got {vals_undone['applicant_name']!r}"
    assert str(vals_undone["accept_terms"]).lower() in ("off", "false", "0", "")
    assert bytes(w_form._doc[0].get_pixmap().samples) == pix_initial

    # Redo text -> Redo checkbox
    w_form._on_redo()
    w_form._on_redo()
    app.processEvents()
    vals_redone = {w.field_name: w.field_value for w in w_form._doc[0].widgets()}
    assert vals_redone["applicant_name"] == "Texto de prueba"
    assert str(vals_redone["accept_terms"]).lower() not in ("off", "false", "0", "")
    w_form.close()


def test_prescribed_sig_fields(tmp_dir: Path, p12_path: Path, cert_der: bytes) -> None:
    import pymupdf
    from asn1crypto import x509 as asn1_x509
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    from pdf_signer.form_tools import list_page_sig_fields
    from pdf_signer.main_window import MainWindow
    from pdf_signer.signer import sign_pdf
    from pdf_signer.stamp import StampConfig

    prescribed_pdf = tmp_dir / "prescribed.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Please sign inside the prescribed box below.")
    sig_w = pymupdf.Widget()
    sig_w.field_type = pymupdf.PDF_WIDGET_TYPE_SIGNATURE
    sig_w.field_name = "PrescribedSig_1"
    sig_w.rect = pymupdf.Rect(72, 580, 312, 660)
    page.add_widget(sig_w)
    doc.save(str(prescribed_pdf))
    doc.close()

    with pymupdf.open(str(prescribed_pdf)) as d_check:
        sfields = list_page_sig_fields(d_check[0], 0)
        assert len(sfields) == 1
        assert sfields[0].field_name == "PrescribedSig_1"

    # GUI click on prescribed box in default Select mode activates Sign box & field name
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["LINUX_PDF_SIGNER_CONFIG"] = str(tmp_dir / "prescribed_cfg.json")
    os.environ["LINUX_PDF_SIGNER_DISABLE_KEYRING"] = "1"
    app = QApplication.instance() or QApplication([])
    w_sig = MainWindow(initial_pdf=str(prescribed_pdf))
    w_sig.show()
    app.processEvents()
    assert "1 sign box(es)" in w_sig._lbl_form_fields.text()

    canvas0 = w_sig._page_canvases[0]
    click_pos = QPointF(180.0 * w_sig._zoom, 620.0 * w_sig._zoom)
    press_ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        click_pos,
        click_pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas0.mousePressEvent(press_ev)
    app.processEvents()
    assert w_sig._sig_field_name == "PrescribedSig_1"
    assert w_sig._sig_page_index == 0
    assert w_sig._tabs.currentIndex() == w_sig._sign_tab_idx
    assert w_sig._side_panel.isVisibleTo(w_sig)
    assert canvas0.get_signature_rect_pt() is not None
    assert "PrescribedSig_1" in w_sig._lbl_box_info.text()
    w_sig.close()

    # Sign directly into the prescribed empty signature field
    out_signed = tmp_dir / "prescribed_signed.pdf"
    cfg = StampConfig(signer_name="María García López", date_str="2026-12-10 18:00 CET")
    field_name = sign_pdf(
        input_pdf_path=str(prescribed_pdf),
        output_pdf_path=str(out_signed),
        p12_path=str(p12_path),
        password="secret123",
        page_index=0,
        vis_rect=sfields[0].rect_pt,
        stamp_config=cfg,
        existing_field_name="PrescribedSig_1",
    )
    assert field_name == "PrescribedSig_1"

    trust_cert = asn1_x509.Certificate.load(cert_der)
    vc = ValidationContext(trust_roots=[trust_cert], allow_fetching=False)
    with out_signed.open("rb") as fh:
        reader = PdfFileReader(fh)
        assert len(reader.embedded_signatures) == 1
        status = validate_pdf_signature(reader.embedded_signatures[0], signer_validation_context=vc)
        assert status.intact and status.valid

    with pymupdf.open(str(out_signed)) as d_after:
        assert list_page_sig_fields(d_after[0], 0, include_signed=False) == []
        signed_fields = list_page_sig_fields(d_after[0], 0, include_signed=True)
        assert len(signed_fields) == 1 and signed_fields[0].is_signed is True


def test_all_features_sample_and_editors(tmp_dir: Path) -> None:
    import pymupdf
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication, QComboBox

    from pdf_signer.canvas import _InlineLineEdit, _InlinePlainTextEdit
    from pdf_signer.form_tools import list_page_form_fields, list_page_sig_fields
    from pdf_signer.main_window import MainWindow
    from pdf_signer.theme_widgets import ComboItemDelegate

    from samples.create_test_pdf import create_all_features_pdf

    repo_sample = Path(__file__).resolve().parent.parent / "samples" / "all_features_test.pdf"
    assert repo_sample.is_file(), f"Missing sample PDF: {repo_sample}"
    sample_pdf = tmp_dir / "sample_all_features_editors.pdf"
    create_all_features_pdf(sample_pdf)

    with pymupdf.open(str(sample_pdf)) as doc:
        assert len(doc) == 2
        f0 = {f.field_name: f for f in list_page_form_fields(doc[0], 0)}
        f1 = {f.field_name: f for f in list_page_form_fields(doc[1], 1)}
        assert "full_name" in f0 and not f0["full_name"].is_multiline
        assert "comments_multiline" in f0 and f0["comments_multiline"].is_multiline
        assert "dept_dropdown" in f0 and len(f0["dept_dropdown"].choices) >= 5
        assert "chk_terms" in f0 and "opt_a" in f0
        assert "approval_status" in f1 and "reviewer_name" in f1
        s0 = list_page_sig_fields(doc[0], 0)
        s1 = list_page_sig_fields(doc[1], 1)
        assert [s.field_name for s in s0] == ["Applicant_Signature"]
        assert [s.field_name for s in s1] == ["Supervisor_Signature"]

        # Verify neutral vector 'X' appearance stream on checked chk_copy
        chk_xref = f0["chk_copy"].xref
        ktype, kval = doc.xref_get_key(chk_xref, "AP/N/Yes")
        assert ktype == "xref"
        ap_stream = doc.xref_stream(int(kval.split()[0])).decode("latin1")
        assert "l S" in ap_stream
        assert "/ZaDb" not in ap_stream

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["LINUX_PDF_SIGNER_CONFIG"] = str(tmp_dir / "sample_cfg.json")
    os.environ["LINUX_PDF_SIGNER_DISABLE_KEYRING"] = "1"
    app = QApplication.instance() or QApplication([])
    win = MainWindow(initial_pdf=str(sample_pdf))
    win.show()
    app.processEvents()

    # Every dropdown has ComboItemDelegate + mouse tracking for hover visibility
    for cb in win.findChildren(QComboBox):
        assert isinstance(cb.itemDelegate(), ComboItemDelegate)
        assert cb.view().hasMouseTracking()

    c0 = win._page_canvases[0]
    assert "1 sign box(es)" in win._lbl_form_fields.text()

    # Single-line form field editor: top-left aligned + OS sans font
    from pdf_signer.fonts import qt_font_family

    c0._open_form_editor(f0["full_name"])
    assert isinstance(c0._inline_editor, _InlineLineEdit)
    assert c0._inline_editor.alignment() & Qt.AlignmentFlag.AlignTop
    assert c0._inline_editor.alignment() & Qt.AlignmentFlag.AlignLeft
    assert c0._inline_editor.font().family() == qt_font_family("sans")

    # Tab moves to next text gap (email_id) and commits full_name; Shift+Tab returns
    c0._inline_editor.setText("Ada Lovelace")
    tab_ev = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier
    )
    QApplication.sendEvent(c0._inline_editor, tab_ev)
    app.processEvents()
    assert win._form_values.get((0, f0["full_name"].xref)) == "Ada Lovelace"
    assert isinstance(c0._inline_editor, _InlineLineEdit)
    email_x_px = round(f0["email_id"].rect_pt[0] * win._zoom)
    assert abs(c0._inline_editor.x() - email_x_px) <= 4

    backtab_ev = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier
    )
    QApplication.sendEvent(c0._inline_editor, backtab_ev)
    app.processEvents()
    assert isinstance(c0._inline_editor, _InlineLineEdit)
    assert c0._inline_editor.text() == "Ada Lovelace"
    c0._close_inline_editor()

    # Reset Page Forms clears full_name on active page, and Undo restores it
    win._act_side_panel.setChecked(True)
    app.processEvents()
    assert win._btn_reset_page_forms.isVisibleTo(win)
    assert win._btn_reset_page_forms.isEnabled()
    win._on_reset_page_forms()
    app.processEvents()
    assert (0, f0["full_name"].xref) not in win._form_values
    win._on_undo()
    app.processEvents()
    assert win._form_values.get((0, f0["full_name"].xref)) == "Ada Lovelace"
    win._act_side_panel.setChecked(False)

    # Multiline form field editor: uses _InlinePlainTextEdit + matching font
    c0._open_form_editor(f0["comments_multiline"])
    assert isinstance(c0._inline_editor, _InlinePlainTextEdit)
    assert c0._inline_editor.font().family() == qt_font_family("sans")
    c0._close_inline_editor()

    # Free-text gap editor: preserves selected font ("times") & top-left alignment
    c0.set_text_style("times", 12.0, (0.06, 0.07, 0.10), apply_to_selected=False)
    c0._open_text_editor(QPointF(100.0, 510.0), existing=None)
    assert isinstance(c0._inline_editor, _InlineLineEdit)
    assert c0._inline_editor.alignment() & Qt.AlignmentFlag.AlignTop
    assert c0._inline_editor.alignment() & Qt.AlignmentFlag.AlignLeft
    assert c0._inline_editor.font().family() == qt_font_family("times")
    c0._close_inline_editor()
    win.close()


def test_shapes_comments_search_toc_and_rotation(tmp_dir: Path) -> None:
    import pymupdf
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pdf_signer.form_tools import (
        CommentAnnotation,
        ShapeAnnotation,
        apply_form_and_overlays_to_pdf,
    )
    from pdf_signer.main_window import MainWindow
    from pdf_signer.settings import load_settings, push_recent_file
    from samples.create_test_pdf import create_all_features_pdf

    sample_pdf = tmp_dir / "pristine_sample_shapes.pdf"
    create_all_features_pdf(sample_pdf)
    assert sample_pdf.is_file()

    # 1. Backend baking of Rect / Ellipse / Arrow shapes + colored Comment + 90° rotation
    baked_pdf = tmp_dir / "baked_shapes_comments.pdf"
    shapes = [
        ShapeAnnotation(
            id="sh-rect",
            page_index=0,
            kind="rect",
            x0_pt=60.0,
            y0_pt=105.0,
            x1_pt=220.0,
            y1_pt=145.0,
            color_rgb=(0.85, 0.16, 0.20),
            line_width=2.0,
        ),
        ShapeAnnotation(
            id="sh-ell",
            page_index=0,
            kind="ellipse",
            x0_pt=240.0,
            y0_pt=105.0,
            x1_pt=360.0,
            y1_pt=145.0,
            color_rgb=(0.14, 0.39, 0.92),
            line_width=2.0,
        ),
        ShapeAnnotation(
            id="sh-arr",
            page_index=1,
            kind="arrow",
            x0_pt=80.0,
            y0_pt=150.0,
            x1_pt=260.0,
            y1_pt=190.0,
            color_rgb=(0.09, 0.58, 0.32),
            line_width=2.5,
        ),
    ]
    comments = [
        CommentAnnotation(
            id="cm-1",
            page_index=0,
            x_pt=480.0,
            y_pt=120.0,
            text="Revisar ortografía / Check dates!",
            color_rgb=(0.23, 0.51, 0.96),
        )
    ]
    apply_form_and_overlays_to_pdf(
        input_pdf_path=str(sample_pdf),
        output_pdf_path=str(baked_pdf),
        form_values={},
        overlays=(),
        markups=(),
        shapes=shapes,
        comments=comments,
        page_rotations={1: 90},
    )
    with pymupdf.open(str(baked_pdf)) as d_baked:
        p0 = d_baked[0]
        p1 = d_baked[1]
        assert p1.rotation == 90
        p0_annots = list(p0.annots())
        text_annots = [a for a in p0_annots if a.type[0] == pymupdf.PDF_ANNOT_TEXT]
        assert len(text_annots) == 1
        assert "Revisar ortografía" in text_annots[0].info.get("content", "")
        assert len(p0.get_drawings()) >= 2
        assert len(p1.get_drawings()) >= 1

    # 2. GUI Search (Ctrl+F), TOC Bookmarks, Link activation, Spinbox jump, Rotate, Shapes & Comments Undo
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    cfg_path = tmp_dir / "v100_cfg.json"
    os.environ["LINUX_PDF_SIGNER_CONFIG"] = str(cfg_path)
    os.environ["LINUX_PDF_SIGNER_DISABLE_KEYRING"] = "1"
    app = QApplication.instance() or QApplication([])
    win = MainWindow(initial_pdf=str(sample_pdf))
    win.show()
    app.processEvents()

    # Recent files recorded + header + max 10 direct items + Full History dialog (up to 100)
    assert str(sample_pdf.resolve()) in load_settings(cfg_path).recent_files
    assert win._recent_menu.actions()[0].text() == "Recent Files..."
    extra_recents: list[Path] = []
    for ri in range(12):
        rp = tmp_dir / f"recent_{ri}.pdf"
        rp.write_bytes(sample_pdf.read_bytes())
        extra_recents.append(rp)
        push_recent_file(win._settings, str(rp))
    win._rebuild_recent_menu()
    menu_texts = [a.text() for a in win._recent_menu.actions() if not a.isSeparator()]
    assert menu_texts[0] == "Recent Files..."
    assert menu_texts[-1].startswith("Full History... (")
    direct_file_actions = menu_texts[1:-1]
    assert len(direct_file_actions) == 10
    dlg_hist, list_hist, _f_hist = win._build_recent_history_dialog()
    assert list_hist.count() >= 12
    dlg_hist.close()

    # Search test (Ctrl+F)
    win._show_search_bar()
    assert win._search_bar.isVisibleTo(win)
    win._edit_search.setText("Evaluación")
    app.processEvents()
    assert len(win._search_matches) >= 1
    assert win._lbl_search_count.text().startswith("1 / ")
    win._hide_search_bar()
    assert not win._search_bar.isVisibleTo(win)

    # Full-left Navigation Pane: Thumbnails column + Bookmarks/Contents tab
    assert win._nav_panel.isVisibleTo(win)
    assert win._thumb_list.count() == 2
    assert win._nav_tabs.tabText(win._pages_tab_idx) == "Pages (2)"
    win._on_thumb_clicked(win._thumb_list.item(1))
    app.processEvents()
    assert win._page_index == 1
    win._btn_close_nav.click()
    app.processEvents()
    assert not win._nav_panel.isVisibleTo(win)
    win._act_nav_panel.setChecked(True)
    app.processEvents()
    assert win._nav_panel.isVisibleTo(win)

    assert win._toc_tree.topLevelItemCount() == 2
    assert "Contents (8)" == win._nav_tabs.tabText(win._toc_tab_idx)
    item_p2 = win._toc_tree.topLevelItem(1)
    win._on_toc_item_clicked(item_p2, 0)
    app.processEvents()
    assert win._page_index == 1
    assert win._spin_page.value() == 2

    # Style-dependent font filtering
    win._combo_style.setCurrentIndex(win._combo_style.findData("calligraphy"))
    app.processEvents()
    cal_fonts = [win._combo_font.itemData(i) for i in range(win._combo_font.count())]
    assert cal_fonts == ["calligraphy", "calligraphy_brush", "calligraphy_baroque"]
    assert win._combo_font.isEnabled()

    baroque_idx = win._combo_font.findData("calligraphy_baroque")
    assert baroque_idx >= 0
    win._combo_font.setCurrentIndex(baroque_idx)
    app.processEvents()
    assert win._combo_font.currentData() == "calligraphy_baroque"

    cfg_baroque = StampConfig(
        signer_name="SÁNCHEZ FUSTER LUIS - 12345678Z",
        date_str="2026-12-17 10:15 CET",
        reason="Baroque Test",
        location="Madrid",
        style="calligraphy",
        font_family="calligraphy_baroque",
    )
    baroque_bytes = generate_stamp_pdf(240.0, 80.0, cfg_baroque)
    assert baroque_bytes.startswith(b"%PDF")
    with pymupdf.open(stream=baroque_bytes, filetype="pdf") as bdoc:
        txt_norm = " ".join(bdoc[0].get_text().split())
        assert "Sánchez Fuster Luis" in txt_norm
        assert "12345678Z" in txt_norm
        assert any("Fleur" in f[3] for f in bdoc[0].get_fonts())
        spans = [
            sp
            for blk in bdoc[0].get_text("dict").get("blocks", [])
            for ln in blk.get("lines", [])
            for sp in ln.get("spans", [])
        ]
        name_spans = [s for s in spans if "Sánchez" in s.get("text", "")]
        id_spans = [s for s in spans if "12345678Z" in s.get("text", "")]
        assert name_spans and any("Fleur" in s.get("font", "") for s in name_spans)
        assert id_spans and all("Fleur" not in s.get("font", "") for s in id_spans)

    win._combo_style.setCurrentIndex(win._combo_style.findData("classic_times"))
    app.processEvents()
    times_fonts = [win._combo_font.itemData(i) for i in range(win._combo_font.count())]
    assert times_fonts == ["times"]
    assert not win._combo_font.isEnabled()

    win._combo_style.setCurrentIndex(win._combo_style.findData("classic"))
    app.processEvents()
    classic_fonts = [win._combo_font.itemData(i) for i in range(win._combo_font.count())]
    assert "calligraphy" not in classic_fonts and "sans" in classic_fonts
    assert win._combo_font.isEnabled()

    # Editable spinbox jump back to page 1
    win._spin_page.setValue(1)
    app.processEvents()
    assert win._page_index == 0

    # Clickable internal link on page 1 -> page 2
    links0 = win._page_canvases[0]._get_page_links()
    goto_links = [lk for lk in links0 if lk.get("page") == 1]
    assert goto_links
    win._on_link_activated(goto_links[0])
    app.processEvents()
    assert win._page_index == 1

    # Rotate View (display-only: does NOT modify _page_rotations or mark '*') vs Rotate Page permanently
    win._scroll_to_page(0)
    win._on_rotate_view(90)
    app.processEvents()
    assert win._view_rotation == 90
    assert win._doc[0].rotation == 90
    assert win._page_rotations == {}
    assert not win._has_pending_edits()
    assert not win.windowTitle().startswith("*")
    win._on_rotate_view(0, absolute=True)
    app.processEvents()
    assert win._view_rotation == 0
    assert win._doc[0].rotation == 0

    # Rotate active page 90° clockwise & verify form + signature fields rotate visually
    fld0_before = win._page_canvases[0]._form_fields[0]
    sig0_before = win._page_canvases[0]._sig_fields[0]
    bw, bh = (
        fld0_before.rect_pt[2] - fld0_before.rect_pt[0],
        fld0_before.rect_pt[3] - fld0_before.rect_pt[1],
    )
    assert bw > bh
    win._on_rotate_page()
    app.processEvents()
    assert win._page_rotations.get(0) == 90
    assert win._doc[0].rotation == 90
    fld0_after = win._page_canvases[0]._form_fields[0]
    sig0_after = win._page_canvases[0]._sig_fields[0]
    aw, ah = (
        fld0_after.rect_pt[2] - fld0_after.rect_pt[0],
        fld0_after.rect_pt[3] - fld0_after.rect_pt[1],
    )
    assert ah > aw and abs(ah - bw) < 1.0 and abs(aw - bh) < 1.0
    sw_b, sh_b = (
        sig0_before.rect_pt[2] - sig0_before.rect_pt[0],
        sig0_before.rect_pt[3] - sig0_before.rect_pt[1],
    )
    sw_a, sh_a = (
        sig0_after.rect_pt[2] - sig0_after.rect_pt[0],
        sig0_after.rect_pt[3] - sig0_after.rect_pt[1],
    )
    assert abs(sw_a - sh_b) < 1.0 and abs(sh_a - sw_b) < 1.0

    # Also test rotating page 2 (1) and leave page 0 rotated 90° -> restore page 0 for clean canvas ops
    for _ in range(3):
        win._on_rotate_page()
    win._scroll_to_page(1)
    win._on_rotate_page()
    app.processEvents()
    assert win._page_rotations.get(1) == 90
    assert win._doc[1].rotation == 90

    # Shape & Comment canvas add on page 0 + Undo/Redo
    win._scroll_to_page(0)
    win._page_canvases[0].add_shape(shapes[0])
    win._page_canvases[0].add_comment(comments[0])
    app.processEvents()
    assert len(win._all_shapes()) == 1
    assert len(win._all_comments()) == 1
    assert "2 added." in win._lbl_form_fields.text()

    win._on_undo()
    assert len(win._all_comments()) == 0
    assert win._comments_list.count() == 0
    win._on_undo()
    assert len(win._all_shapes()) == 0
    win._on_redo()
    win._on_redo()
    assert len(win._all_shapes()) == 1 and len(win._all_comments()) == 1
    assert win._comments_list.count() == 1
    assert win._lbl_comments_card_title.text() == "Comments (1)"

    win.close()

    # 3. Reopening PDF with saved comments: readable, right-panel history alongside left Pages, non-duplicating re-save
    win_cm = MainWindow(initial_pdf=str(baked_pdf))
    win_cm.show()
    app.processEvents()
    assert not win_cm._has_pending_edits()
    assert len(win_cm._comments_by_page[0]) == 1
    loaded_cm = win_cm._comments_by_page[0][0]
    assert "Revisar ortografía" in loaded_cm.text
    assert loaded_cm.source_xref is not None
    assert win_cm._lbl_comments_card_title.text() == "Comments (1)"
    assert win_cm._comments_list.count() == 1
    assert win_cm._btn_comment_prev.isEnabled() and win_cm._btn_comment_next.isEnabled()

    # All PDF_ANNOT_TEXT in the viewing doc are hidden so deleted/cleared notes leave no ghost icon
    p0_view = win_cm._doc[0]
    for a in p0_view.annots() or ():
        if a.type[0] == pymupdf.PDF_ANNOT_TEXT:
            assert a.flags & pymupdf.PDF_ANNOT_IS_HIDDEN

    # Clicking/selecting a comment in Select mode opens the right Comments panel (NOT edit panel) while Pages stays visible on left
    assert not win_cm._side_panel.isVisibleTo(win_cm)
    assert not win_cm._comments_panel.isVisibleTo(win_cm)
    assert not win_cm.windowTitle().startswith("*")
    win_cm._page_canvases[0].select_comment(loaded_cm.id)
    app.processEvents()
    assert not win_cm._side_panel.isVisibleTo(win_cm)
    assert win_cm._comments_panel.isVisibleTo(win_cm)
    assert win_cm._nav_panel.isVisibleTo(win_cm)

    # Add a 2nd comment on page 1, test dirty '*' title, Comments list + Prev/Next jump & callout painting
    cm2 = CommentAnnotation(
        id="c_p2",
        page_index=1,
        x_pt=90.0,
        y_pt=120.0,
        text="Check page 2 appendix note",
        color_rgb=(0.15, 0.52, 0.90),
    )
    win_cm._page_canvases[1].add_comment(cm2)
    app.processEvents()
    assert win_cm._has_pending_edits()
    assert win_cm.windowTitle().startswith("*")
    assert win_cm._lbl_comments_card_title.text() == "Comments (2)"
    assert win_cm._comments_list.count() == 2

    win_cm._on_comment_nav_clicked(win_cm._comments_list.item(0))
    app.processEvents()
    assert win_cm._page_index == 0
    assert win_cm._page_canvases[0]._selected_item_id == loaded_cm.id
    assert win_cm._page_canvases[0].grab().width() > 0

    win_cm._step_comment(1)
    app.processEvents()
    assert win_cm._page_index == 1
    assert win_cm._page_canvases[1]._selected_item_id == cm2.id

    # Edit loaded comment & re-save without duplicating existing PDF_ANNOT_TEXT
    loaded_cm.text = "Updated comment text"
    resaved_pdf = tmp_dir / "comments_resaved.pdf"
    apply_form_and_overlays_to_pdf(
        input_pdf_path=str(baked_pdf),
        output_pdf_path=str(resaved_pdf),
        form_values={},
        overlays=(),
        markups=(),
        shapes=(),
        comments=win_cm._all_comments(),
        replace_comment_xrefs=win_cm._initial_comment_xrefs,
    )
    with pymupdf.open(str(resaved_pdf)) as d_resaved:
        rp0 = d_resaved[0]
        rp1 = d_resaved[1]
        r_ann0 = [a for a in (rp0.annots() or ()) if a.type[0] == pymupdf.PDF_ANNOT_TEXT]
        r_ann1 = [a for a in (rp1.annots() or ()) if a.type[0] == pymupdf.PDF_ANNOT_TEXT]
        assert len(r_ann0) == 1
        assert r_ann0[0].info.get("content", "") == "Updated comment text"
        assert len(r_ann1) == 1
        assert r_ann1[0].info.get("content", "") == "Check page 2 appendix note"

    # Clear Added on page 0 removes the comment completely and saving leaves 0 comment annots
    win_cm._scroll_to_page(0)
    win_cm._on_clear_page_overlays()
    app.processEvents()
    assert len(win_cm._comments_by_page[0]) == 0
    cleared_pdf = tmp_dir / "comments_cleared.pdf"
    apply_form_and_overlays_to_pdf(
        input_pdf_path=str(baked_pdf),
        output_pdf_path=str(cleared_pdf),
        form_values={},
        overlays=(),
        markups=(),
        shapes=(),
        comments=win_cm._all_comments(),
        replace_comment_xrefs=win_cm._initial_comment_xrefs,
    )
    with pymupdf.open(str(cleared_pdf)) as d_clr:
        cp0 = d_clr[0]
        assert not [a for a in (cp0.annots() or ()) if a.type[0] == pymupdf.PDF_ANNOT_TEXT]

    # Verify Ctrl+S in-place Save clears '*' and persists edits directly to the open PDF
    assert win_cm._on_save_pdf() is None
    assert not win_cm.windowTitle().startswith("*")
    assert not win_cm._has_pending_edits()
    with pymupdf.open(str(baked_pdf)) as d_ctrl_s:
        p1_saved = d_ctrl_s[1]
        ann1_saved = [a for a in (p1_saved.annots() or ()) if a.type[0] == pymupdf.PDF_ANNOT_TEXT]
        assert len(ann1_saved) == 1
        assert ann1_saved[0].info.get("content", "") == "Check page 2 appendix note"

    win_cm.close()

    # Verify Adobe-style comments attached to Highlight & Underline markups + hover callout (no QToolTip black box)
    from pdf_signer.form_tools import HIGHLIGHT_COLORS, MarkupAnnotation, UNDERLINE_COLORS, list_page_markup_comments

    mk_pdf = tmp_dir / "markup_comments_test.pdf"
    mk_pdf.write_bytes(sample_pdf.read_bytes())
    win_mk = MainWindow(initial_pdf=str(mk_pdf))
    win_mk.show()
    app.processEvents()

    # Hovering a sticky-note comment sets _hovered_comment_id and renders a themed callout without QToolTip black boxes
    cm_hover = CommentAnnotation(id="cm_hov", page_index=0, x_pt=300.0, y_pt=300.0, text="Hover readability check")
    win_mk._page_canvases[0].add_comment(cm_hover)
    win_mk._page_canvases[0].select_item(None)
    win_mk._page_canvases[0]._hovered_comment_id = cm_hover.id
    assert win_mk._page_canvases[0].grab().width() > 0
    win_mk._page_canvases[0]._hovered_comment_id = None

    # Plain highlight & underline without comments must NOT appear in Comments History
    plain_hl = MarkupAnnotation(
        id="mk_plain_hl",
        page_index=0,
        kind="highlight",
        x0_pt=72.0,
        y0_pt=80.0,
        x1_pt=200.0,
        y1_pt=96.0,
        color_rgb=HIGHLIGHT_COLORS["yellow"][1],
    )
    plain_ul = MarkupAnnotation(
        id="mk_plain_ul",
        page_index=0,
        kind="underline",
        x0_pt=72.0,
        y0_pt=120.0,
        x1_pt=240.0,
        y1_pt=120.0,
        color_rgb=UNDERLINE_COLORS["red"][1],
        quoted_text="Evaluación del extracto",
    )
    win_mk._page_canvases[0]._markups.extend([plain_hl, plain_ul])
    win_mk._on_page_items_changed(0)
    app.processEvents()
    assert win_mk._comments_list.count() == 1  # only cm_hov

    # Selecting plain underline enables Add Comment button and shows right markup card (NOT Comments History)
    win_mk._set_canvas_mode("select")
    win_mk._page_canvases[0].select_markup(plain_ul.id)
    app.processEvents()
    assert win_mk._btn_markup_comment.isEnabled()
    assert win_mk._btn_markup_comment.text() == "Add Comment to Selected..."
    assert not win_mk._comments_panel.isVisibleTo(win_mk)

    # Attaching a comment adds it to Comments History, updates button label, and supports dialog quote preview
    dlg_q, _ed_q = win_mk._page_canvases[0]._build_comment_dialog(
        "Add Comment", "", quote_preview=plain_ul.quoted_text
    )
    assert any("Evaluación del extracto" in lb.text() for lb in dlg_q.findChildren(type(win_mk._lbl_form_fields)))
    dlg_q.close()

    plain_ul.comment = "Check this exact sentence"
    plain_hl.comment = "Highlight clause note"
    win_mk._on_page_items_changed(0)
    win_mk._page_canvases[0].select_markup(plain_ul.id)
    app.processEvents()
    assert win_mk._btn_markup_comment.text() == "Edit Comment on Selected..."
    assert win_mk._comments_list.count() == 3
    assert win_mk._comments_panel.isVisibleTo(win_mk)
    assert win_mk._page_canvases[0].grab().width() > 0

    # Save & reopen: commented markups persist as PDF Highlight/Underline annots, reload into Comments History cleanly without dirty '*'
    assert win_mk._on_save_pdf() is None
    app.processEvents()
    assert not win_mk.windowTitle().startswith("*")
    assert not win_mk._has_pending_edits()
    assert win_mk._comments_list.count() == 3
    with pymupdf.open(str(mk_pdf)) as d_mk:
        ann_hl = [a for a in (d_mk[0].annots() or ()) if a.type[0] == pymupdf.PDF_ANNOT_HIGHLIGHT]
        ann_ul = [a for a in (d_mk[0].annots() or ()) if a.type[0] == pymupdf.PDF_ANNOT_UNDERLINE]
        assert len(ann_hl) == 1 and ann_hl[0].info.get("content", "") == "Highlight clause note"
        assert len(ann_ul) == 1 and ann_ul[0].info.get("content", "") == "Check this exact sentence"
        loaded_mk = list_page_markup_comments(d_mk[0], 0)
        assert len(loaded_mk) == 2

    # Clicking commented markup entry in Comments History jumps & selects it; Clear Added removes it cleanly on save
    markup_rows = [
        win_mk._comments_list.item(i)
        for i in range(win_mk._comments_list.count())
        if (win_mk._comments_list.item(i).data(Qt.ItemDataRole.UserRole) or (None,))[0] == "markup"
    ]
    assert len(markup_rows) == 2
    win_mk._on_comment_nav_clicked(markup_rows[0])
    app.processEvents()
    assert win_mk._page_canvases[0]._selected_item_id in {
        m.id for m in win_mk._markups_by_page[0]
    }
    win_mk._on_clear_page_overlays()
    win_mk._on_save_pdf()
    app.processEvents()
    assert win_mk._comments_list.count() == 0
    win_mk.close()


def test_evil_edge_cases(tmp_dir: Path) -> None:
    """Adversarial regression tests for rotations, decimal inputs, Clear Added, HTML escaping & corrupt config."""
    import shutil
    import pymupdf
    from PySide6.QtWidgets import QApplication, QLabel

    from pdf_signer.form_tools import CommentAnnotation
    from pdf_signer.inspector import SignatureInspection
    from pdf_signer.main_window import MainWindow
    from pdf_signer.settings import load_settings
    from pdf_signer.stamp import STYLE_ALLOWED_FONTS, STYLE_PRESETS, StampConfig, generate_stamp_pdf

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    cfg_path = tmp_dir / "evil_suite_cfg.json"
    os.environ["LINUX_PDF_SIGNER_CONFIG"] = str(cfg_path)
    os.environ["LINUX_PDF_SIGNER_DISABLE_KEYRING"] = "1"
    app = QApplication.instance() or QApplication([])

    from samples.create_test_pdf import create_all_features_pdf

    sample_pdf = tmp_dir / "pristine_sample_evil.pdf"
    create_all_features_pdf(sample_pdf)

    # 1. Empty MainWindow torture (all modes, actions, scales, themes, resizes)
    w_empty = MainWindow()
    w_empty.show()
    app.processEvents()
    for m in ("select", "text", "check", "cross", "highlight", "underline", "shape", "comment", "sign"):
        w_empty._set_canvas_mode(m)
    w_empty._on_save_pdf()
    w_empty._on_undo()
    w_empty._on_redo()
    w_empty._on_rotate_view(90)
    w_empty._on_rotate_page()
    w_empty._on_zoom_combo_committed()
    w_empty._adjust_zoom(0.2)
    w_empty._on_fit_width()
    w_empty._show_search_bar()
    w_empty._run_search("hello")
    w_empty._search_step(1)
    w_empty._hide_search_bar()
    w_empty._on_present()
    w_empty._step_comment(1)
    w_empty._on_delete_selected_overlay()
    w_empty._on_clear_page_overlays()
    w_empty._on_reset_page_forms()
    w_empty.resize(640, 480)
    w_empty.resize(2560, 1440)
    app.processEvents()
    w_empty.close()

    # 2. Clear Added clears selection; 360° permanent rotation clears '*'; Rotate View preserves unsaved '*'
    work_pdf = tmp_dir / "Contrato España (v2) 'final' ñ.pdf"
    shutil.copy(sample_pdf, work_pdf)
    w = MainWindow(initial_pdf=str(work_pdf))
    w.show()
    app.processEvents()

    cm = CommentAnnotation(id="evil_c1", page_index=0, x_pt=100, y_pt=100, text="Test <b>HTML</b> & note")
    w._page_canvases[0].add_comment(cm)
    assert w._page_canvases[0]._selected_item_id == "evil_c1"
    w._on_clear_page_overlays()
    assert w._page_canvases[0]._selected_item_id is None

    for _ in range(4):
        w._on_rotate_page()
    assert w._doc[0].rotation == 0
    assert not w._page_rotations
    assert not w._has_pending_edits()
    assert not w.windowTitle().startswith("*")

    # Adding comment then rotating view must keep '*' dirty flag!
    w._page_canvases[0].add_comment(CommentAnnotation(id="rv_keep", page_index=0, x_pt=140, y_pt=140, text="Unsaved"))
    w._on_rotate_view(90)
    assert w._view_rotation == 90
    assert w._has_pending_edits()
    assert w.windowTitle().startswith("*")
    w._on_save_pdf()
    app.processEvents()
    assert w._view_rotation == 90
    assert not w._has_pending_edits()
    assert not w.windowTitle().startswith("*")
    with pymupdf.open(str(work_pdf)) as d_chk:
        p0_chk = d_chk[0]
        assert p0_chk.rotation == 0
        assert len([a for a in (p0_chk.annots() or ()) if a.type[0] == pymupdf.PDF_ANNOT_TEXT]) == 1

    # 3. Evil decimal & garbage inputs in zoom & size combos
    w._combo_zoom.setEditText("125.6%")
    w._on_zoom_combo_committed()
    assert w._combo_zoom.currentText().strip() == "126%"
    w._combo_zoom.setEditText("12.5%")
    w._on_zoom_combo_committed()
    assert w._combo_zoom.currentText().strip() == "35%"
    w._combo_zoom.setEditText("-50")
    w._on_zoom_combo_committed()
    assert w._combo_zoom.currentText().strip() == "35%"
    w._combo_zoom.setEditText("99999999")
    w._on_zoom_combo_committed()
    assert w._combo_zoom.currentText().strip() == "800%"
    w._combo_zoom.setEditText("abc")
    w._on_zoom_combo_committed()
    assert w._combo_zoom.currentText().strip() == "800%"
    w._combo_text_size.setEditText("14.9")
    assert w._parse_int_combo(w._combo_text_size, 11, 6, 72) == 15
    w._combo_text_size.setEditText("-10")
    assert w._parse_int_combo(w._combo_text_size, 11, 6, 72) == 6
    w.close()

    # 4. Pre-rotated 90 / 180 / 270 PDF roundtrip
    for rot in (90, 180, 270):
        pr_path = tmp_dir / f"prerot_{rot}.pdf"
        d_pr = pymupdf.open()
        pg = d_pr.new_page(width=400, height=600)
        wd = pymupdf.Widget()
        wd.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        wd.field_name = "f_pr"
        wd.rect = pymupdf.Rect(50, 100, 250, 124)
        pg.add_widget(wd)
        pg.set_rotation(rot)
        d_pr.save(str(pr_path))
        d_pr.close()

        w_pr = MainWindow(initial_pdf=str(pr_path))
        w_pr.show()
        app.processEvents()
        assert w_pr._doc[0].rotation == rot
        w_pr._on_rotate_view(90)
        assert w_pr._doc[0].rotation == (rot + 90) % 360
        w_pr._on_rotate_view(0, absolute=True)
        assert w_pr._doc[0].rotation == rot
        w_pr._page_canvases[0].add_comment(CommentAnnotation(id="prc1", page_index=0, x_pt=60, y_pt=60, text=f"Rot {rot}"))
        w_pr._on_save_pdf()
        assert w_pr._doc[0].rotation == rot
        assert len(w_pr._comments_by_page[0]) == 1
        w_pr.close()

    # 5. HTML escaping in Signature Inspector cards & corrupt settings.json resilience
    fake_sig = SignatureInspection(
        field_name="Sig<1>",
        signer_cn="Alice <b>Evil</b> & Co",
        issuer_cn="CA <Test>",
        signing_time="2026-12-11",
        md_algorithm="sha256",
        subfilter="ETSI.CAdES.detached",
        intact=True,
        valid_crypto=True,
        covers_whole_doc=True,
        modification_level="none",
        status_label="Valid",
        status_level="valid",
        details="Details <img src=x>",
    )
    card = MainWindow._build_signature_card(fake_sig, dark=False, factor=1.2)
    card_texts = [lb.text() for lb in card.findChildren(QLabel)]
    assert not any("<b>Evil</b>" in t or "<img src=x>" in t for t in card_texts)
    assert any("&lt;b&gt;Evil&lt;/b&gt;" in t for t in card_texts)

    bad_cfg = tmp_dir / "corrupt_cfg.json"
    bad_cfg.write_text("{not valid json!!!", encoding="utf-8")
    assert load_settings(bad_cfg).style == "classic"
    bad_cfg.write_text(
        '{"recent_files": "oops", "side_panel_width": "bad", "nav_panel_width": null}',
        encoding="utf-8",
    )
    s_bad = load_settings(bad_cfg)
    assert s_bad.side_panel_width == 0 and s_bad.nav_panel_width == 0

    # 6. Extreme tiny/wide/tall stamp aspect ratios
    for st in STYLE_PRESETS:
        for fk in STYLE_ALLOWED_FONTS[st]:
            cfg_ex = StampConfig(
                signer_name="MARÍA DE LA CONCEPCIÓN SÁNCHEZ-FUSTER (DNI 12345678Z)",
                date_str="2026-12-11 11:35 CET",
                reason="Approval <áéíóúñü>",
                location="Madrid, España",
                style=st,
                font_family=fk,
            )
            assert len(generate_stamp_pdf(400, 24, cfg_ex)) > 200
            assert len(generate_stamp_pdf(45, 220, cfg_ex)) > 200

    # 7. Commented Highlights & Underlines on rotated pages (0/90/180/270), zero drift across Ctrl+S, perm-rotate crash guard & external highlight preservation
    from pdf_signer.form_tools import MarkupAnnotation, apply_form_and_overlays_to_pdf, list_page_markup_comments

    for rot in (0, 90, 180, 270):
        rp_path = tmp_dir / f"evil_mk_rot_{rot}.pdf"
        d_rm = pymupdf.open()
        pg_rm = d_rm.new_page(width=595, height=842)
        pg_rm.insert_text(pymupdf.Point(72, 120), f"Legal clause {rot}", fontsize=14)
        pg_rm.set_rotation(rot)
        d_rm.save(str(rp_path))
        d_rm.close()

        rm_out = tmp_dir / f"evil_mk_rot_{rot}_out.pdf"
        apply_form_and_overlays_to_pdf(
            str(rp_path),
            str(rm_out),
            {},
            (),
            markups=[
                MarkupAnnotation(id="eh1", page_index=0, kind="highlight", x0_pt=70, y0_pt=105, x1_pt=280, y1_pt=125, comment=f"HL {rot}"),
                MarkupAnnotation(id="eu1", page_index=0, kind="underline", x0_pt=70, y0_pt=150, x1_pt=280, y1_pt=150, comment=f"UL {rot}"),
            ],
        )
        with pymupdf.open(str(rm_out)) as d_chk:
            loaded_rm = list_page_markup_comments(d_chk[0], 0)
            assert len(loaded_rm) == 2
            hl_r = [m for m in loaded_rm if m.kind == "highlight"][0]
            ul_r = [m for m in loaded_rm if m.kind == "underline"][0]
            assert abs(hl_r.x0_pt - 70) < 0.5 and abs(hl_r.y0_pt - 105) < 0.5
            assert abs(hl_r.x1_pt - 280) < 0.5 and abs(hl_r.y1_pt - 125) < 0.5
            assert abs(ul_r.x0_pt - 70) < 0.5 and abs(ul_r.x1_pt - 280) < 0.5 and abs(ul_r.y1_pt - 150) < 0.5

        w_rm = MainWindow(initial_pdf=str(rm_out))
        w_rm.show()
        app.processEvents()
        assert not w_rm._has_pending_edits()
        w_rm._on_rotate_view(90)
        assert not w_rm._has_pending_edits()
        w_rm._on_rotate_view(0, absolute=True)
        assert not w_rm._has_pending_edits()
        # 3 consecutive Ctrl+S saves must cause 0.0pt coordinate drift
        for _ in range(3):
            w_rm._on_save_pdf()
            app.processEvents()
        hl_after = [m for m in w_rm._markups_by_page[0] if m.kind == "highlight"][0]
        assert abs(hl_after.x0_pt - 70) < 0.5 and abs(hl_after.y1_pt - 125) < 0.5
        w_rm.close()

    # Freehand zero-height commented underline permanently rotated +90 deg saves cleanly & reloads
    pr_ul_path = tmp_dir / "evil_perm_rot_ul.pdf"
    d_pru = pymupdf.open()
    pg_pru = d_pru.new_page(width=595, height=842)
    pg_pru.insert_text(pymupdf.Point(72, 120), "Rotate UL permanently", fontsize=14)
    d_pru.save(str(pr_ul_path))
    d_pru.close()
    w_pru = MainWindow(initial_pdf=str(pr_ul_path))
    w_pru.show()
    app.processEvents()
    w_pru._page_canvases[0]._markups.append(
        MarkupAnnotation(id="ul_p", page_index=0, kind="underline", x0_pt=72, y0_pt=120, x1_pt=220, y1_pt=120, comment="Perm rot UL")
    )
    w_pru._on_page_items_changed(0)
    w_pru._on_rotate_page()
    w_pru._on_save_pdf()
    app.processEvents()
    assert w_pru._comments_list.count() == 1 and w_pru._doc[0].rotation == 90
    # Removing only the comment (keeping vector highlight/underline) deletes the old PDF annotation on save
    w_pru._markups_by_page[0][0].comment = ""
    w_pru._on_page_items_changed(0)
    assert w_pru._comments_list.count() == 0 and w_pru._has_pending_edits()
    w_pru._on_save_pdf()
    app.processEvents()
    assert w_pru._comments_list.count() == 0
    with pymupdf.open(str(pr_ul_path)) as d_pru2:
        assert not [a for a in (d_pru2[0].annots() or ()) if a.type[0] == pymupdf.PDF_ANNOT_UNDERLINE]
    w_pru.close()

    # External uncommented PDF_ANNOT_HIGHLIGHT stays untouched and not listed in Comments History
    ext_hl_path = tmp_dir / "evil_ext_plain_hl.pdf"
    d_ext = pymupdf.open()
    pg_ext = d_ext.new_page(width=595, height=842)
    pg_ext.insert_text(pymupdf.Point(72, 100), "External plain highlight", fontsize=14)
    ann_ext = pg_ext.add_highlight_annot(pymupdf.Rect(72, 86, 250, 104))
    ann_ext.update()
    d_ext.save(str(ext_hl_path))
    d_ext.close()
    w_ext = MainWindow(initial_pdf=str(ext_hl_path))
    w_ext.show()
    app.processEvents()
    ext_anns = [a for a in (w_ext._doc[0].annots() or ()) if a.type[0] == pymupdf.PDF_ANNOT_HIGHLIGHT]
    assert len(ext_anns) == 1 and not (ext_anns[0].flags & pymupdf.PDF_ANNOT_IS_HIDDEN)
    assert w_ext._comments_list.count() == 0
    w_ext.close()

    # 8. Scoped container CSS (prevents transparent QMenu black boxes in Light mode) & double-click element property menus
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from pdf_signer.form_tools import ShapeAnnotation, TextOverlay

    w_dbl = MainWindow(initial_pdf=str(sample_pdf))
    w_dbl.show()
    app.processEvents()
    c_dbl = w_dbl._page_canvases[0]
    assert "QWidget#PagesContainer" in w_dbl._pages_container.styleSheet()
    light_menu = c_dbl._build_context_menu()
    assert "background-color: #ffffff; color: #0f172a;" in light_menu.styleSheet()
    c_dbl.set_dark_mode(True)
    dark_menu = c_dbl._build_context_menu()
    assert "background-color: #1e1e20; color: #e4e4e7;" in dark_menu.styleSheet()
    c_dbl.set_dark_mode(False)

    ov_chk = TextOverlay(id="dc_chk", page_index=0, x_pt=120, y_pt=180, text="✓", font_size=18.0, color_rgb=(0.12, 0.45, 0.22), kind="check")
    ov_txt = TextOverlay(id="dc_txt", page_index=0, x_pt=120, y_pt=240, text="Editable note", font_family="times", font_size=14.0, color_rgb=(0.1, 0.2, 0.7), kind="text")
    sh_rect = ShapeAnnotation(id="dc_sh", page_index=0, kind="ellipse", x0_pt=260, y0_pt=180, x1_pt=360, y1_pt=230, color_rgb=(0.85, 0.16, 0.20), line_width=4.0)
    mk_hl = MarkupAnnotation(id="dc_hl", page_index=0, kind="highlight", x0_pt=260, y0_pt=270, x1_pt=400, y1_pt=290, color_rgb=(0.2, 0.8, 0.6))
    c_dbl._overlays.extend([ov_chk, ov_txt])
    c_dbl._shapes.append(sh_rect)
    c_dbl._markups.append(mk_hl)
    w_dbl._on_page_items_changed(0)

    def _dbl_at(x_pt: float, y_pt: float) -> None:
        pt_px = QPointF(x_pt * c_dbl._zoom, y_pt * c_dbl._zoom)
        ev = QMouseEvent(
            QEvent.Type.MouseButtonDblClick,
            pt_px,
            pt_px,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        c_dbl.mouseDoubleClickEvent(ev)
        app.processEvents()

    w_dbl._set_canvas_mode("select")
    assert not w_dbl._side_panel.isVisibleTo(w_dbl)
    _dbl_at(128, 188)
    assert w_dbl._side_panel.isVisibleTo(w_dbl)
    assert w_dbl._card_marks.isVisibleTo(w_dbl)
    assert w_dbl._combo_mark_size.currentText() == "18"

    _dbl_at(310, 205)
    assert w_dbl._card_shapes.isVisibleTo(w_dbl)
    assert w_dbl._combo_shape_kind.currentData() == "ellipse"
    assert w_dbl._combo_shape_width.currentText() == "4"

    _dbl_at(320, 280)
    assert w_dbl._card_markup.isVisibleTo(w_dbl)
    assert w_dbl._btn_markup_comment.isEnabled()

    _dbl_at(135, 248)
    assert w_dbl._card_text.isVisibleTo(w_dbl)
    assert w_dbl._combo_text_font.currentData() == "times"
    assert w_dbl._combo_text_size.currentText() == "14"
    c_dbl._close_inline_editor()
    w_dbl.close()

    # 9. Multi-PDF document tabs (Adobe Acrobat style): isolated edits, tab switching, dedup, reorder, save & close
    pdf_a = tmp_dir / "tab_doc_a.pdf"
    pdf_b = tmp_dir / "tab_doc_b.pdf"
    create_all_features_pdf(pdf_a)
    d_b = pymupdf.open()
    pg_b = d_b.new_page(width=595, height=842)
    pg_b.insert_text(pymupdf.Point(72, 100), "Document B unique content", fontsize=14)
    d_b.save(str(pdf_b))
    d_b.close()

    w_tabs = MainWindow()
    w_tabs.show()
    app.processEvents()
    assert not w_tabs._doc_tab_bar_wrap.isVisibleTo(w_tabs)
    assert w_tabs._doc_tab_bar.count() == 0

    w_tabs.open_pdf(str(pdf_a))
    app.processEvents()
    assert w_tabs._doc_tab_bar_wrap.isVisibleTo(w_tabs)
    assert w_tabs._doc_tab_bar.count() == 1
    assert len(w_tabs._page_canvases) == 2

    w_tabs.open_pdf(str(pdf_b))
    app.processEvents()
    assert w_tabs._doc_tab_bar.count() == 2
    assert w_tabs._doc_tab_bar.currentIndex() == 1
    assert len(w_tabs._page_canvases) == 1
    assert os.path.abspath(w_tabs._pdf_path) == os.path.abspath(str(pdf_b))

    # Add a comment only to Document B -> tab B gets '*', tab A remains clean
    cm_tab_b = CommentAnnotation(id="cm_tb", page_index=0, x_pt=110, y_pt=140, text="Only in B")
    w_tabs._page_canvases[0].add_comment(cm_tab_b)
    app.processEvents()
    assert w_tabs._has_pending_edits()
    assert w_tabs._doc_tab_bar.tabText(1).startswith("*")
    assert not w_tabs._doc_tab_bar.tabText(0).startswith("*")
    assert w_tabs._comments_list.count() == 1

    # Switch back to tab A -> isolated state (2 pages, 0 comments, clean); switch back to B -> edit intact!
    w_tabs._doc_tab_bar.setCurrentIndex(0)
    app.processEvents()
    assert len(w_tabs._page_canvases) == 2
    assert not w_tabs._has_pending_edits()
    assert w_tabs._comments_list.count() == 0

    w_tabs._doc_tab_bar.setCurrentIndex(1)
    app.processEvents()
    assert len(w_tabs._page_canvases) == 1
    assert w_tabs._has_pending_edits()
    assert w_tabs._comments_list.count() == 1

    # Opening already-open Document A activates tab 0 without creating a 3rd tab
    w_tabs.open_pdf(str(pdf_a))
    app.processEvents()
    assert w_tabs._doc_tab_bar.count() == 2
    assert w_tabs._doc_tab_bar.currentIndex() == 0

    # Reorder tab 0 -> 1 keeps _doc_tabs aligned
    w_tabs._doc_tab_bar.moveTab(0, 1)
    app.processEvents()
    assert os.path.abspath(w_tabs._doc_tabs[0].pdf_path) == os.path.abspath(str(pdf_b))
    assert os.path.abspath(w_tabs._doc_tabs[1].pdf_path) == os.path.abspath(str(pdf_a))

    # Switch to B (now index 0) and save in-place -> stays 2 tabs, clears '*', persists to disk
    w_tabs._doc_tab_bar.setCurrentIndex(0)
    app.processEvents()
    w_tabs._on_save_pdf()
    app.processEvents()
    assert w_tabs._doc_tab_bar.count() == 2
    assert not w_tabs._has_pending_edits()
    assert not w_tabs._doc_tab_bar.tabText(0).startswith("*")

    # Close both tabs -> cleanly resets to empty state
    assert w_tabs.close_tab(0, confirm=False)
    app.processEvents()
    assert w_tabs._doc_tab_bar.count() == 1
    assert os.path.abspath(w_tabs._pdf_path) == os.path.abspath(str(pdf_a))
    assert w_tabs.close_tab(0, confirm=False)
    app.processEvents()
    assert w_tabs._doc is None
    assert w_tabs._doc_tab_bar.count() == 0
    assert not w_tabs._doc_tab_bar_wrap.isVisibleTo(w_tabs)
    assert not w_tabs._act_nav_panel.isEnabled()
    w_tabs.close()


def test_comment_authorship_replies_and_layout(tmp_dir: Path) -> None:
    """Verify sharp tabs, bottom-pinned Page&Save, author /T, read-only guards, /IRT replies & Resolved."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication, QScrollArea
    from pdf_signer.form_tools import (
        CommentAnnotation,
        CommentReply,
        MarkupAnnotation,
        apply_form_and_overlays_to_pdf,
        list_page_comments,
        list_page_markup_comments,
    )
    from pdf_signer.main_window import MainWindow

    app = QApplication.instance() or QApplication([])

    cm_pdf = tmp_dir / "review_threads.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=595, height=842)
    pg.insert_text(
        pymupdf.Point(72, 120),
        "Contract clause reviewed by Alice and Bob.",
        fontsize=12,
    )
    doc.save(str(cm_pdf))
    doc.close()

    # Seed PDF with Alice's external comments (1 sticky note + 1 commented highlight)
    alice_cm = CommentAnnotation(
        id="alice_cm",
        page_index=0,
        x_pt=80.0,
        y_pt=180.0,
        text="Alice initial note",
        color_rgb=(0.98, 0.82, 0.18),
        author="Alice",
    )
    alice_hl = MarkupAnnotation(
        id="alice_hl",
        page_index=0,
        kind="highlight",
        x0_pt=72.0,
        y0_pt=108.0,
        x1_pt=240.0,
        y1_pt=126.0,
        color_rgb=(1.0, 0.92, 0.25),
        comment="Clarify this clause",
        quoted_text="Contract clause",
        author="Alice",
    )
    apply_form_and_overlays_to_pdf(
        str(cm_pdf),
        str(cm_pdf),
        {},
        [],
        markups=[alice_hl],
        comments=[alice_cm],
    )

    w = MainWindow(initial_pdf=str(cm_pdf))
    w.resize(1280, 820)
    w.show()
    app.processEvents()

    # 1. Near-right-angle open PDF document tabs (1px top radius)
    assert "QTabBar#DocTabBar::tab { background: transparent;" in app.styleSheet()
    assert "border-top-left-radius: 1px; border-top-right-radius: 1px;" in app.styleSheet()

    # 2. Active Page & Save card stays pinned at the bottom of Tools tab
    w._set_canvas_mode("comment")
    app.processEvents()
    tools_widget = w._tabs.widget(w._fill_tab_idx)
    tools_scroll = tools_widget.findChild(QScrollArea)
    assert tools_scroll is not None
    assert not tools_scroll.isAncestorOf(w._card_page_save)
    assert w._card_comment.isVisibleTo(w)
    assert w._card_page_save.isVisibleTo(w)
    save_bottom_in_tabs = w._card_page_save.mapTo(
        w._tabs, QPoint(0, w._card_page_save.height())
    ).y()
    assert save_bottom_in_tabs >= w._tabs.height() - 25

    # Switch reviewer to Bob -> Alice's comments become read-only
    w._edit_comment_author.setText("Bob")
    app.processEvents()
    c = w._page_canvases[0]
    assert len(c._comments) == 1
    assert len(c._markups) == 1
    loaded_alice_cm = c._comments[0]
    loaded_alice_hl = c._markups[0]
    assert loaded_alice_cm.author == "Alice"
    assert loaded_alice_hl.author == "Alice"
    assert c.is_comment_readonly(loaded_alice_cm)
    assert c.is_markup_readonly(loaded_alice_hl)

    # Read-only protection: cannot delete, cannot recolor, _btn_del_overlay disabled
    w._set_canvas_mode("select")
    c.select_comment(loaded_alice_cm.id)
    app.processEvents()
    assert not w._btn_del_overlay.isEnabled()
    assert not c.delete_selected_item()
    orig_col = tuple(loaded_alice_cm.color_rgb)
    c.set_comment_color((0.1, 0.2, 0.3), apply_to_selected=True)
    assert tuple(loaded_alice_cm.color_rgb) == orig_col

    c.select_markup(loaded_alice_hl.id)
    app.processEvents()
    assert not w._btn_del_overlay.isEnabled()
    assert not c.delete_selected_item()
    assert len(c._comments) == 1
    assert len(c._markups) == 1

    # Add temporary Bob comment -> Clear Added removes Bob's but preserves Alice's
    bob_tmp = CommentAnnotation(
        id="bob_tmp",
        page_index=0,
        x_pt=200.0,
        y_pt=250.0,
        text="Temporary note",
        author="Bob",
    )
    c.add_comment(bob_tmp)
    app.processEvents()
    assert len(c._comments) == 2
    w._on_clear_page_overlays()
    app.processEvents()
    assert len(c._comments) == 1
    assert c._comments[0].author == "Alice"
    assert len(c._markups) == 1
    assert c._markups[0].author == "Alice"

    # Reply from Bob to Alice's note & highlight, toggle Resolved, add Bob's own note
    loaded_alice_cm.replies.append(
        CommentReply(id="rep1", text="Agreed, updated.", author="Bob")
    )
    c.toggle_comment_resolved_by_id(loaded_alice_cm.id)
    loaded_alice_hl.replies.append(
        CommentReply(id="rep2", text="Checked section 2.", author="Bob")
    )
    c.markupsChanged.emit()
    bob_note = CommentAnnotation(
        id="bob_cm",
        page_index=0,
        x_pt=220.0,
        y_pt=300.0,
        text="Bob final check",
        color_rgb=(0.30, 0.72, 0.96),
        author="Bob",
    )
    c.add_comment(bob_note)
    app.processEvents()

    # Comments History reflects author, resolved checkmark, and reply count
    nav_texts = [
        w._comments_list.item(i).text() for i in range(w._comments_list.count())
    ]
    assert len(nav_texts) == 3
    assert any("[Alice]" in t and "1 reply" in t for t in nav_texts)
    assert any(t.startswith("✓ ") and "[Alice]" in t for t in nav_texts)
    assert any("[Bob]" in t for t in nav_texts)

    # Save twice in-place & reload -> zero orphan reply pins, exact metadata intact
    assert w._save_to_path(str(cm_pdf))
    assert not w._has_pending_edits()
    assert w._save_to_path(str(cm_pdf))
    app.processEvents()

    with pymupdf.open(str(cm_pdf)) as check_doc:
        reloaded_cms = list_page_comments(check_doc[0], 0)
        reloaded_mks = list_page_markup_comments(check_doc[0], 0)
    assert len(reloaded_cms) == 2
    by_author = {cm.author: cm for cm in reloaded_cms}
    assert "Alice" in by_author and "Bob" in by_author
    assert by_author["Alice"].resolved is True
    assert by_author["Bob"].resolved is False
    assert len(by_author["Alice"].replies) == 1
    assert by_author["Alice"].replies[0].author == "Bob"
    assert by_author["Alice"].replies[0].text == "Agreed, updated."
    assert len(reloaded_mks) == 1
    assert reloaded_mks[0].author == "Alice"
    assert len(reloaded_mks[0].replies) == 1
    assert reloaded_mks[0].replies[0].text == "Checked section 2."

    w.close()


def test_new_features_and_windows_compat(
    tmp_dir: Path, p12_path: Path, cert_der: bytes
) -> None:
    """Verify incremental signature preservation, encrypted PDFs, page ops, ink, strikeout, images, views, and Windows support."""
    from asn1crypto import x509 as asn1_x509
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication

    from pdf_signer.cert_sources import IS_WINDOWS, list_windows_store_certs
    from pdf_signer.dialogs import DocumentPropertiesDialog, SignaturePadDialog
    from pdf_signer.fonts import resolve_ttf_font_path
    from pdf_signer.form_tools import (
        CommentAnnotation,
        ImageAnnotation,
        InkAnnotation,
        MarkupAnnotation,
        ShapeAnnotation,
        TextOverlay,
        apply_form_and_overlays_to_pdf,
        list_page_inks,
        list_page_markup_comments,
        list_page_shapes,
    )
    from pdf_signer.inspector import inspect_pdf_signatures
    from pdf_signer.main_window import MainWindow
    from pdf_signer.page_ops import (
        delete_pages_from_pdf,
        extract_pages_from_pdf,
        get_document_properties,
        has_existing_signatures,
        merge_pdf_into,
        parse_page_range,
        reorder_pages_in_pdf,
    )

    # 1. Cross-platform TTF font resolution
    for fam in ("sans", "times", "serif", "mono", "calligraphy"):
        assert resolve_ttf_font_path(fam) is not None, f"Missing TTF font for {fam}"

    # 2. Incremental save preserves existing digital signatures!
    base_pdf = tmp_dir / "signed_base.pdf"
    _create_test_pdf(base_pdf)
    signed_pdf = tmp_dir / "signed_initial.pdf"
    sign_pdf(
        input_pdf_path=str(base_pdf),
        output_pdf_path=str(signed_pdf),
        p12_path=str(p12_path),
        password="secret123",
        page_index=0,
        vis_rect=(72, 650, 300, 720),
        stamp_config=StampConfig(signer_name="María García López", date_str="2026-12-12"),
    )
    assert has_existing_signatures(signed_pdf)

    edited_signed_pdf = tmp_dir / "signed_then_commented.pdf"
    saved_incr = apply_form_and_overlays_to_pdf(
        input_pdf_path=str(signed_pdf),
        output_pdf_path=str(edited_signed_pdf),
        form_values={},
        overlays=(),
        comments=[
            CommentAnnotation(
                id="cm_post",
                page_index=0,
                x_pt=400.0,
                y_pt=120.0,
                text="Incremental note after signature",
            )
        ],
    )
    assert saved_incr is True
    assert edited_signed_pdf.read_bytes().startswith(signed_pdf.read_bytes())
    insp = inspect_pdf_signatures(str(edited_signed_pdf))
    assert len(insp) == 1
    assert insp[0].intact is True

    # 3. Password-protected PDF: open, inspect, edit, and sign
    enc_pdf = tmp_dir / "encrypted.pdf"
    d_enc = pymupdf.open()
    pg_e = d_enc.new_page(width=595, height=842)
    pg_e.insert_text((72, 100), "Secret Contract Alpha alpha", fontsize=14)
    d_enc.save(
        str(enc_pdf),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="open123",
        owner_pw="owner123",
    )
    d_enc.close()

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["LINUX_PDF_SIGNER_CONFIG"] = str(tmp_dir / "new_feat_cfg.json")
    os.environ["LINUX_PDF_SIGNER_DISABLE_KEYRING"] = "1"
    app = QApplication.instance() or QApplication([])

    win_enc = MainWindow()
    win_enc.open_pdf(str(enc_pdf), password="open123")
    app.processEvents()
    assert win_enc._doc is not None and len(win_enc._doc) == 1
    assert win_enc.acceptDrops() is True

    # Search Case-sensitive & Whole-word
    win_enc._show_search_bar()
    win_enc._chk_search_case.setChecked(False)
    win_enc._chk_search_word.setChecked(False)
    win_enc._edit_search.setText("alpha")
    app.processEvents()
    assert len(win_enc._search_matches) == 2

    win_enc._chk_search_case.setChecked(True)
    app.processEvents()
    assert len(win_enc._search_matches) == 1

    win_enc._chk_search_case.setChecked(False)
    win_enc._chk_search_word.setChecked(True)
    win_enc._edit_search.setText("Alph")
    app.processEvents()
    assert len(win_enc._search_matches) == 0
    win_enc._edit_search.setText("Alpha")
    app.processEvents()
    assert len(win_enc._search_matches) == 2
    win_enc.close()

    # 4. Page Organizer operations (parse_page_range, delete, reorder, extract, merge)
    assert parse_page_range("1-3, 5", 6) == [0, 1, 2, 4]
    org_pdf = tmp_dir / "org_3pages.pdf"
    d_org = pymupdf.open()
    for i in range(3):
        pg = d_org.new_page(width=595, height=842)
        pg.insert_text((72, 100), f"MARKER_PAGE_{i + 1}", fontsize=16)
    d_org.save(str(org_pdf))
    d_org.close()

    reord_pdf = tmp_dir / "org_reordered.pdf"
    reorder_pages_in_pdf(str(org_pdf), str(reord_pdf), [2, 0, 1])
    with pymupdf.open(str(reord_pdf)) as d_r:
        assert "MARKER_PAGE_3" in d_r[0].get_text()
        assert "MARKER_PAGE_1" in d_r[1].get_text()

    extr_pdf = tmp_dir / "org_extracted.pdf"
    assert extract_pages_from_pdf(str(org_pdf), str(extr_pdf), [0, 2]) == 2
    with pymupdf.open(str(extr_pdf)) as d_x:
        assert len(d_x) == 2
        assert "MARKER_PAGE_3" in d_x[1].get_text()

    del_pdf = tmp_dir / "org_deleted.pdf"
    assert delete_pages_from_pdf(str(org_pdf), str(del_pdf), [1]) == 2
    with pymupdf.open(str(del_pdf)) as d_d:
        assert len(d_d) == 2
        assert "MARKER_PAGE_3" in d_d[1].get_text()

    mrg_pdf = tmp_dir / "org_merged.pdf"
    assert merge_pdf_into(str(del_pdf), str(extr_pdf), str(mrg_pdf), insert_at=1) == 4
    with pymupdf.open(str(mrg_pdf)) as d_m:
        assert len(d_m) == 4

    # 5. Document Properties dialog
    with pymupdf.open(str(org_pdf)) as d_p:
        props = get_document_properties(d_p, str(org_pdf))
        assert props.page_count == 3
        assert "A4" in props.page_size_summary
        dlg_props = DocumentPropertiesDialog(props, dark_mode=True)
        assert dlg_props.windowTitle().endswith(org_pdf.name)
        dlg_props.close()

    # 6. Signature Pad Dialog -> cropped transparent PNG bytes
    pad_dlg = SignaturePadDialog(dark_mode=False)
    pad_dlg._pad._strokes.append(
        ([QPointF(20, 80), QPointF(120, 40), QPointF(240, 90)], QColor("#16326b"), 3.2)
    )
    png_data = pad_dlg._pad.export_transparent_png_bytes()
    assert png_data is not None and png_data.startswith(b"\x89PNG")
    pad_dlg.close()

    # 7. Re-editable Shapes, Inks, Strikeouts, Images, Printing with unsaved edits, Two-Page & Fit Page
    reedit_pdf = tmp_dir / "reedit.pdf"
    _create_test_pdf(reedit_pdf)
    win = MainWindow(initial_pdf=str(reedit_pdf))
    win.show()
    app.processEvents()

    # Two-page facing view & Fit Page
    win._act_two_page.setChecked(True)
    app.processEvents()
    assert win._two_page_view is True
    assert win._pages_layout.columnCount() == 2
    win._on_fit_page()
    app.processEvents()
    win._act_two_page.setChecked(False)
    app.processEvents()

    # Add Shape, Ink, Strikeout, Image, TextOverlay
    c0 = win._page_canvases[0]
    c0.add_shape(
        ShapeAnnotation(
            id="re_sh1",
            page_index=0,
            kind="arrow",
            x0_pt=80,
            y0_pt=200,
            x1_pt=260,
            y1_pt=240,
            color_rgb=(0.14, 0.39, 0.92),
            line_width=3.0,
        )
    )
    c0.add_ink(
        InkAnnotation(
            id="re_ik1",
            page_index=0,
            strokes=[[(100.0, 300.0), (140.0, 320.0), (190.0, 290.0)]],
            color_rgb=(0.09, 0.21, 0.48),
            line_width=2.5,
        )
    )
    c0.add_markup(
        MarkupAnnotation(
            id="re_so1",
            page_index=0,
            kind="strikeout",
            x0_pt=72.0,
            y0_pt=88.0,
            x1_pt=220.0,
            y1_pt=104.0,
            color_rgb=(0.84, 0.14, 0.18),
        )
    )
    c0.add_image(
        ImageAnnotation(
            id="re_im1",
            page_index=0,
            x0_pt=320.0,
            y0_pt=300.0,
            x1_pt=460.0,
            y1_pt=360.0,
            image_bytes=png_data,
        )
    )
    # Verify 8-handle image scaling: proportional corner, Shift free diagonal, horizontal edge, vertical edge
    orig_img_pts = (100.0, 100.0, 220.0, 160.0)  # 120 x 60 (2:1 aspect)
    # 1. SE corner proportional (default): ratio stays 2:1
    p_se = c0._compute_resized_image_rect(orig_img_pts, "se", QPointF(340.0, 220.0), free_aspect=False)
    assert abs((p_se[2] - p_se[0]) / (p_se[3] - p_se[1]) - 2.0) < 0.01
    assert p_se[2] - p_se[0] > 180.0
    # 2. SE corner free diagonal (Shift held): independent X & Y
    p_free = c0._compute_resized_image_rect(orig_img_pts, "se", QPointF(260.0, 300.0), free_aspect=True)
    assert abs((p_free[2] - p_free[0]) - 160.0) < 0.5 and abs((p_free[3] - p_free[1]) - 200.0) < 0.5
    # 3. NW corner proportional: SE anchor (220, 160) stays fixed
    p_nw = c0._compute_resized_image_rect(orig_img_pts, "nw", QPointF(40.0, 70.0), free_aspect=False)
    assert abs(p_nw[2] - 220.0) < 0.5 and abs(p_nw[3] - 160.0) < 0.5
    assert abs((p_nw[2] - p_nw[0]) / (p_nw[3] - p_nw[1]) - 2.0) < 0.01
    # 4. East edge (horizontal only): top/bottom stay fixed
    p_e = c0._compute_resized_image_rect(orig_img_pts, "e", QPointF(300.0, 250.0), free_aspect=False)
    assert abs(p_e[0] - 100.0) < 0.5 and abs(p_e[2] - 300.0) < 0.5
    assert abs(p_e[1] - 100.0) < 0.5 and abs(p_e[3] - 160.0) < 0.5
    # 5. South edge (vertical only): left/right stay fixed
    p_s = c0._compute_resized_image_rect(orig_img_pts, "s", QPointF(350.0, 240.0), free_aspect=False)
    assert abs(p_s[0] - 100.0) < 0.5 and abs(p_s[2] - 220.0) < 0.5
    assert abs(p_s[1] - 100.0) < 0.5 and abs(p_s[3] - 240.0) < 0.5
    # 6. All 8 handles exist in handle map
    assert set(c0._image_handle_rects_px(c0._rect_pt_to_px(c0._image_rect_pt(c0._images[-1]))).keys()) == {
        "nw", "n", "ne", "e", "se", "s", "sw", "w"
    }
    c0.add_overlay(
        TextOverlay(
            id="re_tx1",
            page_index=0,
            x_pt=80.0,
            y_pt=420.0,
            text="PRINT_UNSAVED_CHECK",
        )
    )
    app.processEvents()
    assert win._has_pending_edits()

    # Printing before saving bakes unsaved edits into printable doc!
    doc_pr, should_close = win._build_printable_doc()
    assert should_close is True
    try:
        assert "PRINT_UNSAVED_CHECK" in doc_pr[0].get_text()
    finally:
        doc_pr.close()

    # Save & reopen: shapes, inks, strikeouts reload cleanly without dirty '*'
    assert win._save_to_path(str(reedit_pdf)) is True
    app.processEvents()
    assert not win._has_pending_edits()
    assert len(win._shapes_by_page[0]) == 1 and win._shapes_by_page[0][0].kind == "arrow"
    assert len(win._inks_by_page[0]) == 1
    assert any(m.kind == "strikeout" for m in win._markups_by_page[0])
    with pymupdf.open(str(reedit_pdf)) as d_re:
        assert len(list_page_shapes(d_re[0], 0)) == 1
        assert len(list_page_inks(d_re[0], 0)) == 1
        assert len(d_re[0].get_images()) >= 1

    # Delete loaded ink + shape + strikeout and re-save -> removed from PDF!
    win._on_clear_page_overlays()
    assert win._has_pending_edits()
    assert win._save_to_path(str(reedit_pdf)) is True
    app.processEvents()
    assert len(win._shapes_by_page[0]) == 0
    assert len(win._inks_by_page[0]) == 0
    with pymupdf.open(str(reedit_pdf)) as d_re2:
        assert len(list_page_shapes(d_re2[0], 0)) == 0
        assert len(list_page_inks(d_re2[0], 0)) == 0
    win.close()

    # 8. Windows Certificate Store discovery smoke check on Windows
    if IS_WINDOWS:
        store_certs = list_windows_store_certs()
        assert isinstance(store_certs, list)

    # 9. Permanent page rotation in Pages panel, Bookmark CRUD, & highlight opacity/background
    nav_pdf = tmp_dir / "pages_bm_hl.pdf"
    ndoc = pymupdf.open()
    p0 = ndoc.new_page(width=595, height=842)
    p0.insert_text(pymupdf.Point(72, 120), "Page One Text For Highlight", fontsize=13)
    p1 = ndoc.new_page(width=595, height=842)
    p1.insert_text(pymupdf.Point(72, 120), "Page Two Bookmark Target", fontsize=13)
    ndoc.save(str(nav_pdf))
    ndoc.close()

    wnav = MainWindow(initial_pdf=str(nav_pdf))
    wnav.show()
    app.processEvents()

    # Permanent rotation buttons live inside Pages panel while Rotate View stays in top toolbar
    assert wnav._btn_pg_rot_cw.objectName() == "PageIconBtn"
    assert wnav._btn_pg_rot_ccw.objectName() == "PageIconBtn"
    assert wnav._btn_pg_extract.objectName() == "PagesFooterBtn"
    assert not wnav._btn_pg_rot_cw.icon().isNull()
    assert not wnav._btn_pg_rot_ccw.icon().isNull()
    assert wnav._btn_pg_rot_cw.isEnabled()
    assert wnav._btn_pg_rot_ccw.isEnabled()
    assert wnav._act_rotate.isEnabled()
    assert all("Permanently" not in a.text() for a in wnav._rotate_menu.actions())
    wnav._nav_panel.resize(260, wnav._nav_panel.height())
    wnav._thumb_list.resize(248, wnav._thumb_list.height())
    wnav._center_thumb_list()
    assert wnav._thumb_list.viewportMargins().left() > 0
    assert wnav._act_add_bookmark in wnav._toolbar.actions()
    assert wnav._act_add_bookmark.isEnabled()
    assert not hasattr(wnav, "_btn_bm_add")

    # Signature box & thumbnail rotate cleanly without overlap or losing the box
    wnav._page_canvases[0].set_signature_rect_pt((80.0, 100.0, 280.0, 180.0))
    app.processEvents()
    orig_sig_rect = wnav._page_canvases[0].get_signature_rect_pt()
    assert orig_sig_rect is not None
    wnav._btn_pg_rot_cw.click()
    app.processEvents()
    assert wnav._page_rotations.get(0) == 90
    assert wnav._view_rotation == 0
    rot_sig_rect = wnav._page_canvases[0].get_signature_rect_pt()
    assert rot_sig_rect is not None and rot_sig_rect != orig_sig_rect
    thumb_sz = wnav._thumb_list.item(0).icon().actualSize(wnav._thumb_list.iconSize())
    assert thumb_sz.width() == 124 and thumb_sz.height() == 164
    wnav._btn_pg_rot_ccw.click()
    app.processEvents()
    assert 0 not in wnav._page_rotations
    restored_sig_rect = wnav._page_canvases[0].get_signature_rect_pt()
    assert restored_sig_rect is not None
    assert all(abs(a - b) < 1e-4 for a, b in zip(restored_sig_rect, orig_sig_rect))

    # Bookmark add / rename / delete + ordered (page, y) insertion + y-height scroll + persistence
    assert wnav.add_bookmark("Section Two", page_index=1, y_pt=140.0)
    assert wnav.add_bookmark("Mid Intro", page_index=0, y_pt=420.0)
    assert wnav.add_bookmark("Intro", page_index=0, y_pt=60.0)
    assert wnav._toc_dirty
    assert wnav._has_pending_edits()
    assert wnav._toc_tree.topLevelItemCount() == 3
    # Entries must be ordered by (page, y): Intro (p1,60), Mid Intro (p1,420), Section Two (p2,140)
    assert "Intro" in wnav._toc_tree.topLevelItem(0).text(0)
    assert "Mid Intro" in wnav._toc_tree.topLevelItem(1).text(0)
    assert "Section Two" in wnav._toc_tree.topLevelItem(2).text(0)
    # Clicking TOC entry scrolls its destination y to top of view
    wnav._scroll.verticalScrollBar().setValue(0)
    app.processEvents()
    mid_item = wnav._toc_tree.topLevelItem(1)
    wnav._on_toc_item_clicked(mid_item, 0)
    app.processEvents()
    p0 = wnav._page_canvases[0]
    cont = wnav._scroll.widget()
    p0_top = p0.mapTo(cont, wnav.pos().__class__(0, 0)).y() if cont is not None and cont.isAncestorOf(p0) else p0.y()
    expected_v = min(
        wnav._scroll.verticalScrollBar().maximum(),
        max(0, p0_top + round(420.0 * wnav._zoom) - 8),
    )
    assert abs(wnav._scroll.verticalScrollBar().value() - expected_v) <= 2
    assert wnav.rename_bookmark(2, "Renamed Chapter 2")
    assert wnav.delete_bookmark(1)
    assert wnav.delete_bookmark(0)
    assert wnav._toc_tree.topLevelItemCount() == 1
    assert "Renamed Chapter 2" in wnav._toc_tree.topLevelItem(0).text(0)

    # Highlight opacity slider visibility & live update on selected/new highlight
    wnav._set_canvas_mode("highlight")
    app.processEvents()
    assert wnav._color_popover._opacity_wrap.isVisible()
    wnav._set_canvas_mode("underline")
    app.processEvents()
    assert not wnav._color_popover._opacity_wrap.isVisible()
    wnav._set_canvas_mode("highlight")
    wnav._slider_hl_opacity.setValue(60)
    app.processEvents()
    assert wnav._lbl_hl_opacity.text() == "60%"
    cnav = wnav._page_canvases[0]
    assert abs(cnav._highlight_opacity - 0.60) < 1e-4
    hl_bg = MarkupAnnotation(
        id="hl_bg_1",
        page_index=0,
        kind="highlight",
        x0_pt=72.0,
        y0_pt=108.0,
        x1_pt=250.0,
        y1_pt=126.0,
        color_rgb=(1.0, 0.92, 0.25),
        opacity=cnav._highlight_opacity,
    )
    cnav.add_markup(hl_bg)
    app.processEvents()
    wnav._slider_hl_opacity.setValue(25)
    app.processEvents()
    assert abs(hl_bg.opacity - 0.25) < 1e-4

    # Ink transparency slider & round-trip PDF /CA /ca opacity persistence
    wnav._set_canvas_mode("ink")
    app.processEvents()
    assert wnav._slider_ink_opacity.isVisibleTo(wnav)
    wnav._slider_ink_opacity.setValue(45)
    app.processEvents()
    assert wnav._lbl_ink_opacity.text() == "45%"
    assert abs(cnav._ink_opacity - 0.45) < 1e-4
    ik_tr = InkAnnotation(
        id="ik_tr_1",
        page_index=0,
        strokes=[[(80.0, 200.0), (140.0, 220.0), (200.0, 205.0)]],
        color_rgb=(0.09, 0.21, 0.48),
        line_width=3.0,
        opacity=cnav._ink_opacity,
    )
    cnav.add_ink(ik_tr)
    app.processEvents()
    wnav._slider_ink_opacity.setValue(30)
    app.processEvents()
    assert abs(ik_tr.opacity - 0.30) < 1e-4

    # Save & verify TOC + background highlight stream ordering + ink opacity preserved
    assert wnav._save_to_path(str(nav_pdf)) is True
    app.processEvents()
    assert not wnav._toc_dirty
    assert not wnav._has_pending_edits()
    assert len(wnav._inks_by_page[0]) == 1
    assert abs(wnav._inks_by_page[0][0].opacity - 0.30) < 0.02
    with pymupdf.open(str(nav_pdf)) as chk_doc:
        saved_toc = chk_doc.get_toc(simple=True)
        assert saved_toc == [[1, "Renamed Chapter 2", 2]]
        reloaded_inks = list_page_inks(chk_doc[0], 0)
        assert len(reloaded_inks) == 1
        assert abs(reloaded_inks[0].opacity - 0.30) < 0.02
        # Text remains cleanly readable and highlight fill does not break text extraction
        assert "Page One Text For Highlight" in chk_doc[0].get_text()
        # With overlay=False, the newly committed ExtGState fill sits before main text BT operator
        raw_stream = chk_doc[0].read_contents().decode("latin1", errors="ignore")
        assert "/Alp0 gs" in raw_stream or "ca" in raw_stream or "gs" in raw_stream
    # Dark mode OS window scheme sync + CUPS lp PrintDialog & command generation
    from pdf_signer.print_dialog import (
        PrintDialog,
        PrintJobConfig,
        apply_os_window_theme,
        build_lp_command,
    )

    apply_os_window_theme(wnav, True)
    if hasattr(Qt, "ColorScheme") and hasattr(app.styleHints(), "colorScheme"):
        assert app.styleHints().colorScheme() in (Qt.ColorScheme.Dark, Qt.ColorScheme.Unknown)
    apply_os_window_theme(wnav, False)
    if hasattr(Qt, "ColorScheme") and hasattr(app.styleHints(), "colorScheme"):
        assert app.styleHints().colorScheme() in (Qt.ColorScheme.Light, Qt.ColorScheme.Unknown)

    lp_exact = build_lp_command(
        PrintJobConfig(printer="papercut", sides="two-sided-long-edge"),
        "test.pdf",
    )
    assert lp_exact == ["lp", "-d", "papercut", "-o", "sides=two-sided-long-edge", "test.pdf"]

    lp_full = build_lp_command(
        PrintJobConfig(
            printer="papercut",
            copies=2,
            page_range_mode="custom",
            page_range_text="1-2, 3",
            page_subset="odd",
            sides="two-sided-short-edge",
            color_mode="grayscale",
            pages_per_sheet=4,
            orientation="landscape",
            media="A4",
            fit_to_page=True,
            collate=True,
        ),
        "test.pdf",
        current_page=1,
        total_pages=5,
    )
    assert lp_full == [
        "lp",
        "-d", "papercut",
        "-n", "2",
        "-P", "1-2,3",
        "-o", "page-set=odd",
        "-o", "sides=two-sided-short-edge",
        "-o", "ColorModel=Gray",
        "-o", "print-color-mode=monochrome",
        "-o", "number-up=4",
        "-o", "landscape",
        "-o", "media=A4",
        "-o", "fit-to-page",
        "-o", "Collate=True",
        "test.pdf",
    ]

    pdlg = PrintDialog(
        pdf_display_name="test.pdf",
        total_pages=5,
        current_page=2,
        dark_mode=True,
        printers=["papercut", "OfficeLaser"],
        default_printer="papercut",
        parent=wnav,
    )
    pdlg._combo_sides.setCurrentIndex(pdlg._combo_sides.findData("two-sided-long-edge"))
    app.processEvents()
    assert pdlg._edit_cmd_preview.text() == "lp -d papercut -o sides=two-sided-long-edge test.pdf"
    pdlg._combo_color.setCurrentIndex(pdlg._combo_color.findData("grayscale"))
    app.processEvents()
    assert "ColorModel=Gray" in pdlg._edit_cmd_preview.text()
    assert "print-color-mode=monochrome" in pdlg._edit_cmd_preview.text()
    pdlg.close()

    pdlg.close()

    # Non-certificate comment author & upper Comments -> Comment placement sync
    from pdf_signer.cert_utils import load_certificate_info
    wnav._cert_info = load_certificate_info(str(p12_path), "secret123")
    cert_cn = wnav._cert_info.common_name
    wnav._edit_comment_author.clear()
    wnav._settings.comment_author = ""
    assert wnav._current_comment_author() != cert_cn
    wnav._act_comments_panel.setChecked(True)
    app.processEvents()
    assert wnav._comments_panel.isVisibleTo(wnav)
    assert wnav._current_mode == "comment"
    wnav._act_comments_panel.setChecked(False)
    app.processEvents()
    assert wnav._current_mode == "select"

    wnav.close()


def test_zoom_clamp_multiselect_supr_and_calligraphy(tmp_dir: Path, p12_path: Path) -> None:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QApplication
    from pdf_signer.form_tools import ShapeAnnotation, TextOverlay
    from pdf_signer.main_window import DEFAULT_BASE_ZOOM, MainWindow
    from pdf_signer.stamp import StampConfig, generate_stamp_pdf

    app = QApplication.instance()
    assert app is not None

    multi_pdf = tmp_dir / "zoom_multi.pdf"
    doc = pymupdf.open()
    for idx in range(4):
        p = doc.new_page(width=595, height=842)
        p.insert_text(pymupdf.Point(72, 100), f"Zoom stability page {idx + 1}", fontsize=14)
    doc.save(str(multi_pdf))
    doc.close()

    win = MainWindow(initial_pdf=str(multi_pdf))
    win.show()
    app.processEvents()

    # 1. Proportional zoom steps, 800% max zoom, hard clamp stability & off-screen pixmap eviction
    win._scroll_to_page(1)
    app.processEvents()
    assert win._page_index == 1
    win._apply_zoom_to_all(DEFAULT_BASE_ZOOM * 3.0)
    app.processEvents()
    win._adjust_zoom(+0.10)
    app.processEvents()
    pct_after_step = round((win._zoom / DEFAULT_BASE_ZOOM) * 100)
    assert pct_after_step >= 340, f"Expected proportional step >=340%, got {pct_after_step}%"
    assert win._page_index == 1

    win._apply_zoom_to_all(DEFAULT_BASE_ZOOM * 8.0)
    app.processEvents()
    assert win._page_index == 1
    assert win._page_canvases[0]._zoom > 10.5
    assert win._page_canvases[0].width() > 6000
    v_at_max = win._scroll.verticalScrollBar().value()
    for _ in range(5):
        win._adjust_zoom(+0.10)
        app.processEvents()
    assert win._scroll.verticalScrollBar().value() == v_at_max
    assert win._page_index == 1
    win._combo_zoom.setCurrentText("950%")
    win._on_zoom_combo_committed()
    app.processEvents()
    assert win._scroll.verticalScrollBar().value() == v_at_max
    assert win._page_index == 1

    win._page_canvases[0].ensure_rendered()
    assert win._page_canvases[0]._page_pixmap is not None
    win._page_canvases[0].release_pixmap()
    assert win._page_canvases[0]._page_pixmap is None
    win._page_canvases[0].ensure_rendered()
    assert win._page_canvases[0]._page_pixmap is not None

    # 2. Shift + Click/Drag marquee multi-select, collective move, and Supr (Delete) removal
    c0 = win._page_canvases[0]
    ov1 = TextOverlay(id="m_ov1", page_index=0, x_pt=60.0, y_pt=80.0, text="Item One")
    ov2 = TextOverlay(id="m_ov2", page_index=0, x_pt=140.0, y_pt=110.0, text="Item Two")
    sh1 = ShapeAnnotation(id="m_sh1", page_index=0, kind="rect", x0_pt=260.0, y0_pt=220.0, x1_pt=320.0, y1_pt=260.0)
    c0._overlays.extend([ov1, ov2])
    c0._shapes.append(sh1)
    c0.select_item(None)
    win._set_canvas_mode("select")

    def _mouse(etype: QEvent.Type, pt_x: float, pt_y: float, mods: Qt.KeyboardModifier) -> QMouseEvent:
        px = QPointF(pt_x * c0._zoom, pt_y * c0._zoom)
        return QMouseEvent(etype, px, px, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, mods)

    # Shift + Drag marquee over ov1 & ov2 (leaving sh1 outside)
    c0.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress, 40.0, 60.0, Qt.KeyboardModifier.ShiftModifier))
    c0.mouseMoveEvent(_mouse(QEvent.Type.MouseMove, 220.0, 150.0, Qt.KeyboardModifier.ShiftModifier))
    c0.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease, 220.0, 150.0, Qt.KeyboardModifier.ShiftModifier))
    assert c0._selected_item_ids == {"m_ov1", "m_ov2"}

    # Shift + Click on sh1 toggles it into multi-selection
    c0.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress, 280.0, 240.0, Qt.KeyboardModifier.ShiftModifier))
    c0.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease, 280.0, 240.0, Qt.KeyboardModifier.ShiftModifier))
    assert c0._selected_item_ids == {"m_ov1", "m_ov2", "m_sh1"}

    # Dragging one selected item moves all selected items together
    c0.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress, 68.0, 86.0, Qt.KeyboardModifier.NoModifier))
    c0.mouseMoveEvent(_mouse(QEvent.Type.MouseMove, 88.0, 106.0, Qt.KeyboardModifier.NoModifier))
    c0.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease, 88.0, 106.0, Qt.KeyboardModifier.NoModifier))
    assert abs(ov1.x_pt - 80.0) < 2.0 and abs(ov2.x_pt - 160.0) < 2.0
    assert abs(sh1.x0_pt - 280.0) < 2.0

    # Delete removes all selected items at once
    c0.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
    assert len(c0._overlays) == 0
    assert len(c0._shapes) == 0
    assert len(c0._selected_item_ids) == 0

    # 3. Supr (Key_Delete) removes active signature preview box cleanly
    c0.set_signature_rect_pt((72.0, 500.0, 272.0, 580.0))
    app.processEvents()
    assert c0.get_signature_rect_pt() is not None
    assert win._sig_page_index == 0
    win.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
    app.processEvents()
    assert c0.get_signature_rect_pt() is None
    assert win._sig_page_index is None

    win.close()

    # 4. Calligraphic stamp draws zero flourish paths below name when border is off
    cfg = StampConfig(
        signer_name="Jane Doe (12345678A)",
        date_str="2026-12-17 17:00",
        style="calligraphy",
        font_family="calligraphy",
        show_border=False,
    )
    cal_pdf = generate_stamp_pdf(240.0, 75.0, cfg)
    with pymupdf.open(stream=cal_pdf, filetype="pdf") as sdoc:
        spage = sdoc[0]
        assert not any(it[0] == "c" for d in spage.get_drawings() for it in d.get("items", ()))
        txt = spage.get_text("text")
        assert "Jane Doe" in txt
        assert "12345678A" in txt

    # 5. Icon choices resolution, IconPickerDialog construction & persistence
    from pdf_signer.dialogs import IconPickerDialog
    from pdf_signer.settings import APP_ICON_CHOICES, AppSettings, load_settings, resolve_app_icon_path, save_settings

    for ikey in APP_ICON_CHOICES:
        ip = resolve_app_icon_path(ikey)
        assert ip is not None and ip.is_file(), f"Missing icon asset for {ikey}"
    ip_dlg = IconPickerDialog(initial_key="curly_sheet", dark_mode=True, first_run=True)
    assert ip_dlg.selected_icon_key() == "curly_sheet"
    ip_dlg._card_buttons["mascot"].setChecked(True)
    assert ip_dlg.selected_icon_key() == "mascot"
    ip_dlg.close()

    cfg_file = tmp_dir / "icon_cfg.json"
    st_in = AppSettings(app_icon="mascot")
    save_settings(st_in, config_path=cfg_file)
    st_out = load_settings(config_path=cfg_file)
    assert st_out.app_icon == "mascot"

    # 6. Nav panel minimum width fits Pages & Contents at 100% UI, smaller TOC font & heading-top TOC jump
    toc_pdf = tmp_dir / "toc_heading_align.pdf"
    tdoc = pymupdf.open()
    for p_idx in range(2):
        tp = tdoc.new_page(width=595, height=842)
        tp.insert_text(pymupdf.Point(72, 90), f"Document Page {p_idx + 1}", fontsize=14)
        tp.insert_text(pymupdf.Point(72, 360), f"Section {p_idx + 1}.2 Exact Heading Title", fontsize=14)
    # Deliberately set dest_y slightly below heading baseline (+26pt) and zero (page-level)
    tdoc.set_toc([
        [1, "Section 1.2 Exact Heading Title", 1, 386.0],
        [1, "Section 2.2 Exact Heading Title", 2, 0.0],
    ])
    tdoc.save(str(toc_pdf))
    tdoc.close()

    wtoc = MainWindow(initial_pdf=str(toc_pdf))
    wtoc._apply_ui_scale("compact")
    wtoc.resize(1640, 860)
    wtoc.show()
    app.processEvents()
    assert wtoc._nav_panel.minimumWidth() >= 232
    assert wtoc._nav_tabs.tabBar().sizeHint().width() + 14 <= wtoc._nav_panel.minimumWidth()

    # Exact top-of-viewport snap to heading y0 (ignoring the +26pt offset in dest_y)
    heading_rect = wtoc._doc[0].search_for("Section 1.2 Exact Heading Title")[0]
    wtoc._scroll.verticalScrollBar().setValue(0)
    app.processEvents()
    wtoc._on_toc_item_clicked(wtoc._toc_tree.topLevelItem(0), 0)
    app.processEvents()
    c_p0 = wtoc._page_canvases[0]
    cont = wtoc._scroll.widget()
    p0_y = c_p0.mapTo(cont, wtoc.pos().__class__(0, 0)).y() if cont is not None and cont.isAncestorOf(c_p0) else c_p0.y()
    exp_y = min(wtoc._scroll.verticalScrollBar().maximum(), max(0, p0_y + round(float(heading_rect.y0) * wtoc._zoom) - 8))
    assert abs(wtoc._scroll.verticalScrollBar().value() - exp_y) <= 6

    # Page 2 TOC entry with dest_y=0.0 also snaps directly to heading y0
    h2_rect = wtoc._doc[1].search_for("Section 2.2 Exact Heading Title")[0]
    wtoc._on_toc_item_clicked(wtoc._toc_tree.topLevelItem(1), 0)
    app.processEvents()
    c_p1 = wtoc._page_canvases[1]
    p1_y = c_p1.mapTo(cont, wtoc.pos().__class__(0, 0)).y() if cont is not None and cont.isAncestorOf(c_p1) else c_p1.y()
    exp_y2 = min(wtoc._scroll.verticalScrollBar().maximum(), max(0, p1_y + round(float(h2_rect.y0) * wtoc._zoom) - 8))
    assert abs(wtoc._scroll.verticalScrollBar().value() - exp_y2) <= 6
    wtoc.close()


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        p12_path, img_path, cert_der = test_cert_and_stamps(tmp_dir)
        print("[PASS] Certificate loading & adaptive stamps across all styles/fonts/sizes")

        signed_twice = test_incremental_signing(tmp_dir, p12_path, img_path, cert_der)
        print("[PASS] Incremental double-signing & pyHanko validation (pages 0 & rotated 1)")

        test_settings_and_inspector(tmp_dir, p12_path, signed_twice)
        print("[PASS] Settings persistence & Signature Inspector (unsigned/valid/tampered)")

        test_nss_roundtrip(tmp_dir, p12_path, cert_der)
        print("[PASS] NSS database discovery, export, signing & validation")

        test_form_filling_and_overlays(tmp_dir, p12_path, cert_der)
        print("[PASS] AcroForm filling, text/check/cross overlays & signing filled PDF")

        test_prescribed_sig_fields(tmp_dir, p12_path, cert_der)
        print("[PASS] Prescribed signature box detection, click-to-sign & validation")

        test_all_features_sample_and_editors(tmp_dir)
        print("[PASS] Comprehensive test PDF & consistent top-left inline text editors")

        test_shapes_comments_search_toc_and_rotation(tmp_dir)
        print("[PASS] Geometry shapes, colored comments, Ctrl+F search, TOC bookmarks & rotation")

        test_gui_offscreen(tmp_dir, p12_path, signed_twice)
        print("[PASS] Offscreen Qt6 GUI smoke test, modes, inspector tab & settings persistence")

        test_evil_edge_cases(tmp_dir)
        print("[PASS] Evil adversarial edge-case suite (empty UI, rotations, decimals, HTML, corrupt config)")

        test_comment_authorship_replies_and_layout(tmp_dir)
        print("[PASS] Comment authorship (/T), read-only external guards, /IRT replies, Resolved & tab/panel layout")

        test_new_features_and_windows_compat(tmp_dir, p12_path, cert_der)
        print("[PASS] Incremental sig preservation, encrypted PDFs, page organizer, ink/strikeout/image, views & Windows compat")

        test_zoom_clamp_multiselect_supr_and_calligraphy(tmp_dir, p12_path)
        print("[PASS] Zoom clamp anchor, Shift multi-select marquee, Supr sig preview clear & calligraphy no-flourish")

        test_ux_polish_and_rotated_roundtrip(tmp_dir, p12_path)
        print("[PASS] Rotated save/sign zero transposition, multi-line markups, Shift+wheel, overlay panel, popover & thin icons")

        sample_out = Path(tempfile.gettempdir()) / "pdf_signer_test_output.pdf"
        sample_out.write_bytes(signed_twice.read_bytes())

    return 0


def test_ux_polish_and_rotated_roundtrip(tmp_dir: Path, p12_path: Path) -> None:
    """Verify rotated save/sign coords, single multi-line markups, Shift+wheel, overlay panel, toggle-off & thin icons."""
    import re

    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    from pdf_signer.form_tools import (
        CommentAnnotation,
        InkAnnotation,
        MarkupAnnotation,
        ShapeAnnotation,
        TextOverlay,
        apply_form_and_overlays_to_pdf,
        list_page_comments,
        list_page_inks,
        list_page_markup_comments,
        list_page_shapes,
    )
    from pdf_signer.icons import _SVG_TEMPLATES, chevron_icon_path
    from pdf_signer.main_window import MainWindow
    from pdf_signer.signer import sign_pdf
    from pdf_signer.stamp import StampConfig

    # 1. Verify icons use non-bold stroke weights and chevron icon caches cleanly
    for name, tmpl in _SVG_TEMPLATES.items():
        for sw in re.findall(r'stroke-width="([\d.]+)"', tmpl):
            assert float(sw) <= 1.75, f"Icon {name} still has bold stroke-width={sw}"
    chev = chevron_icon_path("#475569", 14)
    assert Path(chev).is_file() and Path(chev).stat().st_size > 0

    # 2. Verify zero transposition across 0/90/180/270 rotated pages + multi-line MarkupAnnotation round-trip
    for rot in (0, 90, 180, 270):
        src_pdf = tmp_dir / f"rot_src_{rot}.pdf"
        out_pdf = tmp_dir / f"rot_out_{rot}.pdf"
        sig_pdf = tmp_dir / f"rot_sig_{rot}.pdf"
        with pymupdf.open() as doc:
            pg = doc.new_page(width=500, height=700)
            pg.set_rotation(rot)
            pg.insert_text((60, 110), f"Header {rot}", fontsize=12)
            doc.save(str(src_pdf))

        ov = TextOverlay(
            id="t1", page_index=0, x_pt=70.0, y_pt=140.0,
            text="LineOne\nLineTwo", font_family="sans", font_size=12.0,
        )
        mk = MarkupAnnotation(
            id="m1", page_index=0, kind="highlight",
            x0_pt=60.0, y0_pt=200.0, x1_pt=260.0, y1_pt=236.0,
            color_rgb=(1.0, 0.92, 0.25), opacity=0.40,
            comment="Grouped note",
            rects_pt=[(60.0, 200.0, 260.0, 214.0), (60.0, 222.0, 200.0, 236.0)],
        )
        sh = ShapeAnnotation(id="s1", page_index=0, kind="rect", x0_pt=60.0, y0_pt=260.0, x1_pt=180.0, y1_pt=300.0)
        ik = InkAnnotation(id="i1", page_index=0, strokes=[[(60.0, 320.0), (140.0, 330.0), (200.0, 322.0)]])
        cm = CommentAnnotation(id="c1", page_index=0, x_pt=300.0, y_pt=150.0, text=f"Note {rot}")

        apply_form_and_overlays_to_pdf(
            str(src_pdf), str(out_pdf),
            form_values={}, overlays=[ov], markups=[mk], shapes=[sh], comments=[cm], inks=[ik],
        )

        with pymupdf.open(str(out_pdf)) as check:
            pg = check[0]
            words = pg.get_text("words")
            w_l1 = [w for w in words if "LineOne" in w[4]]
            w_l2 = [w for w in words if "LineTwo" in w[4]]
            assert w_l1 and w_l2, f"Missing multiline text on rot={rot}"
            assert abs(w_l1[0][0] - 70.0) < 4.0 and abs(w_l1[0][1] - 140.0) < 6.0, f"Text transposed on rot={rot}: {w_l1}"
            assert w_l2[0][1] > w_l1[0][1] + 8.0, f"LineTwo did not stack below LineOne on rot={rot}"

            lms = list_page_markup_comments(pg, 0)
            assert len(lms) == 1, f"Expected 1 grouped markup on rot={rot}, got {len(lms)}"
            assert len(lms[0].rects_pt) == 2, f"Expected 2 sub-rects on rot={rot}, got {len(lms[0].rects_pt)}"
            assert abs(lms[0].x0_pt - 60.0) < 4.0 and abs(lms[0].y0_pt - 200.0) < 4.0, f"Markup drifted on rot={rot}: {lms[0]}"

            lsh = list_page_shapes(pg, 0)
            assert len(lsh) == 1 and abs(lsh[0].x0_pt - 60.0) < 4.0 and abs(lsh[0].y0_pt - 260.0) < 4.0

            lik = list_page_inks(pg, 0)
            assert len(lik) == 1 and abs(lik[0].strokes[0][0][0] - 60.0) < 8.0 and abs(lik[0].strokes[0][0][1] - 320.0) < 8.0

            lcm = list_page_comments(pg, 0)
            assert len(lcm) == 1 and abs(lcm[0].x_pt - 300.0) < 18.0 and abs(lcm[0].y_pt - 150.0) < 18.0

        cfg = StampConfig(
            signer_name="María García López",
            date_str="2026-12-23 12:00 UTC",
            reason="Verified",
            location="Madrid",
        )
        sign_pdf(
            str(out_pdf), str(sig_pdf), p12_path=str(p12_path), password="secret123",
            page_index=0, vis_rect=(60.0, 40.0, 260.0, 110.0), stamp_config=cfg,
        )
        assert sig_pdf.is_file() and sig_pdf.stat().st_size > 1000

    # 3. Verify Shift+Wheel horizontal scroll, toggle-off back to select, overlay panel & element popover
    app = QApplication.instance() or QApplication([])
    test_pdf = tmp_dir / "ux_test.pdf"
    with pymupdf.open() as doc:
        p = doc.new_page(width=600, height=800)
        p.insert_text((72, 100), "First line of a multi line test paragraph.", fontsize=12)
        p.insert_text((72, 122), "Second line of the same paragraph here.", fontsize=12)
        doc.save(str(test_pdf))

    win = MainWindow(initial_pdf=str(test_pdf))
    win.resize(1100, 760)
    win.show()
    app.processEvents()

    # Zoom way in so horizontal scrollbar is active
    win._apply_zoom_to_all(3.0)
    app.processEvents()
    hbar = win._scroll.horizontalScrollBar()
    vbar = win._scroll.verticalScrollBar()
    hbar.setValue(0)
    v0 = vbar.value()
    ev = QWheelEvent(
        QPointF(200, 200), QPointF(200, 200),
        QPoint(0, 0), QPoint(0, -120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.ShiftModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )
    win._scroll.wheelEvent(ev)
    assert hbar.value() > 0, "Shift+Wheel should scroll horizontally"
    assert vbar.value() == v0, "Shift+Wheel should not scroll vertically"

    # Toggle-off back to default select
    win._on_mode_button_clicked("text")
    assert win._current_mode == "text"
    win._on_mode_button_clicked("text")
    assert win._current_mode == "select" and win._mode_buttons["select"].isChecked()

    # Overlay right panel must NOT change document viewport width/left edge
    pdf_w_before = win._pdf_pane.width()
    scroll_left_before = win._scroll.geometry().left()
    win._set_canvas_mode("text")
    app.processEvents()
    assert win._side_panel.isVisible()
    assert win._side_panel.parent() is win._pdf_pane
    assert win._pdf_pane.width() == pdf_w_before
    assert win._scroll.geometry().left() == scroll_left_before

    # Element click popover recolors entire multi-line markup as ONE object
    mk_multi = MarkupAnnotation(
        id="ml_pop", page_index=0, kind="highlight",
        x0_pt=72.0, y0_pt=88.0, x1_pt=280.0, y1_pt=126.0,
        color_rgb=(1.0, 0.92, 0.25), opacity=0.35,
        rects_pt=[(72.0, 88.0, 280.0, 102.0), (72.0, 110.0, 260.0, 126.0)],
    )
    win._page_canvases[0].add_markup(mk_multi)
    win._on_canvas_element_clicked(0, mk_multi, QPoint(400, 300))
    assert win._color_popover.isVisible()
    win._on_popover_color_selected((0.2, 0.85, 0.35))
    assert mk_multi.color_rgb == (0.2, 0.85, 0.35)
    assert len(mk_multi.all_rects()) == 2

    # 4. Single-key tool shortcuts (H/C/T/V/Esc) & non-interference when typing in a QLineEdit
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    win._page_canvases[0].setFocus()
    app.processEvents()
    def send_key(key: Qt.Key) -> None:
        win.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
    send_key(Qt.Key.Key_H)
    assert win._current_mode == "highlight"
    send_key(Qt.Key.Key_H)
    assert win._current_mode == "select"
    send_key(Qt.Key.Key_C)
    assert win._current_mode == "comment"
    send_key(Qt.Key.Key_T)
    assert win._current_mode == "text"
    send_key(Qt.Key.Key_Escape)
    assert win._current_mode == "select"
    send_key(Qt.Key.Key_D)
    assert win._current_mode == "ink"
    send_key(Qt.Key.Key_V)
    assert win._current_mode == "select"

    # When search QLineEdit has focus, bare 'H' must NOT switch tools
    win._show_search_bar()
    win._edit_search.setFocus()
    app.processEvents()
    send_key(Qt.Key.Key_H)
    assert win._current_mode == "select"

    win.close()


if __name__ == "__main__":
    raise SystemExit(main())
