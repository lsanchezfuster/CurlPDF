"""Generate high-resolution, visual-first Horizontal (16:9) & Vertical (9:16) CurlPDF promo videos.

Uses live offscreen CurlPDF MainWindow captures, native QPainter antialiasing,
minimal Apple-style captions, and an enveloping zoomed-in spiral-to-logo finale.
"""

from __future__ import annotations

import heapq
import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from collections import deque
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
def _build_geodesic_curl_assets() -> dict[str, object]:
    """Extract the isolated Option B curl ribbon, clean squircle tile, and 2D geodesic flow map."""
    src = ROOT_DIR / "assets" / "icons" / "curlpdf_swiss_curl.png"
    if not src.is_file():
        fb = QPixmap(str(ROOT_DIR / "assets" / "curlpdf.png"))
        return {"spiral_pix": fb, "full_pix": fb, "tile_pix": fb}

    from PIL import Image

    im = Image.open(src).convert("RGBA")
    if im.size != (512, 512):
        im = im.resize((512, 512), Image.Resampling.LANCZOS)
    orig = np.array(im, dtype=np.uint8)
    orig_f = orig.astype(np.float32)
    r, g, b, orig_a = orig_f[:, :, 0], orig_f[:, :, 1], orig_f[:, :, 2], orig_f[:, :, 3]
    redness = r - np.maximum(g, b)

    # 1. Isolated crimson curl RGBA (clean anti-aliased edge, no white halo)
    iso_alpha = np.minimum(orig_a, np.clip((redness - 18.0) / 55.0 * 255.0, 0.0, 255.0))
    base_rgba = np.ascontiguousarray(orig.copy())
    base_rgba[:, :, 3] = iso_alpha.astype(np.uint8)
    q_spiral = QImage(base_rgba.data, 512, 512, 512 * 4, QImage.Format.Format_RGBA8888)
    spiral_pix = QPixmap.fromImage(q_spiral.copy())

    # 2. Clean off-white squircle tile backdrop matching exact Option B rounded corners
    neutral_tile_mask = (redness <= 6.0) & (orig_a >= 248) & (r >= 244) & (g >= 244) & (b >= 244)
    if np.any(neutral_tile_mask):
        bg_rgb = np.median(orig_f[neutral_tile_mask][:, :3], axis=0).astype(np.uint8)
    else:
        bg_rgb = np.array([248, 248, 250], dtype=np.uint8)
    tile_arr = np.ascontiguousarray(orig.copy())
    yy_512, xx_512 = np.mgrid[0:512, 0:512]
    luma_512 = 0.299 * r + 0.587 * g + 0.114 * b
    in_curl_zone = (xx_512 >= 95) & (xx_512 <= 420) & (yy_512 >= 60) & (yy_512 <= 455)
    replace_mask = (redness > 6.0) | (in_curl_zone & (orig_a >= 240) & (luma_512 < 242.0))
    tile_arr[replace_mask, 0] = bg_rgb[0]
    tile_arr[replace_mask, 1] = bg_rgb[1]
    tile_arr[replace_mask, 2] = bg_rgb[2]
    q_tile = QImage(tile_arr.data, 512, 512, 512 * 4, QImage.Format.Format_RGBA8888)
    tile_pix = QPixmap.fromImage(q_tile.copy())

    # 3. Compute 8-neighbor geodesic distance from upper root on crisp 256x256 ribbon core
    sz = 256
    im_small = im.resize((sz, sz), Image.Resampling.BILINEAR)
    s_arr = np.array(im_small, dtype=np.float32)
    sr, sg, sb, sa = s_arr[:, :, 0], s_arr[:, :, 1], s_arr[:, :, 2], s_arr[:, :, 3]
    s_red = sr - np.maximum(sg, sb)
    core = (s_red >= 50.0) & (sa >= 140.0)

    cys, cxs = np.where(core)
    y_min = int(cys.min())
    dist = np.full((sz, sz), np.inf, dtype=np.float32)
    pq: list[tuple[float, int, int]] = []
    seed_mask = core & (np.arange(sz)[:, None] <= y_min + 2)
    sys_seed, sxs_seed = np.where(seed_mask)
    for sy, sx in zip(sys_seed, sxs_seed):
        dist[sy, sx] = 0.0
        heapq.heappush(pq, (0.0, int(sy), int(sx)))

    nbrs = [
        (-1, 0, 1.0),
        (1, 0, 1.0),
        (0, -1, 1.0),
        (0, 1, 1.0),
        (-1, -1, 1.41421356),
        (-1, 1, 1.41421356),
        (1, -1, 1.41421356),
        (1, 1, 1.41421356),
    ]
    while pq:
        d, y, x = heapq.heappop(pq)
        if d > dist[y, x]:
            continue
        for dy, dx, w in nbrs:
            ny, nx = y + dy, x + dx
            if 0 <= ny < sz and 0 <= nx < sz and core[ny, nx]:
                nd = d + w
                if nd < dist[ny, nx]:
                    dist[ny, nx] = nd
                    heapq.heappush(pq, (nd, ny, nx))

    reached = np.isfinite(dist)
    max_dist = float(dist[reached].max()) if np.any(reached) else 1.0
    s_norm_256 = np.where(reached, np.clip(dist / max_dist, 0.0, 1.0), np.nan).astype(np.float32)

    # Sample smoothed centerline frontier points [0..100] in normalized [-0.5, +0.5] coordinates
    raw_pts: list[tuple[float, float]] = []
    yy_256, xx_256 = np.mgrid[0:sz, 0:sz]
    for k in range(101):
        q = k / 100.0
        band = reached & (np.abs(s_norm_256 - q) <= 0.032)
        if not np.any(band):
            idx = int(np.argmin(np.where(reached, np.abs(s_norm_256 - q), 1e9)))
            py, px = divmod(idx, sz)
        else:
            py = float(yy_256[band].mean())
            px = float(xx_256[band].mean())
        raw_pts.append(((px + 0.5) / sz - 0.5, (py + 0.5) / sz - 0.5))

    frontier_pts = list(raw_pts)
    for _ in range(3):
        sm = [frontier_pts[0]]
        for k in range(1, len(frontier_pts) - 1):
            sm.append(
                (
                    0.25 * frontier_pts[k - 1][0] + 0.5 * frontier_pts[k][0] + 0.25 * frontier_pts[k + 1][0],
                    0.25 * frontier_pts[k - 1][1] + 0.5 * frontier_pts[k][1] + 0.25 * frontier_pts[k + 1][1],
                )
            )
        sm.append(frontier_pts[-1])
        frontier_pts = sm

    # Propagate nearest core geodesic value outward to anti-aliased edge pixels
    q_bfs: deque[tuple[int, int, int]] = deque()
    ry, rx = np.where(reached)
    for y, x in zip(ry, rx):
        q_bfs.append((int(y), int(x), 0))
    while q_bfs:
        y, x, depth = q_bfs.popleft()
        if depth >= 14:
            continue
        val = s_norm_256[y, x]
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < sz and 0 <= nx < sz and np.isnan(s_norm_256[ny, nx]):
                s_norm_256[ny, nx] = val
                q_bfs.append((ny, nx, depth + 1))
    s_norm_256 = np.where(np.isnan(s_norm_256), 1.0, s_norm_256).astype(np.float32)
    s_map = np.array(
        Image.fromarray(s_norm_256, mode="F").resize((512, 512), Image.Resampling.BILINEAR),
        dtype=np.float32,
    )
    print(
        f"  Geodesic curl ready: max_dist={max_dist:.1f}, "
        f"root=({frontier_pts[0][0]:.3f},{frontier_pts[0][1]:.3f}), "
        f"tip=({frontier_pts[-1][0]:.3f},{frontier_pts[-1][1]:.3f})"
    )

    return {
        "spiral_pix": spiral_pix,
        "full_pix": QPixmap(str(src)),
        "tile_pix": tile_pix,
        "base_rgba": base_rgba,
        "s_map": s_map,
        "frontier_pts": frontier_pts,
    }


def _extract_isolated_spiral_pixmap() -> QPixmap:
    """Extract only the red inflected curl ribbon from Flat Swiss Curl without its white tile."""
    return _build_geodesic_curl_assets()["spiral_pix"]  # type: ignore[return-value]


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

    curl_assets = _build_geodesic_curl_assets()
    spiral_pix: QPixmap = curl_assets["spiral_pix"]  # type: ignore[assignment]
    full_logo_pix: QPixmap = curl_assets["full_pix"]  # type: ignore[assignment]
    tile_pix: QPixmap = curl_assets["tile_pix"]  # type: ignore[assignment]
    base_rgba: np.ndarray = curl_assets["base_rgba"]  # type: ignore[assignment]
    s_map: np.ndarray = curl_assets["s_map"]  # type: ignore[assignment]
    frontier_pts: list[tuple[float, float]] = curl_assets["frontier_pts"]  # type: ignore[assignment]
    base_alpha_u8 = base_rgba[:, :, 3].copy()
    base_alpha_f = base_alpha_u8.astype(np.float32)
    cur_rgba = np.ascontiguousarray(base_rgba.copy())

    def sample_frontier(s: float) -> tuple[float, float, float, float]:
        s_clamped = clamp01(s)
        fidx = s_clamped * (len(frontier_pts) - 1)
        i0 = min(len(frontier_pts) - 2, max(0, int(fidx)))
        frac = fidx - i0
        x = lerp(frontier_pts[i0][0], frontier_pts[i0 + 1][0], frac)
        y = lerp(frontier_pts[i0][1], frontier_pts[i0 + 1][1], frac)
        i_a = max(0, i0 - 2)
        i_b = min(len(frontier_pts) - 1, i0 + 3)
        dx = frontier_pts[i_b][0] - frontier_pts[i_a][0]
        dy = frontier_pts[i_b][1] - frontier_pts[i_a][1]
        norm = math.hypot(dx, dy) or 1.0
        return x, y, dx / norm, dy / norm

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

        # ==================== Scene 5: 26.35 - 36.0s Geodesic 2D Ribbon Unspooling -> Logo ====================
        if t >= 26.35:
            a5 = clamp01((t - 26.35) / 0.42)
            out_fade = 1.0 - clamp01((t - 35.35) / 0.65)
            alpha5 = a5 * out_fade
            logo_cx = cx
            logo_cy = height * (0.41 if vertical else 0.39)
            base_size = 290.0 if not vertical else 280.0

            # Progress milestones aligned to 26.5s->32.0s musical riser & 32.0s impact hit
            u_draw = clamp01((t - 26.98) / 4.42)
            s_head = lerp(u_draw, ease_in_out_cubic(u_draw), 0.55)
            p_cam = clamp01((t - 26.80) / 4.65)
            k_cam = ease_in_out_cubic(p_cam)

            cam_scale = lerp(2.15, 1.0, k_cam)
            rot_deg = -26.0 * (1.0 - k_cam)
            rot_rad = math.radians(rot_deg)
            cos_r, sin_r = math.cos(rot_rad), math.sin(rot_rad)

            hit_wave = math.sin(clamp01((t - 32.0) / 0.48) * math.pi) if 32.0 <= t <= 32.48 else 0.0
            draw_sz = base_size * cam_scale * (1.0 + 0.038 * hit_wave)

            hx_n, hy_n, htx_n, hty_n = sample_frontier(s_head)
            hrx = (hx_n * cos_r - hy_n * sin_r) * draw_sz
            hry = (hx_n * sin_r + hy_n * cos_r) * draw_sz
            pan_w = 0.42 * (1.0 - k_cam)
            draw_cx = logo_cx - pan_w * hrx
            draw_cy = logo_cy - pan_w * hry

            def logo_to_screen(nx: float, ny: float) -> QPointF:
                rx = (nx * cos_r - ny * sin_r) * draw_sz
                ry = (nx * sin_r + ny * cos_r) * draw_sz
                return QPointF(draw_cx + rx, draw_cy + ry)

            # Beat 1 (26.35s - 27.85s): Tapered crimson vector ribbon sweeps in tangentially into the top root
            if t <= 27.90:
                u_lead = ease_out_cubic((t - 26.35) / 0.72)
                u_tail = ease_in_out_cubic((t - 27.02) / 0.78)
                if u_lead > u_tail + 0.005:
                    rx0, ry0, rtx, rty = sample_frontier(0.0)
                    root_pt = logo_to_screen(rx0, ry0)
                    next_pt = logo_to_screen(*frontier_pts[5])
                    tx = next_pt.x() - root_pt.x()
                    ty = next_pt.y() - root_pt.y()
                    tnorm = math.hypot(tx, ty) or 1.0
                    tx, ty = tx / tnorm, ty / tnorm

                    entry_len = min(width, height) * (0.68 if not vertical else 0.56)
                    p0 = QPointF(root_pt.x() - tx * entry_len - 180.0, max(-60.0, root_pt.y() - entry_len * 0.78))
                    c1 = QPointF(p0.x() + 180.0, p0.y() + entry_len * 0.25)
                    c2 = QPointF(root_pt.x() - tx * entry_len * 0.36, root_pt.y() - ty * entry_len * 0.36)

                    def cubic_pt(u: float) -> tuple[QPointF, float, float]:
                        om = 1.0 - u
                        bx = (om**3) * p0.x() + 3 * (om**2) * u * c1.x() + 3 * om * (u**2) * c2.x() + (u**3) * root_pt.x()
                        by = (om**3) * p0.y() + 3 * (om**2) * u * c1.y() + 3 * om * (u**2) * c2.y() + (u**3) * root_pt.y()
                        dx_u = 3 * (om**2) * (c1.x() - p0.x()) + 6 * om * u * (c2.x() - c1.x()) + 3 * (u**2) * (root_pt.x() - c2.x())
                        dy_u = 3 * (om**2) * (c1.y() - p0.y()) + 6 * om * u * (c2.y() - c1.y()) + 3 * (u**2) * (root_pt.y() - c2.y())
                        dn = math.hypot(dx_u, dy_u) or 1.0
                        return QPointF(bx, by), -dy_u / dn, dx_u / dn

                    n_seg = 48
                    left_pts: list[QPointF] = []
                    right_pts: list[QPointF] = []
                    half_w_end = base_size * cam_scale * 0.056
                    for i_s in range(n_seg + 1):
                        u_s = lerp(u_tail, u_lead, i_s / n_seg)
                        pt_s, nmx, nmy = cubic_pt(u_s)
                        frac_s = i_s / n_seg
                        # Taper from sharp point at tail smoothly into exact root width at u=1
                        hw = half_w_end * (0.12 + 0.88 * (frac_s**0.72)) * (u_s**0.45)
                        left_pts.append(QPointF(pt_s.x() + nmx * hw, pt_s.y() + nmy * hw))
                        right_pts.append(QPointF(pt_s.x() - nmx * hw, pt_s.y() - nmy * hw))

                    rib_path = QPainterPath()
                    rib_path.moveTo(left_pts[0])
                    for pt_l in left_pts[1:]:
                        rib_path.lineTo(pt_l)
                    for pt_r in reversed(right_pts):
                        rib_path.lineTo(pt_r)
                    rib_path.closeSubpath()

                    rib_grad = QLinearGradient(left_pts[0], left_pts[-1])
                    rib_grad.setColorAt(0.0, QColor(153, 27, 27))
                    rib_grad.setColorAt(0.55, QColor(220, 38, 38))
                    rib_grad.setColorAt(1.0, QColor(232, 52, 46))

                    p.save()
                    p.setOpacity(alpha5 * (1.0 - clamp01((u_tail - 0.82) / 0.18)))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(rib_grad)
                    p.drawPath(rib_path)
                    p.restore()

            # Beat 3 (31.38s+): White rounded squircle tile snaps open BEHIND the already-drawn ribbon!
            p_tile = clamp01((t - 31.38) / 0.64)
            s_tile = ease_out_back(p_tile)
            full_blend = clamp01((t - 32.02) / 0.30)

            if p_tile > 0.005 and full_blend < 0.995:
                tile_sz = base_size * s_tile * (1.0 + 0.038 * hit_wave)
                p.save()
                p.setOpacity(alpha5 * clamp01(p_tile / 0.28) * (1.0 - full_blend))
                p.drawPixmap(
                    QRectF(draw_cx - tile_sz * 0.5, draw_cy - tile_sz * 0.5, tile_sz, tile_sz),
                    tile_pix,
                    QRectF(0, 0, tile_pix.width(), tile_pix.height()),
                )
                p.restore()

            # Beat 2 (26.98s - 32.32s): Geodesic crimson ribbon dynamically unspools pixel-for-pixel along the real curl
            if s_head > 0.002 and full_blend < 0.995:
                if s_head >= 0.999:
                    cur_rgba[:, :, 3] = base_alpha_u8
                else:
                    vis = np.clip((s_head - s_map) / 0.048, 0.0, 1.0)
                    cur_rgba[:, :, 3] = (base_alpha_f * vis).astype(np.uint8)
                q_frame = QImage(cur_rgba.data, 512, 512, 512 * 4, QImage.Format.Format_RGBA8888)

                # Subtle trailing 2D vector accent arcs hugging the unspooling curl edge
                if 0.04 < s_head < 0.98:
                    arc_alpha = alpha5 * clamp01(s_head / 0.14) * (1.0 - clamp01((s_head - 0.85) / 0.13))
                    if arc_alpha > 0.01:
                        for offset_sign, stroke_w, col in ((1.0, 2.6, QColor(248, 113, 113)), (-1.0, 1.8, QColor(220, 38, 38))):
                            arc_path = QPainterPath()
                            s0 = max(0.0, s_head - 0.15)
                            started = False
                            for k_a in range(22):
                                sa = lerp(s0, s_head, k_a / 21.0)
                                ax, ay, atx, aty = sample_frontier(sa)
                                an_x = (-aty * offset_sign) * 0.088
                                an_y = (atx * offset_sign) * 0.088
                                pt_a = logo_to_screen(ax + an_x, ay + an_y)
                                if not started:
                                    arc_path.moveTo(pt_a)
                                    started = True
                                else:
                                    arc_path.lineTo(pt_a)
                            p.save()
                            p.setOpacity(arc_alpha * 0.55)
                            p.setPen(QPen(col, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                            p.setBrush(Qt.BrushStyle.NoBrush)
                            p.drawPath(arc_path)
                            p.restore()

                p.save()
                p.setOpacity(alpha5 * (1.0 - full_blend))
                p.translate(draw_cx, draw_cy)
                p.rotate(rot_deg)
                p.drawImage(QRectF(-draw_sz * 0.5, -draw_sz * 0.5, draw_sz, draw_sz), q_frame)
                p.restore()

                # Moving 2D drawing-head gleam tracking the active geodesic tip
                if s_head < 0.985:
                    tip_pt = logo_to_screen(hx_n, hy_n)
                    gleam_r = 46.0 * cam_scale
                    gleam_a = int(135 * alpha5 * (1.0 - clamp01((s_head - 0.84) / 0.145)))
                    if gleam_a > 2:
                        rg_tip = QRadialGradient(tip_pt, gleam_r)
                        rg_tip.setColorAt(0.0, QColor(255, 160, 145, gleam_a))
                        rg_tip.setColorAt(0.45, QColor(220, 38, 38, gleam_a // 2))
                        rg_tip.setColorAt(1.0, QColor(220, 38, 38, 0))
                        p.save()
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(rg_tip)
                        p.drawEllipse(tip_pt, gleam_r, gleam_r)
                        p.restore()

            # Locked official Option B CurlPDF logo (zero jump: blends subtle fold shadow only)
            if full_blend > 0.005:
                sz_f = base_size * (1.0 + 0.038 * hit_wave)
                p.save()
                p.setOpacity(alpha5 * full_blend)
                p.drawPixmap(
                    QRectF(logo_cx - sz_f * 0.5, logo_cy - sz_f * 0.5, sz_f, sz_f),
                    full_logo_pix,
                    QRectF(0, 0, full_logo_pix.width(), full_logo_pix.height()),
                )
                p.restore()

            # Musical impact double radial pulse at t=32.0s
            if 32.0 <= t <= 33.25:
                rp = clamp01((t - 32.0) / 1.15)
                rw = min(width, height) * (0.14 + 0.40 * ease_out_cubic(rp))
                ra = int(185 * ((1.0 - rp) ** 1.7))
                p.save()
                p.setOpacity(out_fade)
                p.setPen(QPen(QColor(239, 68, 68, ra), max(1.5, 5.5 * (1.0 - rp))))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(logo_cx, logo_cy), rw, rw)
                if rp > 0.08:
                    rw2 = min(width, height) * (0.10 + 0.28 * ease_out_cubic(clamp01((rp - 0.08) / 0.92)))
                    ra2 = int(120 * ((1.0 - rp) ** 2.0))
                    p.setPen(QPen(QColor(248, 250, 252, ra2), max(1.0, 2.5 * (1.0 - rp))))
                    p.drawEllipse(QPointF(logo_cx, logo_cy), rw2, rw2)
                p.restore()

            # Beat 4 (32.15s+): Crisp masked 2D slide-up typography & accent bar lockup
            if t >= 32.15:
                pt = ease_out_cubic((t - 32.15) / 0.55)
                pbar = ease_out_cubic((t - 32.30) / 0.50)
                pu = ease_out_cubic((t - 32.48) / 0.55)
                yb = logo_cy + base_size * 0.5 + (42 if vertical else 30)

                p.save()
                p.setOpacity(pt * out_fade)
                p.setClipRect(QRectF(0, yb - 4, width, 100))
                p.setFont(f_brand)
                p.setPen(QColor(248, 250, 252))
                p.drawText(QRectF(0, yb + 52 * (1.0 - pt), width, 104), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "CurlPDF")
                p.restore()

                bar_w = 152.0 * pbar
                if bar_w > 2.0:
                    p.save()
                    p.setOpacity(pbar * out_fade)
                    p.setPen(QPen(QColor(220, 38, 38), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.drawLine(QPointF(cx - bar_w * 0.5, yb + 100), QPointF(cx + bar_w * 0.5, yb + 100))
                    p.restore()

                p.save()
                p.setOpacity(pu * out_fade)
                p.setFont(f_sub)
                p.setPen(QColor(239, 108, 108))
                p.drawText(QRectF(0, yb + 116 + 18 * (1.0 - pu), width, 46), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "Free · Open Source · Cross-Platform")
                p.setFont(f_url)
                p.setPen(QColor(176, 186, 204))
                p.drawText(QRectF(0, yb + 162 + 18 * (1.0 - pu), width, 42), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "github.com/lsanchezfuster/CurlPDF")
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
