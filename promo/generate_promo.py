"""Generate high-resolution, visual-first Horizontal (16:9) & Vertical (9:16) CurlPDF promo videos.

Uses live offscreen CurlPDF MainWindow captures, native QPainter antialiasing,
minimal Apple-style captions, and an enveloping zoomed-in spiral-to-logo finale.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

PROMO_DIR = ROOT_DIR / "promo"
FPS = 30
DURATION_S = 36.0
TOTAL_FRAMES = int(FPS * DURATION_S)


# ---------------------------------------------------------------------------
# Easing & window curves
# ---------------------------------------------------------------------------
def clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def ease_out_cubic(t: float) -> float:
    t = clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def ease_in_out_cubic(t: float) -> float:
    t = clamp01(t)
    return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2


def ease_out_back(t: float) -> float:
    t = clamp01(t)
    c1 = 1.5
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def window_alpha(t: float, t0: float, t1: float, fade: float = 0.35) -> float:
    if t < t0 or t > t1:
        return 0.0
    return min(clamp01((t - t0) / max(0.05, fade)), clamp01((t1 - t) / max(0.05, fade)))


# ---------------------------------------------------------------------------
# Original 36s 120 BPM Electronic Soundtrack (Stereo 44.1 kHz)
# ---------------------------------------------------------------------------
def _midi_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def synthesize_soundtrack(wav_path: Path, duration_s: float = DURATION_S, sr: int = 44100) -> None:
    """Synthesize a clean 120 BPM electronic soundtrack synced to the 32.0s logo resolve."""
    n = int(duration_s * sr)
    t = np.arange(n, dtype=np.float64) / sr
    beat_s = 0.5  # 120 BPM

    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)

    chords = [
        ([45, 57, 60, 64, 71], [69, 72, 76, 79, 76, 72, 69, 64]),
        ([41, 53, 57, 60, 64], [69, 72, 76, 77, 76, 72, 69, 65]),
        ([48, 55, 60, 64, 71], [72, 76, 79, 83, 79, 76, 72, 67]),
        ([43, 55, 59, 62, 67], [71, 74, 76, 79, 76, 74, 71, 67]),
    ]

    bar_s = 2.0
    for bar_idx in range(18):
        t_start = bar_idx * bar_s
        if t_start >= duration_s:
            break
        t_end = min(duration_s, t_start + bar_s)
        i0, i1 = int(t_start * sr), int(t_end * sr)
        if i1 <= i0:
            continue
        tb = t[i0:i1] - t_start
        len_b = tb[-1] + 1.0 / sr

        in_riser = 26.5 <= t_start < 32.0
        is_finale = t_start >= 32.0

        chord_notes, arp_notes = chords[bar_idx % len(chords)]
        if is_finale:
            chord_notes = [48, 55, 60, 64, 67, 72]

        env_pad = np.minimum(tb / 0.12, 1.0) * np.minimum((len_b - tb) / 0.18, 1.0)
        beat_phase = (tb % beat_s) / beat_s
        sidechain = 1.0 if is_finale else (0.58 + 0.42 * np.minimum(beat_phase / 0.35, 1.0))

        pad_l = np.zeros_like(tb)
        pad_r = np.zeros_like(tb)
        for idx_n, m in enumerate(chord_notes):
            f = _midi_hz(m)
            det = 0.0026 * (1 if idx_n % 2 == 0 else -1)
            pad_l += 0.65 * np.sin(2 * np.pi * f * (1.0 + det) * tb) + 0.18 * np.sin(4 * np.pi * f * tb)
            pad_r += 0.65 * np.sin(2 * np.pi * f * (1.0 - det) * tb) + 0.18 * np.sin(4 * np.pi * f * tb)
        pad_gain = 0.078 if not in_riser else 0.055
        left[i0:i1] += pad_l * env_pad * sidechain * pad_gain
        right[i0:i1] += pad_r * env_pad * sidechain * pad_gain

        if t_start < 31.8:
            f_bass = _midi_hz(chord_notes[0] - 12)
            for b in range(4):
                bt0 = t_start + b * beat_s
                if bt0 >= min(duration_s, 32.0):
                    break
                bi0 = int(bt0 * sr)
                bi1 = min(n, int((bt0 + 0.42) * sr))
                tb_sub = t[bi0:bi1] - bt0
                b_env = np.exp(-tb_sub * 6.5) * np.minimum(tb_sub / 0.006, 1.0)
                sub_sig = (0.8 * np.sin(2 * np.pi * f_bass * tb_sub) + 0.22 * np.sin(4 * np.pi * f_bass * tb_sub)) * b_env * 0.22
                left[bi0:bi1] += sub_sig
                right[bi0:bi1] += sub_sig

            if t_start >= 1.5:
                for step in range(8):
                    st0 = t_start + step * 0.25
                    if st0 >= min(duration_s, 31.9):
                        break
                    si0 = int(st0 * sr)
                    si1 = min(n, int((st0 + 0.22) * sr))
                    ts = t[si0:si1] - st0
                    f_arp = _midi_hz(arp_notes[step % len(arp_notes)])
                    a_env = np.exp(-ts * 13.5) * np.minimum(ts / 0.004, 1.0)
                    pluck = (np.sin(2 * np.pi * f_arp * ts) + 0.30 * np.sin(4 * np.pi * f_arp * ts)) * a_env * 0.092
                    pan = 0.38 if step % 2 == 0 else 0.62
                    left[si0:si1] += pluck * (1.2 - pan)
                    right[si0:si1] += pluck * pan

    rng = np.random.default_rng(42)
    hp_noise = np.diff(rng.standard_normal(n), prepend=0.0) * 0.58
    for beat_idx in range(3, 64):
        bt = beat_idx * beat_s
        if bt >= 31.5:
            break
        bi0 = int(bt * sr)
        bi1 = min(n, int((bt + 0.22) * sr))
        tk = t[bi0:bi1] - bt
        phase_k = 2 * np.pi * (46.0 * tk + (135.0 - 46.0) / 38.0 * (1.0 - np.exp(-38.0 * tk)))
        kick = np.sin(phase_k) * np.exp(-tk * 14.0) * np.minimum(tk / 0.003, 1.0) * 0.40
        left[bi0:bi1] += kick
        right[bi0:bi1] += kick

        if beat_idx % 2 == 1 and bt < 31.2:
            si1 = min(n, int((bt + 0.16) * sr))
            tsn = t[bi0:si1] - bt
            sn = (hp_noise[bi0:si1] * 0.5 + 0.45 * np.sin(2 * np.pi * 195.0 * tsn) * np.exp(-tsn * 30.0)) * np.exp(-tsn * 24.0) * np.minimum(tsn / 0.002, 1.0) * 0.20
            left[bi0:si1] += sn * 0.95
            right[bi0:si1] += sn * 1.05

        ht = bt + 0.25
        if ht < 31.5:
            hi0 = int(ht * sr)
            hi1 = min(n, int((ht + 0.07) * sr))
            th = t[hi0:hi1] - ht
            hat = hp_noise[hi0:hi1] * np.exp(-th * 55.0) * np.minimum(th / 0.001, 1.0) * 0.085
            left[hi0:hi1] += hat * 1.1
            right[hi0:hi1] += hat * 0.85

    # Tension sweep during spiral pull-back (26.5s -> 32.0s)
    r0, r1 = int(26.5 * sr), int(32.0 * sr)
    tr = t[r0:r1] - 26.5
    rp = tr / 5.5
    riser_freq = 210.0 * (2.0 ** (rp * 2.1))
    riser_phase = 2 * np.pi * np.cumsum(riser_freq) / sr
    riser_sig = (np.sin(riser_phase) * 0.48 + hp_noise[r0:r1] * 0.20) * (rp ** 1.75) * 0.15
    left[r0:r1] += riser_sig
    right[r0:r1] += riser_sig

    # Impact chime + warm sub resolve right as logo locks at t = 32.0s
    imp0 = int(32.0 * sr)
    imp1 = min(n, int(35.9 * sr))
    ti = t[imp0:imp1] - 32.0
    boom = np.sin(2 * np.pi * (55.0 * ti + 65.0 / 12.0 * (1.0 - np.exp(-12.0 * ti)))) * np.exp(-ti * 2.2) * 0.44
    shimmer = np.zeros_like(ti)
    for idx_c, fm in enumerate((72, 76, 79, 84, 88)):
        shimmer += np.sin(2 * np.pi * _midi_hz(fm) * ti) * np.exp(-ti * (1.1 + idx_c * 0.25))
    shimmer *= 0.065 * np.minimum(ti / 0.015, 1.0)
    left[imp0:imp1] += boom + shimmer * 1.05
    right[imp0:imp1] += boom + shimmer * 0.95

    master_env = np.ones(n, dtype=np.float64)
    fi_n = int(0.25 * sr)
    master_env[:fi_n] = np.linspace(0.0, 1.0, fi_n)
    fo_0 = int(34.5 * sr)
    master_env[fo_0:] = np.linspace(1.0, 0.0, n - fo_0) ** 1.6
    left = np.tanh(left * master_env * 1.15) * 0.88
    right = np.tanh(right * master_env * 1.15) * 0.88

    pcm16 = np.clip(np.stack([left, right], axis=1) * 32767.0, -32767, 32767).astype("<i2")
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


# ---------------------------------------------------------------------------
# Live Offscreen In-App Capture Builder
# ---------------------------------------------------------------------------
def _extract_isolated_spiral_pixmap() -> QPixmap:
    """Extract only the red logarithmic spiral curl from Flat Swiss Curl without its white tile."""
    src = Path(
        "/home/lsanchezfuster/.gemini/antigravity/brain/"
        "f5fab867-3b76-463f-ad68-f78738c9a43f/"
        "variation_ia_swiss_flat_spiral_icon_1797525055605.jpg"
    )
    if not src.is_file():
        return QPixmap(str(ROOT_DIR / "assets" / "icons" / "curlpdf_swiss_curl.png"))

    from PIL import Image

    im = Image.open(src).convert("RGBA")
    arr = np.array(im, dtype=np.float32)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    # Preserve pure crimson/red regions, fade anti-aliased edge smoothly to transparent
    redness = r - np.maximum(g, b)
    alpha = np.clip((redness - 18.0) / 55.0 * 255.0, 0.0, 255.0)
    arr[:, :, 3] = alpha
    out_im = Image.fromarray(arr.astype(np.uint8), mode="RGBA")
    qimg = QImage(out_im.tobytes(), out_im.width, out_im.height, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg.copy())


def capture_live_app_sequences(vertical: bool) -> dict[str, object]:
    """Capture crisp real MainWindow UI states + page-point coordinate mapper."""
    from pdf_signer.cert_utils import CertificateInfo
    from pdf_signer.form_tools import HIGHLIGHT_COLORS, CommentAnnotation, MarkupAnnotation
    from pdf_signer.main_window import DEFAULT_BASE_ZOOM, MainWindow

    app = QApplication.instance()
    assert app is not None

    with tempfile.TemporaryDirectory() as td:
        os.environ["PDF_SIGNER_CONFIG"] = str(Path(td) / "config.json")
        os.environ["LINUX_PDF_SIGNER_DISABLE_KEYRING"] = "1"
        tmp_pdf = Path(td) / "Contract.pdf"
        shutil.copy2(ROOT_DIR / "samples" / "all_features_test.pdf", tmp_pdf)

        win_w, win_h = (1000, 1280) if vertical else (1680, 945)
        win = MainWindow(initial_pdf=str(tmp_pdf))
        win._apply_ui_scale("compact")
        win._apply_app_icon("swiss_curl", apply_window=True)
        win.resize(win_w, win_h)
        win.show()
        app.processEvents()

        now = datetime.now(timezone.utc)
        win._cert_info = CertificateInfo(
            common_name="Alex Rivera",
            organization="CurlPDF",
            serial_number="ID-948271",
            issuer_cn="CurlPDF Demo CA",
            not_before=now,
            not_after=now,
            subject_dn="CN=Alex Rivera",
            p12_path="/demo/alex.p12",
            source_type="p12",
            source_label="Alex Rivera",
        )
        win._lbl_cert_info.setText("Loaded: Alex Rivera")
        win._edit_reason.setText("Approved")
        win._edit_location.setText("Madrid")

        # Keep clean side-panel balance so UI looks crisp and readable
        win._act_nav_panel.setChecked(False)
        win._act_comments_panel.setChecked(False)
        win._side_panel.setVisible(False)
        win._apply_zoom_to_all(DEFAULT_BASE_ZOOM * (0.98 if vertical else 1.04))
        c0 = win._page_canvases[0]
        c0._overlays.clear()
        c0._markups.clear()
        c0._comments.clear()
        c0._shapes.clear()
        c0._inks.clear()
        c0.ensure_rendered()
        app.processEvents()

        def grab_win() -> QPixmap:
            c0.ensure_rendered()
            app.processEvents()
            return win.grab()

        def page_pt_to_win_pt(px_pt: float, py_pt: float) -> tuple[float, float]:
            p_local = QPointF(px_pt * c0._zoom, py_pt * c0._zoom).toPoint()
            mapped = c0.mapTo(win, p_local)
            return float(mapped.x()), float(mapped.y())

        # Helper to find Full Name widget xref cleanly
        full_name_xref = None
        copy_chk_xref = None
        for fld in c0._form_fields:
            if fld.field_name == "full_name":
                full_name_xref = fld.xref
            elif fld.field_name == "chk_copy":
                copy_chk_xref = fld.xref

        # 1) Progressive Highlight frames (sweep across line 1)
        win._set_canvas_mode("highlight")
        hl_frames: list[QPixmap] = []
        hl_steps = 8
        for s_i in range(hl_steps + 1):
            frac = s_i / hl_steps
            c0._markups[:] = []
            if frac > 0.02:
                c0._markups.append(
                    MarkupAnnotation(
                        id="p_hl",
                        page_index=0,
                        kind="highlight",
                        x0_pt=58.0,
                        y0_pt=108.0,
                        x1_pt=58.0 + 382.0 * frac,
                        y1_pt=122.4,
                        color_rgb=HIGHLIGHT_COLORS["yellow"][1],
                        opacity=0.38,
                    )
                )
            hl_frames.append(grab_win())

        # 2) Progressive Typing frames in Full Name ("Alex Rivera")
        win._set_canvas_mode("select")
        typed_name = "Alex Rivera"
        type_frames: list[QPixmap] = []
        for k in range(1, len(typed_name) + 1):
            if full_name_xref is not None:
                win._on_form_field_changed(0, full_name_xref, typed_name[:k])
            type_frames.append(grab_win())

        # 3) Check "Send signed copy" + add sticky comment in margin
        if copy_chk_xref is not None:
            win._on_form_field_changed(0, copy_chk_xref, True)
        checked_frame = grab_win()

        c0._comments.append(
            CommentAnnotation(
                id="p_cm",
                page_index=0,
                x_pt=508.0,
                y_pt=112.0,
                text="Ready to sign",
                color_rgb=(0.98, 0.80, 0.16),
                author="Alex",
            )
        )
        comment_frame = grab_win()

        # Coordinates in MainWindow space for cursor choreography in Scene 2
        coords_s2 = {
            "hl_start": page_pt_to_win_pt(58.0, 115.0),
            "hl_end": page_pt_to_win_pt(440.0, 115.0),
            "name_box": page_pt_to_win_pt(210.0, 222.0),
            "chk_box": page_pt_to_win_pt(268.0, 391.0),
            "comment_pt": page_pt_to_win_pt(517.0, 121.0),
        }

        # --- Scene 3: Signing & Live Style Morph ---
        # Scroll cleanly so prescribed signature box + Sign panel are in prime view
        win._scroll_to_page(0, y_pt=380.0 if vertical else 310.0)
        win._tabs.setTabVisible(win._sign_tab_idx, True)
        win._tabs.setTabVisible(win._inspector_tab_idx, True)
        win._tabs.setCurrentIndex(win._sign_tab_idx)
        win._side_panel.setVisible(not vertical)  # Vertical keeps focus crisp on page, Horizontal shows live Sign panel!
        win._clear_all_signature_boxes()
        app.processEvents()

        sf = c0._sig_fields[0]
        pre_sign_frame = grab_win()
        sig_center_win = page_pt_to_win_pt(
            (sf.rect_pt[0] + sf.rect_pt[2]) * 0.5,
            (sf.rect_pt[1] + sf.rect_pt[3]) * 0.5,
        )

        # Snap signature in place and capture Classic, Calligraphic, and Minimal styles live!
        c0.set_prescribed_sig_field(sf)
        win._on_prescribed_sig_clicked(0, sf)
        win._set_canvas_mode("sign")
        if vertical:
            win._side_panel.setVisible(False)
        app.processEvents()

        style_frames: list[QPixmap] = []
        for s_key, f_key in (
            ("classic", "sans"),
            ("calligraphy", "calligraphy"),
            ("minimal", "sans"),
        ):
            idx_s = win._combo_style.findData(s_key)
            if idx_s >= 0:
                win._combo_style.setCurrentIndex(idx_s)
            idx_f = win._combo_font.findData(f_key)
            if idx_f >= 0:
                win._combo_font.setCurrentIndex(idx_f)
            c0._refresh_stamp_preview(force=True)
            app.processEvents()
            style_frames.append(grab_win())

        # --- Scene 4: Full-view Light & Dark captures ---
        win._act_nav_panel.setChecked(not vertical)
        win._act_comments_panel.setChecked(False)
        win._side_panel.setVisible(True)
        if vertical:
            win._side_panel.setMaximumHeight(420)
        win._scroll_to_page(0, y_pt=0.0)
        win._combo_style.setCurrentIndex(win._combo_style.findData("classic"))
        c0._refresh_stamp_preview(force=True)
        win._act_dark_theme.setChecked(False)
        win.statusBar().showMessage("Ready")
        light_full = grab_win()

        win._act_dark_theme.setChecked(True)
        win.statusBar().showMessage("Ready")
        dark_full = grab_win()

        win.close()

    return {
        "hl_frames": hl_frames,
        "type_frames": type_frames,
        "checked_frame": checked_frame,
        "comment_frame": comment_frame,
        "coords_s2": coords_s2,
        "pre_sign_frame": pre_sign_frame,
        "sig_center_win": sig_center_win,
        "style_frames": style_frames,
        "light_full": light_full,
        "dark_full": dark_full,
    }


# ---------------------------------------------------------------------------
# QPainter Studio Drawing Helpers
# ---------------------------------------------------------------------------
def paint_background(p: QPainter, w: int, h: int, red_intensity: float = 1.0) -> None:
    grad = QLinearGradient(0, 0, 0, h)
    grad.setColorAt(0.0, QColor(12, 13, 18))
    grad.setColorAt(0.55, QColor(15, 16, 22))
    grad.setColorAt(1.0, QColor(10, 11, 15))
    p.fillRect(0, 0, w, h, grad)

    aura = QRadialGradient(QPointF(w * 0.5, h * 0.45), max(w, h) * 0.58)
    aura.setColorAt(0.0, QColor(185, 32, 36, int(52 * red_intensity)))
    aura.setColorAt(0.55, QColor(90, 16, 22, int(22 * red_intensity)))
    aura.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(0, 0, w, h, aura)


def draw_caption(
    p: QPainter,
    cx: float,
    y: float,
    title: str,
    subtitle: str,
    f_title: QFont,
    f_sub: QFont,
    alpha: float,
) -> None:
    a = clamp01(alpha)
    if a <= 0.01:
        return
    p.save()
    p.setOpacity(a)
    p.setFont(f_title)
    p.setPen(QColor(248, 250, 252))
    p.drawText(QRectF(0, y, cx * 2.0, 90), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, title)
    if subtitle:
        p.setFont(f_sub)
        p.setPen(QColor(175, 186, 204))
        p.drawText(
            QRectF(0, y + 60, cx * 2.0, 54),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            subtitle,
        )
    p.restore()


def draw_framed_pixmap(
    p: QPainter,
    pix: QPixmap,
    target_rect: QRectF,
    radius: float = 18.0,
    alpha: float = 1.0,
    zoom_crop: tuple[float, float, float] | None = None,
) -> None:
    """Draw a sharp, rounded UI window with soft drop shadow and optional camera pan/zoom."""
    a = clamp01(alpha)
    if a <= 0.01 or pix.isNull():
        return
    p.save()
    p.setOpacity(a)

    # Subtle outer drop shadow
    for i in range(4):
        grow = (i + 1) * 4.5
        sh_a = int(38 - i * 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, sh_a))
        p.drawRoundedRect(target_rect.adjusted(-grow, -grow + 6, grow, grow + 6), radius + grow * 0.5, radius + grow * 0.5)

    clip = QPainterPath()
    clip.addRoundedRect(target_rect, radius, radius)
    p.setClipPath(clip)

    if zoom_crop is None:
        p.drawPixmap(target_rect, pix, QRectF(0, 0, pix.width(), pix.height()))
    else:
        zx, zy, zscale = zoom_crop
        src_w = pix.width() / zscale
        src_h = pix.height() / zscale
        sx = max(0.0, min(pix.width() - src_w, zx * pix.width() - src_w * 0.5))
        sy = max(0.0, min(pix.height() - src_h, zy * pix.height() - src_h * 0.5))
        p.drawPixmap(target_rect, pix, QRectF(sx, sy, src_w, src_h))

    p.setClipping(False)
    p.setPen(QPen(QColor(255, 255, 255, 48), 1.6))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(target_rect, radius, radius)
    p.restore()


def draw_cursor(p: QPainter, x: float, y: float, clicking: bool = False, alpha: float = 1.0) -> None:
    a = clamp01(alpha)
    if a <= 0.01:
        return
    p.save()
    p.setOpacity(a)
    if clicking:
        p.setPen(QPen(QColor(239, 68, 68, 220), 2.5))
        p.setBrush(QColor(239, 68, 68, 65))
        p.drawEllipse(QPointF(x, y), 18.0, 18.0)

    arrow = QPainterPath(QPointF(x, y))
    arrow.lineTo(x, y + 26.0)
    arrow.lineTo(x + 7.5, y + 20.5)
    arrow.lineTo(x + 13.5, y + 31.0)
    arrow.lineTo(x + 18.0, y + 28.5)
    arrow.lineTo(x + 12.0, y + 18.0)
    arrow.lineTo(x + 20.5, y + 18.0)
    arrow.closeSubpath()

    p.setPen(QPen(QColor(255, 255, 255), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(QColor(15, 23, 42))
    p.drawPath(arrow)
    p.restore()


def draw_pill(p: QPainter, cx: float, cy: float, w: float, h: float, text: str, f: QFont, alpha: float, accent: bool = False) -> None:
    a = clamp01(alpha)
    if a <= 0.01:
        return
    p.save()
    p.setOpacity(a)
    rect = QRectF(cx - w * 0.5, cy - h * 0.5, w, h)
    if accent:
        p.setPen(QPen(QColor(239, 68, 68, 210), 1.8))
        p.setBrush(QColor(220, 38, 38, 52))
    else:
        p.setPen(QPen(QColor(255, 255, 255, 55), 1.5))
        p.setBrush(QColor(255, 255, 255, 20))
    p.drawRoundedRect(rect, h * 0.5, h * 0.5)
    p.setFont(f)
    p.setPen(QColor(248, 250, 252))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    p.restore()


# ---------------------------------------------------------------------------
# Main Video Renderer
# ---------------------------------------------------------------------------
def render_video(out_mp4: Path, wav_path: Path, width: int, height: int) -> None:
    vertical = height > width
    seq = capture_live_app_sequences(vertical)

    spiral_pix = _extract_isolated_spiral_pixmap()
    full_logo_pix = QPixmap(str(ROOT_DIR / "assets" / "icons" / "curlpdf_swiss_curl.png"))
    curly_pix = QPixmap(str(ROOT_DIR / "assets" / "icons" / "curlpdf_curly_sheet.png"))
    mascot_pix = QPixmap(str(ROOT_DIR / "assets" / "icons" / "curlpdf_mascot.png"))

    f_hero = QFont("DejaVu Sans", 54 if not vertical else 44, QFont.Weight.Bold)
    f_title = QFont("DejaVu Sans", 34 if not vertical else 31, QFont.Weight.Bold)
    f_sub = QFont("DejaVu Sans", 19 if not vertical else 18, QFont.Weight.Normal)
    f_pill = QFont("DejaVu Sans", 16 if not vertical else 16, QFont.Weight.Bold)
    f_brand = QFont("DejaVu Sans", 64 if not vertical else 58, QFont.Weight.Bold)
    f_url = QFont("DejaVu Sans", 18 if not vertical else 17, QFont.Weight.Normal)

    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-s",
        f"{width}x{height}",
        "-pix_fmt",
        "rgba",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-i",
        str(wav_path),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "17",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    frame_img = QImage(width, height, QImage.Format.Format_RGBA8888)
    cx = width * 0.5

    # Precompute target showcase card geometry matching native capture aspect ratio
    sample_pix: QPixmap = seq["hl_frames"][0]  # type: ignore[assignment]
    aspect = sample_pix.height() / max(1.0, float(sample_pix.width()))
    if vertical:
        card_w = width * 0.92
        card_h = min(height * 0.72, card_w * aspect)
        card_w = card_h / aspect
    else:
        card_w = width * 0.78
        card_h = min(height * 0.75, card_w * aspect)
        card_w = card_h / aspect
    app_rect = QRectF((width - card_w) * 0.5, height * (0.19 if vertical else 0.195), card_w, card_h)

    hl_frames: list[QPixmap] = seq["hl_frames"]  # type: ignore[assignment]
    type_frames: list[QPixmap] = seq["type_frames"]  # type: ignore[assignment]
    checked_frame: QPixmap = seq["checked_frame"]  # type: ignore[assignment]
    comment_frame: QPixmap = seq["comment_frame"]  # type: ignore[assignment]
    coords_s2: dict[str, tuple[float, float]] = seq["coords_s2"]  # type: ignore[assignment]
    pre_sign_frame: QPixmap = seq["pre_sign_frame"]  # type: ignore[assignment]
    sig_center_win: tuple[float, float] = seq["sig_center_win"]  # type: ignore[assignment]
    style_frames: list[QPixmap] = seq["style_frames"]  # type: ignore[assignment]
    light_full: QPixmap = seq["light_full"]  # type: ignore[assignment]
    dark_full: QPixmap = seq["dark_full"]  # type: ignore[assignment]

    def map_win_to_screen(wx: float, wy: float, rect: QRectF, zcrop: tuple[float, float, float] | None = None) -> tuple[float, float]:
        nx = wx / max(1.0, float(sample_pix.width()))
        ny = wy / max(1.0, float(sample_pix.height()))
        if zcrop is not None:
            zx, zy, zscale = zcrop
            src_w = 1.0 / zscale
            src_h = 1.0 / zscale
            sx = max(0.0, min(1.0 - src_w, zx - src_w * 0.5))
            sy = max(0.0, min(1.0 - src_h, zy - src_h * 0.5))
            nx = (nx - sx) / src_w
            ny = (ny - sy) / src_h
        return rect.left() + nx * rect.width(), rect.top() + ny * rect.height()

    for f_idx in range(TOTAL_FRAMES):
        t = f_idx / FPS
        p = QPainter(frame_img)
        p.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform,
            True,
        )
        paint_background(p, width, height, red_intensity=1.0 if t < 26.5 else 1.35)

        # ==================== Scene 1: 0.0 - 4.5s Clean Opening ====================
        a1 = window_alpha(t, 0.0, 4.7, fade=0.45)
        if a1 > 0.01:
            p_in = ease_out_cubic(t / 0.85)
            p_sub = ease_out_cubic((t - 0.55) / 0.8)
            p_pills = ease_out_cubic((t - 1.15) / 0.75)

            # Soft background spiral silhouette rotating gently
            p.save()
            p.setOpacity(0.16 * a1 * p_in)
            bg_s = min(width, height) * 0.72
            p.translate(cx, height * 0.50)
            p.rotate(t * 14.0)
            p.drawPixmap(QRectF(-bg_s * 0.5, -bg_s * 0.5, bg_s, bg_s), spiral_pix, QRectF(0, 0, spiral_pix.width(), spiral_pix.height()))
            p.restore()

            p.save()
            p.setOpacity(a1 * p_in)
            p.setFont(f_hero)
            p.setPen(QColor(248, 250, 252))
            hy = height * (0.37 if vertical else 0.34) + 28 * (1 - p_in)
            if vertical:
                p.drawText(QRectF(40, hy, width - 80, 150), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "PDFs, made\neffortless.")
            else:
                p.drawText(QRectF(40, hy, width - 80, 120), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "PDFs, made effortless.")
            p.restore()

            p.save()
            p.setOpacity(a1 * p_sub)
            p.setFont(f_title)
            p.setPen(QColor(190, 200, 218))
            sy = height * (0.49 if vertical else 0.45) + 20 * (1 - p_sub)
            p.drawText(QRectF(40, sy, width - 80, 80), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "Lighter & cleaner than Adobe or Okular.")
            p.restore()

            if p_pills > 0.01:
                py = height * (0.62 if vertical else 0.62)
                for idx_pl, (lbl, acc) in enumerate((("Fast", False), ("Modern", False), ("100% Free", True))):
                    px = cx + (idx_pl - 1) * (250 if vertical else 235)
                    draw_pill(p, px, py + 18 * (1 - p_pills), 210, 48, lbl, f_pill, a1 * p_pills, accent=acc)

        # ==================== Scene 2: 4.5 - 12.5s Live In-App Annotate & Fill ====================
        a2 = window_alpha(t, 4.35, 12.7, fade=0.4)
        if a2 > 0.01:
            tl = t - 4.35
            draw_caption(p, cx, height * (0.065 if vertical else 0.05), "Read. Fill. Annotate.", "Real-time text, highlights & comments", f_title, f_sub, a2)

            slide_y = 26 * (1 - ease_out_cubic(tl / 0.6))
            r2 = app_rect.translated(0, slide_y)

            # Determine active captured frame & smooth pointer path inside MainWindow
            cur_pix = hl_frames[0]
            cursor_pt = coords_s2["hl_start"]
            clicking = False

            if tl < 2.3:
                # Sweep highlight live across text
                u = ease_in_out_cubic((tl - 0.5) / 1.5)
                idx_h = min(len(hl_frames) - 1, round(u * (len(hl_frames) - 1)))
                cur_pix = hl_frames[idx_h]
                hs, he = coords_s2["hl_start"], coords_s2["hl_end"]
                cursor_pt = (lerp(hs[0], he[0], u), lerp(hs[1], he[1], u))
                clicking = 0.04 < u < 0.96
            elif tl < 5.3:
                # Move cursor to Full Name box & type "Alex Rivera" live
                u_move = ease_in_out_cubic((tl - 2.3) / 0.65)
                he, nb = coords_s2["hl_end"], coords_s2["name_box"]
                if tl < 2.95:
                    cur_pix = hl_frames[-1]
                    cursor_pt = (lerp(he[0], nb[0], u_move), lerp(he[1], nb[1], u_move))
                    clicking = u_move > 0.88
                else:
                    u_type = clamp01((tl - 3.0) / 2.0)
                    idx_t = min(len(type_frames) - 1, int(u_type * len(type_frames)))
                    cur_pix = type_frames[idx_t]
                    cursor_pt = (nb[0] + idx_t * 6.5, nb[1])
            elif tl < 6.6:
                u_chk = ease_in_out_cubic((tl - 5.3) / 0.55)
                nb, cb = coords_s2["name_box"], coords_s2["chk_box"]
                if tl < 5.95:
                    cur_pix = type_frames[-1]
                    cursor_pt = (lerp(nb[0] + 65, cb[0], u_chk), lerp(nb[1], cb[1], u_chk))
                    clicking = u_chk > 0.85
                else:
                    cur_pix = checked_frame
                    cursor_pt = cb
            else:
                u_cm = ease_in_out_cubic((tl - 6.6) / 0.65)
                cb, cm_pt = coords_s2["chk_box"], coords_s2["comment_pt"]
                if tl < 7.3:
                    cur_pix = checked_frame
                    cursor_pt = (lerp(cb[0], cm_pt[0], u_cm), lerp(cb[1], cm_pt[1], u_cm))
                    clicking = u_cm > 0.85
                else:
                    cur_pix = comment_frame
                    cursor_pt = cm_pt

            draw_framed_pixmap(p, cur_pix, r2, radius=18, alpha=a2)
            sx, sy = map_win_to_screen(cursor_pt[0], cursor_pt[1], r2)
            draw_cursor(p, sx, sy, clicking=clicking, alpha=a2)

        # ==================== Scene 3: 12.5 - 20.5s Live One-Click Sign & Styles ====================
        a3 = window_alpha(t, 12.35, 20.7, fade=0.4)
        if a3 > 0.01:
            tl = t - 12.35
            draw_caption(p, cx, height * (0.065 if vertical else 0.05), "Sign in one click.", "Switch classic, calligraphic & minimal styles live", f_title, f_sub, a3)

            # Smooth camera zoom-in toward lower signature area
            z_prog = ease_in_out_cubic(tl / 1.4)
            z_scale = lerp(1.0, 1.24 if vertical else 1.18, z_prog)
            zcrop = (0.48 if vertical else 0.56, 0.72, z_scale)

            cur_s3 = pre_sign_frame
            c_x, c_y = sig_center_win[0] - 90, sig_center_win[1] - 110
            clicking3 = False
            if tl < 1.5:
                u = ease_in_out_cubic((tl - 0.35) / 1.0)
                c_x = lerp(sig_center_win[0] - 110, sig_center_win[0], u)
                c_y = lerp(sig_center_win[1] - 130, sig_center_win[1], u)
                clicking3 = 0.82 < u < 0.98
            elif tl < 3.4:
                cur_s3 = style_frames[0]
                c_x, c_y = sig_center_win
                clicking3 = tl < 1.75
            elif tl < 5.6:
                cur_s3 = style_frames[1]
                c_x, c_y = sig_center_win[0] + 150, sig_center_win[1] - 30
            else:
                cur_s3 = style_frames[2]
                c_x, c_y = sig_center_win[0] + 150, sig_center_win[1] - 30

            draw_framed_pixmap(p, cur_s3, app_rect, radius=18, alpha=a3, zoom_crop=zcrop)
            sx, sy = map_win_to_screen(c_x, c_y, app_rect, zcrop=zcrop)
            draw_cursor(p, sx, sy, clicking=clicking3, alpha=a3)

        # ==================== Scene 4: 20.5 - 26.5s Light/Dark & Customization ====================
        a4 = window_alpha(t, 20.35, 26.7, fade=0.4)
        if a4 > 0.01:
            tl = t - 20.35
            if tl < 3.35:
                # Silky Light <-> Dark split sweep
                sub_a = window_alpha(tl, 0.0, 3.35, fade=0.35) * a4
                draw_caption(p, cx, height * (0.065 if vertical else 0.05), "Make it yours.", "Adaptive Light & Dark themes", f_title, f_sub, sub_a)
                draw_framed_pixmap(p, light_full, app_rect, radius=18, alpha=sub_a)
                wipe = ease_in_out_cubic((tl - 0.55) / 2.0)
                if wipe > 0.01:
                    split_px = app_rect.left() + app_rect.width() * wipe
                    p.save()
                    clip_d = QPainterPath()
                    clip_d.addRoundedRect(app_rect, 18, 18)
                    p.setClipPath(clip_d)
                    p.setClipRect(QRectF(app_rect.left(), app_rect.top(), app_rect.width() * wipe, app_rect.height()), Qt.ClipOperation.IntersectClip)
                    p.setOpacity(sub_a)
                    p.drawPixmap(app_rect, dark_full, QRectF(0, 0, dark_full.width(), dark_full.height()))
                    p.restore()
                    if 0.02 < wipe < 0.98:
                        p.save()
                        p.setOpacity(sub_a)
                        p.setPen(QPen(QColor(239, 68, 68), 3.5))
                        p.drawLine(QPointF(split_px, app_rect.top() + 8), QPointF(split_px, app_rect.bottom() - 8))
                        p.restore()
            else:
                # Clean animated 3-icon & cross-OS reveal
                tl2 = tl - 3.05
                sub_a = clamp01(tl2 / 0.4) * a4
                draw_caption(p, cx, height * (0.14 if vertical else 0.14), "Customizable & Free.", "Available on Linux, Windows & macOS", f_title, f_sub, sub_a)
                ico_sz = 200 if not vertical else 190
                spacing = 320 if vertical else 340
                iy_base = height * (0.42 if vertical else 0.44)
                for idx_i, (lbl, ipix) in enumerate((("Swiss Curl", full_logo_pix), ("Curly Sheet", curly_pix), ("Mascot", mascot_pix))):
                    pop = ease_out_back((tl2 - idx_i * 0.18) / 0.55)
                    if pop <= 0.01:
                        continue
                    sc = ico_sz * clamp01(pop)
                    dy = math.sin(t * 2.8 + idx_i * 1.3) * 6.0
                    ix = cx + (idx_i - 1) * spacing
                    p.save()
                    p.setOpacity(sub_a * clamp01(pop))
                    p.drawPixmap(QRectF(ix - sc * 0.5, iy_base + dy - sc * 0.5, sc, sc), ipix, QRectF(0, 0, ipix.width(), ipix.height()))
                    p.setFont(f_sub)
                    p.setPen(QColor(215, 224, 238))
                    p.drawText(QRectF(ix - 130, iy_base + ico_sz * 0.5 + 18, 260, 44), Qt.AlignmentFlag.AlignCenter, lbl)
                    p.restore()

        # ==================== Scene 5: 26.5 - 36.0s Enveloping Zoomed-In Spiral -> Logo ====================
        if t >= 26.35:
            a5 = clamp01((t - 26.35) / 0.45)
            logo_cx = cx
            logo_cy = height * (0.41 if vertical else 0.39)
            base_size = 290.0 if not vertical else 280.0

            # Pull-back progress 0.0 (deep inside giant spiral) -> 1.0 (locked on logo)
            p_zoom = clamp01((t - 26.45) / 5.55)
            k = ease_out_cubic(p_zoom)

            # Scale plunges dramatically from 9.0x down to 0.72x (matching the spiral size inside the 1.0x tile)
            scale_spiral = 9.0 ** (1.0 - k)
            rot_deg = -300.0 * (1.0 - k)

            # Sweeping enveloping crimson ribbon backdrop during zoomed-in phase
            if p_zoom < 0.98:
                sweep_a = a5 * (1.0 - clamp01((p_zoom - 0.72) / 0.26))
                p.save()
                p.setOpacity(sweep_a * 0.55)
                p.translate(logo_cx, logo_cy)
                p.rotate(rot_deg * 0.65)
                for arm in range(2):
                    path = QPainterPath()
                    max_r = min(width, height) * (1.25 * (1.0 - 0.78 * k))
                    pts_arm: list[QPointF] = []
                    for s_k in range(95):
                        u = s_k / 94.0
                        ang = arm * math.pi + u * 3.4 * math.pi
                        rad = max(8.0, max_r * math.exp(-1.9 * u))
                        pts_arm.append(QPointF(math.cos(ang) * rad, math.sin(ang) * rad))
                    path.moveTo(pts_arm[0])
                    for pt_s in pts_arm[1:]:
                        path.lineTo(pt_s)
                    pen_s = QPen(
                        QColor(220, 38, 38) if arm == 0 else QColor(153, 27, 27),
                        max(6.0, 48.0 * (1.0 - 0.75 * k)),
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin,
                    )
                    p.setPen(pen_s)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawPath(path)
                p.restore()

            # As spiral finishes pulling back (p_zoom >= 0.84), the squircle tile blooms into full official logo!
            tile_blend = ease_out_cubic((p_zoom - 0.84) / 0.16)
            if tile_blend < 0.99:
                p.save()
                p.setOpacity(a5 * (1.0 - tile_blend))
                p.translate(logo_cx, logo_cy)
                p.rotate(rot_deg)
                sz = base_size * scale_spiral
                p.drawPixmap(QRectF(-sz * 0.5, -sz * 0.5, sz, sz), spiral_pix, QRectF(0, 0, spiral_pix.width(), spiral_pix.height()))
                p.restore()

            if tile_blend > 0.01:
                p.save()
                p.setOpacity(a5 * tile_blend)
                pop_s = 1.0 + 0.05 * math.sin(clamp01((t - 32.0) / 0.55) * math.pi) if t >= 32.0 else (0.92 + 0.08 * tile_blend)
                sz_f = base_size * pop_s
                p.drawPixmap(
                    QRectF(logo_cx - sz_f * 0.5, logo_cy - sz_f * 0.5, sz_f, sz_f),
                    full_logo_pix,
                    QRectF(0, 0, full_logo_pix.width(), full_logo_pix.height()),
                )
                p.restore()

            # Musical impact radial pulse at t=32.0s
            if 32.0 <= t <= 33.2:
                rp = clamp01((t - 32.0) / 1.15)
                rw = min(width, height) * (0.14 + 0.40 * ease_out_cubic(rp))
                ra = int(190 * ((1.0 - rp) ** 1.7))
                p.save()
                p.setPen(QPen(QColor(239, 68, 68, ra), max(1.5, 6.0 * (1.0 - rp))))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(logo_cx, logo_cy), rw, rw)
                p.restore()

            # Final crisp CurlPDF wordmark lockup
            if t >= 32.15:
                pt = ease_out_cubic((t - 32.15) / 0.65)
                pu = ease_out_cubic((t - 32.55) / 0.65)
                yb = logo_cy + base_size * 0.5 + (42 if vertical else 30) + 18 * (1 - pt)
                p.save()
                p.setOpacity(pt)
                p.setFont(f_brand)
                p.setPen(QColor(248, 250, 252))
                p.drawText(QRectF(0, yb, width, 110), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "CurlPDF")
                p.restore()

                p.save()
                p.setOpacity(pu)
                p.setFont(f_sub)
                p.setPen(QColor(239, 108, 108))
                p.drawText(QRectF(0, yb + 96, width, 46), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "Free · Open Source · Cross-Platform")
                p.setFont(f_url)
                p.setPen(QColor(176, 186, 204))
                p.drawText(QRectF(0, yb + 142, width, 42), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "github.com/lsanchezfuster/CurlPDF")
                p.restore()

        p.end()
        ptr = frame_img.constBits()
        proc.stdin.write(bytes(ptr)[: width * height * 4])

    proc.stdin.close()
    err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg failed ({rc}): {err}")


def main() -> None:
    PROMO_DIR.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")

    wav_path = PROMO_DIR / "curlpdf_soundtrack.wav"
    print("Synthesizing 36s stereo soundtrack...")
    synthesize_soundtrack(wav_path)

    horiz_mp4 = PROMO_DIR / "curlpdf_promo_horizontal.mp4"
    print("Rendering Horizontal 1920x1080 MP4...")
    render_video(horiz_mp4, wav_path, 1920, 1080)

    vert_mp4 = PROMO_DIR / "curlpdf_promo_vertical.mp4"
    print("Rendering Vertical 1080x1920 MP4...")
    render_video(vert_mp4, wav_path, 1080, 1920)

    wav_path.unlink(missing_ok=True)
    print("Done:", horiz_mp4, vert_mp4)


if __name__ == "__main__":
    main()
