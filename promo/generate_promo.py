"""Generate 60 FPS, visual-first Horizontal (16:9) & Vertical (9:16) CurlPDF promo videos.

Uses live offscreen CurlPDF MainWindow captures, native QPainter antialiasing,
smooth 60 FPS easing transitions, expanded feature demos, and a pure-vector
SVG ribbon-unspooling finale rendered directly from assets/curlpdf.svg.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
import xml.etree.ElementTree as ET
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
FPS = 60
DURATION_S = 45.0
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


def ease_in_out_quint(t: float) -> float:
    t = clamp01(t)
    return 16.0 * (t**5) if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 5) / 2.0


def ease_out_expo(t: float) -> float:
    t = clamp01(t)
    return 1.0 if t >= 1.0 else 1.0 - (2.0 ** (-10.0 * t))


def smoothstep(t: float) -> float:
    t = clamp01(t)
    return t * t * (3.0 - 2.0 * t)


def ease_out_back(t: float) -> float:
    t = clamp01(t)
    c1 = 1.5
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def quad_bezier_pt(p0: tuple[float, float], ctrl: tuple[float, float], p1: tuple[float, float], u: float) -> tuple[float, float]:
    u = clamp01(u)
    om = 1.0 - u
    return (
        (om**2) * p0[0] + 2.0 * om * u * ctrl[0] + (u**2) * p1[0],
        (om**2) * p0[1] + 2.0 * om * u * ctrl[1] + (u**2) * p1[1],
    )


def scaled_rect(rect: QRectF, s: float) -> QRectF:
    cx_r = rect.center().x()
    cy_r = rect.center().y()
    w_r = rect.width() * s
    h_r = rect.height() * s
    return QRectF(cx_r - w_r * 0.5, cy_r - h_r * 0.5, w_r, h_r)


def window_alpha(t: float, t0: float, t1: float, fade: float = 0.40) -> float:
    if t < t0 or t > t1:
        return 0.0
    return smoothstep(min(clamp01((t - t0) / max(0.05, fade)), clamp01((t1 - t) / max(0.05, fade))))


# ---------------------------------------------------------------------------
# Original 45s 120 BPM Electronic Soundtrack (Stereo 44.1 kHz)
# ---------------------------------------------------------------------------
def _midi_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def synthesize_soundtrack(wav_path: Path, duration_s: float = DURATION_S, sr: int = 44100) -> None:
    """Synthesize a clean 120 BPM electronic soundtrack synced to the 40.5s logo resolve."""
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
    for bar_idx in range(23):
        t_start = bar_idx * bar_s
        if t_start >= duration_s:
            break
        t_end = min(duration_s, t_start + bar_s)
        i0, i1 = int(t_start * sr), int(t_end * sr)
        if i1 <= i0:
            continue
        tb = t[i0:i1] - t_start
        len_b = tb[-1] + 1.0 / sr

        in_riser = 34.8 <= t_start < 40.5
        is_finale = t_start >= 40.5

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

        if t_start < 40.3:
            f_bass = _midi_hz(chord_notes[0] - 12)
            for b in range(4):
                bt0 = t_start + b * beat_s
                if bt0 >= min(duration_s, 40.5):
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
                    if st0 >= min(duration_s, 40.4):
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
    for beat_idx in range(3, 81):
        bt = beat_idx * beat_s
        if bt >= 40.1:
            break
        bi0 = int(bt * sr)
        bi1 = min(n, int((bt + 0.22) * sr))
        tk = t[bi0:bi1] - bt
        phase_k = 2 * np.pi * (46.0 * tk + (135.0 - 46.0) / 38.0 * (1.0 - np.exp(-38.0 * tk)))
        kick = np.sin(phase_k) * np.exp(-tk * 14.0) * np.minimum(tk / 0.003, 1.0) * 0.40
        left[bi0:bi1] += kick
        right[bi0:bi1] += kick

        if beat_idx % 2 == 1 and bt < 39.8:
            si1 = min(n, int((bt + 0.16) * sr))
            tsn = t[bi0:si1] - bt
            sn = (hp_noise[bi0:si1] * 0.5 + 0.45 * np.sin(2 * np.pi * 195.0 * tsn) * np.exp(-tsn * 30.0)) * np.exp(-tsn * 24.0) * np.minimum(tsn / 0.002, 1.0) * 0.20
            left[bi0:si1] += sn * 0.95
            right[bi0:si1] += sn * 1.05

        ht = bt + 0.25
        if ht < 40.1:
            hi0 = int(ht * sr)
            hi1 = min(n, int((ht + 0.07) * sr))
            th = t[hi0:hi1] - ht
            hat = hp_noise[hi0:hi1] * np.exp(-th * 55.0) * np.minimum(th / 0.001, 1.0) * 0.085
            left[hi0:hi1] += hat * 1.1
            right[hi0:hi1] += hat * 0.85

    # Tension sweep during pure-vector SVG ribbon unspooling (34.8s -> 40.5s)
    r0, r1 = int(34.8 * sr), int(40.5 * sr)
    tr = np.maximum(0.0, t[r0:r1] - 34.8)
    rp = np.maximum(0.0, tr / 5.7)
    riser_freq = 210.0 * (2.0 ** (rp * 2.15))
    riser_phase = 2 * np.pi * np.cumsum(riser_freq) / sr
    riser_sig = (np.sin(riser_phase) * 0.48 + hp_noise[r0:r1] * 0.20) * (rp ** 1.75) * 0.15
    left[r0:r1] += riser_sig
    right[r0:r1] += riser_sig

    # Impact chime + warm sub resolve right as SVG logo locks at t = 40.5s
    imp0 = int(40.5 * sr)
    imp1 = min(n, int(44.9 * sr))
    ti = t[imp0:imp1] - 40.5
    boom = np.sin(2 * np.pi * (55.0 * ti + 65.0 / 12.0 * (1.0 - np.exp(-12.0 * ti)))) * np.exp(-ti * 2.0) * 0.44
    shimmer = np.zeros_like(ti)
    for idx_c, fm in enumerate((72, 76, 79, 84, 88)):
        shimmer += np.sin(2 * np.pi * _midi_hz(fm) * ti) * np.exp(-ti * (0.95 + idx_c * 0.22))
    shimmer *= 0.068 * np.minimum(ti / 0.015, 1.0)
    left[imp0:imp1] += boom + shimmer * 1.05
    right[imp0:imp1] += boom + shimmer * 0.95

    master_env = np.ones(n, dtype=np.float64)
    fi_n = int(0.25 * sr)
    master_env[:fi_n] = np.linspace(0.0, 1.0, fi_n)
    fo_0 = int(43.6 * sr)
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
# Pure-Vector SVG Logo Loader & Monotonic Ribbon Centerline Engine
# ---------------------------------------------------------------------------
def _tokenize_svg_path(d_str: str) -> list[tuple[str, tuple[float, ...]]]:
    tokens = re.findall(r"[MLCZmlcz]|-?\d+(?:\.\d+)?", d_str)
    cmds: list[tuple[str, tuple[float, ...]]] = []
    i = 0
    while i < len(tokens):
        cmd = tokens[i]
        i += 1
        if cmd in ("M", "L"):
            x, y = float(tokens[i]), float(tokens[i + 1])
            i += 2
            cmds.append((cmd, (x, y)))
        elif cmd == "C":
            vals = tuple(float(tokens[i + k]) for k in range(6))
            i += 6
            cmds.append((cmd, vals))
        elif cmd in ("Z", "z"):
            cmds.append(("Z", ()))
    return cmds


def _cmds_to_qpainter_path(cmds: list[tuple[str, tuple[float, ...]]]) -> QPainterPath:
    path = QPainterPath()
    for cmd, vals in cmds:
        if cmd == "M":
            path.moveTo(vals[0], vals[1])
        elif cmd == "L":
            path.lineTo(vals[0], vals[1])
        elif cmd == "C":
            path.cubicTo(vals[0], vals[1], vals[2], vals[3], vals[4], vals[5])
        elif cmd == "Z":
            path.closeSubpath()
    return path


def _resample_polyline(pts: np.ndarray, n_out: int) -> np.ndarray:
    diffs = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(diffs)])
    total = s[-1] if s[-1] > 1e-9 else 1.0
    s_new = np.linspace(0.0, total, n_out)
    xs = np.interp(s_new, s, pts[:, 0])
    ys = np.interp(s_new, s, pts[:, 1])
    return np.column_stack([xs, ys])


def _load_vector_curl_assets() -> dict[str, object]:
    """Load assets/curlpdf.svg directly into native QPainterPaths and matched ribbon stations."""
    svg_path = ROOT_DIR / "assets" / "curlpdf.svg"
    tree = ET.parse(svg_path)
    root = tree.getroot()

    tile_rect = QRectF(18.0, 18.5, 475.0, 474.0)
    tile_rx = 102.0
    tile_color = QColor("#f7f7f9")
    body_d = ""
    fold_d = ""
    body_color = QColor("#de282a")
    fold_color = QColor("#9f1d1f")

    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        eid = elem.attrib.get("id", "")
        if tag == "rect" and eid == "tile" or (tag == "rect" and elem.attrib.get("rx")):
            tile_rect = QRectF(
                float(elem.attrib["x"]),
                float(elem.attrib["y"]),
                float(elem.attrib["width"]),
                float(elem.attrib["height"]),
            )
            tile_rx = float(elem.attrib.get("rx", "102.0"))
            tile_color = QColor(elem.attrib.get("fill", "#f7f7f9"))
        elif tag == "path" and eid == "curl-body":
            body_d = elem.attrib["d"]
            body_color = QColor(elem.attrib.get("fill", "#de282a"))
        elif tag == "path" and eid == "curl-fold":
            fold_d = elem.attrib["d"]
            fold_color = QColor(elem.attrib.get("fill", "#9f1d1f"))

    body_cmds = _tokenize_svg_path(body_d)
    fold_cmds = _tokenize_svg_path(fold_d)
    body_path = _cmds_to_qpainter_path(body_cmds)
    fold_path = _cmds_to_qpainter_path(fold_cmds)

    # Extract cubic chain following the flat top cut (M p_tl L p_tr ...)
    cur = np.array([0.0, 0.0], dtype=np.float64)
    cubics: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    for cmd, vals in body_cmds:
        if cmd in ("M", "L"):
            cur = np.array([vals[0], vals[1]], dtype=np.float64)
        elif cmd == "C":
            p0 = cur.copy()
            p1 = np.array([vals[0], vals[1]], dtype=np.float64)
            p2 = np.array([vals[2], vals[3]], dtype=np.float64)
            p3 = np.array([vals[4], vals[5]], dtype=np.float64)
            cubics.append((p0, p1, p2, p3))
            cur = p3

    # Detect sharpest tangent reversal vertex = inner upturned tip
    best_dot = 2.0
    tip_idx = len(cubics) // 2
    for k in range(1, len(cubics)):
        t_in = cubics[k - 1][3] - cubics[k - 1][2]
        t_out = cubics[k][1] - cubics[k][0]
        n1, n2 = float(np.linalg.norm(t_in)), float(np.linalg.norm(t_out))
        if n1 > 1e-6 and n2 > 1e-6:
            dot = float(np.dot(t_in, t_out) / (n1 * n2))
            if dot < best_dot:
                best_dot = dot
                tip_idx = k

    def eval_cubic_dense(seg_list: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]], steps: int = 36) -> np.ndarray:
        pts_all: list[np.ndarray] = []
        u = np.linspace(0.0, 1.0, steps, endpoint=False)
        om = 1.0 - u
        for s_idx, (p0, p1, p2, p3) in enumerate(seg_list):
            if s_idx == len(seg_list) - 1:
                u_s = np.linspace(0.0, 1.0, steps + 1)
                om_s = 1.0 - u_s
                chunk = (
                    (om_s**3)[:, None] * p0
                    + 3.0 * ((om_s**2) * u_s)[:, None] * p1
                    + 3.0 * (om_s * (u_s**2))[:, None] * p2
                    + (u_s**3)[:, None] * p3
                )
            else:
                chunk = (
                    (om**3)[:, None] * p0
                    + 3.0 * ((om**2) * u)[:, None] * p1
                    + 3.0 * (om * (u**2))[:, None] * p2
                    + (u**3)[:, None] * p3
                )
            pts_all.append(chunk)
        return np.vstack(pts_all)

    right_dense = eval_cubic_dense(cubics[:tip_idx])
    left_dense = eval_cubic_dense(cubics[tip_idx:])[::-1].copy()

    # Dynamic programming monotonic wall pairing between L (left/outer) and R (right/inner)
    m_dp = 240
    l_u = _resample_polyline(left_dense, m_dp)
    r_u = _resample_polyline(right_dense, m_dp)

    band = 78
    dp = np.full((m_dp, m_dp), np.inf, dtype=np.float64)
    parent = np.full((m_dp, m_dp, 2), -1, dtype=np.int32)
    dp[0, 0] = float(np.sum((l_u[0] - r_u[0]) ** 2))

    for i in range(m_dp):
        j_lo = max(0, i - band)
        j_hi = min(m_dp - 1, i + band)
        for j in range(j_lo, j_hi + 1):
            if i == 0 and j == 0:
                continue
            pair_cost = float(np.sum((l_u[i] - r_u[j]) ** 2)) + 0.04 * ((i - j) ** 2)
            best_prev = np.inf
            bi, bj = -1, -1
            if i > 0 and j > 0 and dp[i - 1, j - 1] < best_prev:
                best_prev, bi, bj = dp[i - 1, j - 1], i - 1, j - 1
            if i > 0 and dp[i - 1, j] + 2.5 < best_prev:
                best_prev, bi, bj = dp[i - 1, j] + 2.5, i - 1, j
            if j > 0 and dp[i, j - 1] + 2.5 < best_prev:
                best_prev, bi, bj = dp[i, j - 1] + 2.5, i, j - 1
            dp[i, j] = best_prev + pair_cost
            parent[i, j] = (bi, bj)

    path_ij: list[tuple[int, int]] = []
    ci, cj = m_dp - 1, m_dp - 1
    while ci >= 0 and cj >= 0:
        path_ij.append((ci, cj))
        if ci == 0 and cj == 0:
            break
        pi, pj = int(parent[ci, cj, 0]), int(parent[ci, cj, 1])
        if pi < 0 or pj < 0:
            break
        ci, cj = pi, pj
    path_ij.reverse()

    l_matched = np.array([l_u[i] for i, _ in path_ij], dtype=np.float64)
    r_matched = np.array([r_u[j] for _, j in path_ij], dtype=np.float64)
    c_matched = 0.5 * (l_matched + r_matched)

    # Resample uniformly along centerline arc-length to N=201 stations
    diffs_c = np.linalg.norm(np.diff(c_matched, axis=0), axis=1)
    s_raw = np.concatenate([[0.0], np.cumsum(diffs_c)])
    s_grid = np.linspace(0.0, s_raw[-1] if s_raw[-1] > 1e-9 else 1.0, 201)

    def interp_2d(pts_src: np.ndarray) -> np.ndarray:
        return np.column_stack([np.interp(s_grid, s_raw, pts_src[:, 0]), np.interp(s_grid, s_raw, pts_src[:, 1])])

    left_pts = interp_2d(l_matched)
    right_pts = interp_2d(r_matched)
    center_pts = interp_2d(c_matched)

    for _ in range(3):
        sm_c = center_pts.copy()
        sm_c[1:-1] = 0.25 * center_pts[:-2] + 0.5 * center_pts[1:-1] + 0.25 * center_pts[2:]
        center_pts = sm_c
    for _ in range(1):
        sm_l = left_pts.copy()
        sm_r = right_pts.copy()
        sm_l[1:-1] = 0.25 * left_pts[:-2] + 0.5 * left_pts[1:-1] + 0.25 * left_pts[2:]
        sm_r[1:-1] = 0.25 * right_pts[:-2] + 0.5 * right_pts[1:-1] + 0.25 * right_pts[2:]
        left_pts, right_pts = sm_l, sm_r

    widths = np.linalg.norm(right_pts - left_pts, axis=1)
    tangents = np.zeros_like(center_pts)
    for k in range(len(center_pts)):
        ka = max(0, k - 2)
        kb = min(len(center_pts) - 1, k + 2)
        tv = center_pts[kb] - center_pts[ka]
        tn = float(np.linalg.norm(tv))
        tangents[k] = tv / tn if tn > 1e-9 else np.array([0.0, 1.0])

    print(
        f"  Vector SVG ready: stations={len(center_pts)}, "
        f"root=({center_pts[0,0]:.1f},{center_pts[0,1]:.1f}), "
        f"tip=({center_pts[-1,0]:.1f},{center_pts[-1,1]:.1f}), "
        f"max_w={float(widths.max()):.1f}px"
    )

    return {
        "tile_rect": tile_rect,
        "tile_rx": tile_rx,
        "tile_color": tile_color,
        "body_path": body_path,
        "body_color": body_color,
        "fold_path": fold_path,
        "fold_color": fold_color,
        "left_pts": left_pts,
        "right_pts": right_pts,
        "center_pts": center_pts,
        "widths": widths,
        "tangents": tangents,
    }


def _sample_station_arr(arr: np.ndarray, s: float) -> np.ndarray:
    n = len(arr)
    fidx = clamp01(s) * (n - 1)
    i0 = min(n - 2, max(0, int(fidx)))
    frac = fidx - i0
    return arr[i0] * (1.0 - frac) + arr[i0 + 1] * frac


def build_reveal_clip_path(vec_assets: dict[str, object], s_head: float) -> QPainterPath:
    """Build a crisp progressive reveal clip polygon along the SVG ribbon stations [0..s_head]."""
    left_pts: np.ndarray = vec_assets["left_pts"]  # type: ignore[assignment]
    right_pts: np.ndarray = vec_assets["right_pts"]  # type: ignore[assignment]
    center_pts: np.ndarray = vec_assets["center_pts"]  # type: ignore[assignment]
    widths: np.ndarray = vec_assets["widths"]  # type: ignore[assignment]
    tangents: np.ndarray = vec_assets["tangents"]  # type: ignore[assignment]

    n = len(center_pts)
    s_c = clamp01(s_head)
    fidx = s_c * (n - 1)
    k_max = min(n - 2, max(0, int(fidx)))

    l_tip = _sample_station_arr(left_pts, s_c)
    r_tip = _sample_station_arr(right_pts, s_c)
    c_tip = _sample_station_arr(center_pts, s_c)
    t_tip = _sample_station_arr(tangents, s_c)
    tn = float(np.linalg.norm(t_tip))
    if tn > 1e-9:
        t_tip = t_tip / tn
    w_tip = float(np.linalg.norm(r_tip - l_tip))

    pad = 2.0

    def out_offset(lp: np.ndarray, rp: np.ndarray, tv: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        diff = rp - lp
        dn = float(np.linalg.norm(diff))
        if dn >= 3.0:
            unit_lr = diff / dn
        else:
            unit_lr = np.array([-tv[1], tv[0]], dtype=np.float64)
        return lp - unit_lr * pad, rp + unit_lr * pad

    l_chain: list[QPointF] = []
    r_chain: list[QPointF] = []
    for k in range(k_max + 1):
        lo, ro = out_offset(left_pts[k], right_pts[k], tangents[k])
        if k == 0:
            lo = np.array([lo[0], lo[1] - 3.5])
            ro = np.array([ro[0], ro[1] - 3.5])
        l_chain.append(QPointF(float(lo[0]), float(lo[1])))
        r_chain.append(QPointF(float(ro[0]), float(ro[1])))

    l_front, r_front = out_offset(l_tip, r_tip, t_tip)
    l_chain.append(QPointF(float(l_front[0]), float(l_front[1])))
    r_chain.append(QPointF(float(r_front[0]), float(r_front[1])))

    cap_pt = c_tip + t_tip * (0.28 * max(4.0, w_tip) + 1.5)

    clip = QPainterPath()
    clip.moveTo(l_chain[0])
    for pt in l_chain[1:]:
        clip.lineTo(pt)
    clip.quadTo(QPointF(float(cap_pt[0]), float(cap_pt[1])), r_chain[-1])
    for pt in reversed(r_chain[:-1]):
        clip.lineTo(pt)
    clip.closeSubpath()
    return clip


def capture_live_app_sequences(vertical: bool) -> dict[str, object]:
    """Capture crisp real MainWindow UI states showcasing CurlPDF's full workflow."""
    from pdf_signer.cert_utils import CertificateInfo
    from pdf_signer.form_tools import HIGHLIGHT_COLORS, CommentAnnotation, InkAnnotation, MarkupAnnotation
    from pdf_signer.main_window import DEFAULT_BASE_ZOOM, MainWindow

    app = QApplication.instance()
    assert app is not None

    with tempfile.TemporaryDirectory() as td:
        os.environ["PDF_SIGNER_CONFIG"] = str(Path(td) / "config.json")
        os.environ["LINUX_PDF_SIGNER_DISABLE_KEYRING"] = "1"
        tmp_pdf = Path(td) / "Contract.pdf"
        tmp_pdf_2 = Path(td) / "Proposal.pdf"
        shutil.copy2(ROOT_DIR / "samples" / "all_features_test.pdf", tmp_pdf)
        shutil.copy2(ROOT_DIR / "samples" / "all_features_test.pdf", tmp_pdf_2)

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

        full_name_xref = None
        copy_chk_xref = None
        for fld in c0._form_fields:
            if fld.field_name == "full_name":
                full_name_xref = fld.xref
            elif fld.field_name == "chk_copy":
                copy_chk_xref = fld.xref

        # 1) Smooth 20-step Highlight sweep
        win._set_canvas_mode("highlight")
        hl_frames: list[QPixmap] = []
        hl_steps = 20
        for s_i in range(hl_steps + 1):
            frac = s_i / hl_steps
            c0._markups[:] = []
            if frac > 0.01:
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

        # 2) Freehand Ink wave stroke (16 progressive frames)
        win._set_canvas_mode("ink")
        ink_page_pts: list[tuple[float, float]] = []
        n_ink_pts = 28
        for k_i in range(n_ink_pts):
            u_i = k_i / (n_ink_pts - 1)
            ix_pt = 60.0 + 230.0 * u_i
            iy_pt = 152.0 + math.sin(u_i * math.pi * 2.5) * 4.5 - 2.0 * u_i
            ink_page_pts.append((ix_pt, iy_pt))
        ink_win_pts = [page_pt_to_win_pt(x_pt, y_pt) for x_pt, y_pt in ink_page_pts]

        ink_frames: list[QPixmap] = []
        ink_steps = 16
        for s_i in range(ink_steps + 1):
            k_cut = max(2, int(round(2 + (n_ink_pts - 2) * (s_i / ink_steps))))
            c0._inks[:] = [
                InkAnnotation(
                    id="p_ink",
                    page_index=0,
                    strokes=[ink_page_pts[:k_cut]],
                    color_rgb=(0.85, 0.16, 0.18),
                    line_width=2.6,
                    opacity=0.88,
                )
            ]
            ink_frames.append(grab_win())

        # 3) Progressive Typing frames in Full Name ("Alex Rivera")
        win._set_canvas_mode("select")
        typed_name = "Alex Rivera"
        type_frames: list[QPixmap] = []
        for k in range(1, len(typed_name) + 1):
            if full_name_xref is not None:
                win._on_form_field_changed(0, full_name_xref, typed_name[:k])
            type_frames.append(grab_win())

        # 4) Check "Send signed copy", add sticky comment, then reveal Comments History panel
        if copy_chk_xref is not None:
            win._on_form_field_changed(0, copy_chk_xref, True)
        checked_frame = grab_win()

        c0._comments.append(
            CommentAnnotation(
                id="p_cm",
                page_index=0,
                x_pt=508.0,
                y_pt=112.0,
                text="Ready to sign & approve",
                color_rgb=(0.98, 0.80, 0.16),
                author="Alex Rivera",
            )
        )
        comment_frame = grab_win()

        win._act_comments_panel.setChecked(True)
        app.processEvents()
        comments_panel_frame = grab_win()

        coords_s2 = {
            "hl_start": page_pt_to_win_pt(58.0, 115.0),
            "hl_end": page_pt_to_win_pt(440.0, 115.0),
            "name_box": page_pt_to_win_pt(210.0, 222.0),
            "chk_box": page_pt_to_win_pt(268.0, 391.0),
            "comment_pt": page_pt_to_win_pt(517.0, 121.0),
            "ink_pts": ink_win_pts,
        }

        # 5) Multi-tab PDFs + Pages Organizer + Contents & Bookmarks showcase
        win._act_comments_panel.setChecked(False)
        win.open_pdf(str(tmp_pdf_2))
        win._doc_tab_bar.setCurrentIndex(0)
        app.processEvents()
        c0 = win._page_canvases[0]
        if win._doc is not None:
            try:
                win._doc.set_toc(
                    [
                        [1, "1. Agreement Overview", 1, 70.0],
                        [2, "Key Terms & Clauses", 1, 145.0],
                        [1, "2. Execution & Signature", 1, 360.0],
                        [2, "Authorized Signer", 1, 415.0],
                        [1, "★ Bookmark: Ready to Sign", 1, 415.0],
                    ]
                )
                win._refresh_toc()
            except Exception:
                pass
        win._act_nav_panel.setChecked(True)
        win._nav_tabs.setCurrentIndex(win._pages_tab_idx)
        app.processEvents()
        nav_pages_frame = grab_win()

        win._nav_tabs.setCurrentIndex(win._toc_tab_idx)
        app.processEvents()
        nav_toc_frame = grab_win()

        # 6) Signing & Live Style Morph
        win._act_nav_panel.setChecked(False)
        win._scroll_to_page(0, y_pt=380.0 if vertical else 310.0)
        win._tabs.setTabVisible(win._sign_tab_idx, True)
        win._tabs.setTabVisible(win._inspector_tab_idx, True)
        win._tabs.setCurrentIndex(win._sign_tab_idx)
        win._side_panel.setVisible(not vertical)
        win._clear_all_signature_boxes()
        app.processEvents()

        sf = c0._sig_fields[0]
        pre_sign_frame = grab_win()
        sig_center_win = page_pt_to_win_pt(
            (sf.rect_pt[0] + sf.rect_pt[2]) * 0.5,
            (sf.rect_pt[1] + sf.rect_pt[3]) * 0.5,
        )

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

        # 7) Full-view Light & Dark captures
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
        "ink_frames": ink_frames,
        "type_frames": type_frames,
        "checked_frame": checked_frame,
        "comment_frame": comment_frame,
        "comments_panel_frame": comments_panel_frame,
        "nav_pages_frame": nav_pages_frame,
        "nav_toc_frame": nav_toc_frame,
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


def draw_cursor(
    p: QPainter,
    x: float,
    y: float,
    clicking: bool = False,
    alpha: float = 1.0,
    click_pulse: float = 0.0,
) -> None:
    a = clamp01(alpha)
    if a <= 0.01:
        return
    p.save()
    p.setOpacity(a)
    if click_pulse > 0.01 and click_pulse < 0.99:
        rp = ease_out_cubic(click_pulse)
        ra = int(210 * ((1.0 - click_pulse) ** 1.5))
        p.setPen(QPen(QColor(239, 68, 68, ra), max(1.2, 3.0 * (1.0 - rp))))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(x, y), 10.0 + 28.0 * rp, 10.0 + 28.0 * rp)
    if clicking:
        p.setPen(QPen(QColor(239, 68, 68, 220), 2.4))
        p.setBrush(QColor(239, 68, 68, 62))
        p.drawEllipse(QPointF(x, y), 16.0, 16.0)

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

    vec_assets = _load_vector_curl_assets()
    tile_rect: QRectF = vec_assets["tile_rect"]  # type: ignore[assignment]
    tile_rx: float = float(vec_assets["tile_rx"])  # type: ignore[arg-type]
    tile_color: QColor = vec_assets["tile_color"]  # type: ignore[assignment]
    body_path: QPainterPath = vec_assets["body_path"]  # type: ignore[assignment]
    body_color: QColor = vec_assets["body_color"]  # type: ignore[assignment]
    fold_path: QPainterPath = vec_assets["fold_path"]  # type: ignore[assignment]
    fold_color: QColor = vec_assets["fold_color"]  # type: ignore[assignment]
    left_pts: np.ndarray = vec_assets["left_pts"]  # type: ignore[assignment]
    right_pts: np.ndarray = vec_assets["right_pts"]  # type: ignore[assignment]
    center_pts: np.ndarray = vec_assets["center_pts"]  # type: ignore[assignment]
    widths: np.ndarray = vec_assets["widths"]  # type: ignore[assignment]
    tangents: np.ndarray = vec_assets["tangents"]  # type: ignore[assignment]

    def draw_vector_logo(
        p: QPainter,
        cx_l: float,
        cy_l: float,
        size_l: float,
        rot_deg_l: float = 0.0,
        alpha_l: float = 1.0,
        with_tile: bool = True,
        tile_scale: float = 1.0,
        tile_alpha: float = 1.0,
        reveal_s: float | None = None,
    ) -> None:
        if alpha_l <= 0.005:
            return
        if with_tile and tile_scale > 0.005 and tile_alpha > 0.005:
            p.save()
            p.setOpacity(alpha_l * tile_alpha)
            p.translate(cx_l, cy_l)
            p.rotate(rot_deg_l)
            p.scale((size_l * tile_scale) / 512.0, (size_l * tile_scale) / 512.0)
            p.translate(-256.0, -256.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tile_color)
            p.drawRoundedRect(tile_rect, tile_rx, tile_rx)
            p.restore()

        p.save()
        p.setOpacity(alpha_l)
        p.translate(cx_l, cy_l)
        p.rotate(rot_deg_l)
        p.scale(size_l / 512.0, size_l / 512.0)
        p.translate(-256.0, -256.0)
        if reveal_s is not None and reveal_s < 0.999:
            p.setClipPath(build_reveal_clip_path(vec_assets, reveal_s))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(body_color)
        p.drawPath(body_path)
        p.setClipPath(body_path, Qt.ClipOperation.IntersectClip)
        p.setBrush(fold_color)
        p.drawPath(fold_path)
        p.restore()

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
    ink_frames: list[QPixmap] = seq["ink_frames"]  # type: ignore[assignment]
    type_frames: list[QPixmap] = seq["type_frames"]  # type: ignore[assignment]
    checked_frame: QPixmap = seq["checked_frame"]  # type: ignore[assignment]
    comment_frame: QPixmap = seq["comment_frame"]  # type: ignore[assignment]
    comments_panel_frame: QPixmap = seq["comments_panel_frame"]  # type: ignore[assignment]
    nav_pages_frame: QPixmap = seq["nav_pages_frame"]  # type: ignore[assignment]
    nav_toc_frame: QPixmap = seq["nav_toc_frame"]  # type: ignore[assignment]
    coords_s2: dict[str, object] = seq["coords_s2"]  # type: ignore[assignment]
    ink_win_pts: list[tuple[float, float]] = coords_s2["ink_pts"]  # type: ignore[assignment]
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
        paint_background(p, width, height, red_intensity=1.0 if t < 34.8 else 1.38)

        # ==================== Scene 1: 0.0 - 4.2s Clean Pure-Vector Opening ====================
        a1 = window_alpha(t, 0.0, 4.35, fade=0.50)
        if a1 > 0.01:
            p_in = ease_out_expo(t / 0.95)
            p_sub = ease_out_expo((t - 0.50) / 0.90)
            p_pills = ease_out_expo((t - 1.05) / 0.85)

            # Pure-vector SVG curl silhouette rotating silky smoothly
            draw_vector_logo(
                p,
                cx,
                height * 0.50,
                min(width, height) * 0.72 * lerp(0.92, 1.0, p_in),
                rot_deg_l=t * 12.0,
                alpha_l=0.16 * a1 * p_in,
                with_tile=False,
            )

            p.save()
            p.setOpacity(a1 * p_in)
            p.setFont(f_hero)
            p.setPen(QColor(248, 250, 252))
            hy = height * (0.37 if vertical else 0.34) + 24.0 * (1.0 - p_in)
            if vertical:
                p.drawText(QRectF(40, hy, width - 80, 150), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "PDFs, made\neffortless.")
            else:
                p.drawText(QRectF(40, hy, width - 80, 120), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "PDFs, made effortless.")
            p.restore()

            p.save()
            p.setOpacity(a1 * p_sub)
            p.setFont(f_title)
            p.setPen(QColor(190, 200, 218))
            sy = height * (0.49 if vertical else 0.45) + 18.0 * (1.0 - p_sub)
            p.drawText(QRectF(40, sy, width - 80, 80), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "Lighter & cleaner than Adobe or Okular.")
            p.restore()

            if p_pills > 0.01:
                py = height * 0.62
                for idx_pl, (lbl, acc) in enumerate((("Fast", False), ("Modern", False), ("100% Free", True))):
                    px = cx + (idx_pl - 1) * (250 if vertical else 235)
                    draw_pill(p, px, py + 16.0 * (1.0 - p_pills), 210, 48, lbl, f_pill, a1 * p_pills, accent=acc)

        # ==================== Scene 2: 4.05 - 12.6s Annotate, Freehand Ink, Fill & Comment History ====================
        a2 = window_alpha(t, 4.05, 12.75, fade=0.45)
        if a2 > 0.01:
            tl = t - 4.05
            draw_caption(p, cx, height * (0.065 if vertical else 0.05), "Read. Draw. Annotate.", "Highlights, freehand ink, interactive forms & comments", f_title, f_sub, a2)

            p_enter2 = ease_out_expo(tl / 0.70)
            r2 = scaled_rect(app_rect, lerp(0.96, 1.0, p_enter2)).translated(0, 18.0 * (1.0 - p_enter2))

            cur_pix = hl_frames[0]
            next_pix: QPixmap | None = None
            xfade = 0.0
            hs = coords_s2["hl_start"]  # type: ignore[assignment]
            he = coords_s2["hl_end"]  # type: ignore[assignment]
            nb = coords_s2["name_box"]  # type: ignore[assignment]
            cb = coords_s2["chk_box"]  # type: ignore[assignment]
            cm_pt = coords_s2["comment_pt"]  # type: ignore[assignment]
            cursor_pt: tuple[float, float] = hs  # type: ignore[assignment]
            clicking = False
            click_pulse = 0.0

            if tl < 2.0:
                u = ease_in_out_quint((tl - 0.35) / 1.45)
                idx_h = min(len(hl_frames) - 1, round(u * (len(hl_frames) - 1)))
                cur_pix = hl_frames[idx_h]
                cursor_pt = quad_bezier_pt(hs, ((hs[0] + he[0]) * 0.5, hs[1] - 12.0), he, u)
                clicking = 0.04 < u < 0.96
            elif tl < 3.85:
                # Move smoothly to Ink path & draw freehand curve live
                if tl < 2.45:
                    u_m = ease_in_out_cubic((tl - 2.0) / 0.45)
                    cur_pix = hl_frames[-1]
                    cursor_pt = quad_bezier_pt(he, (he[0] - 80.0, he[1] + 70.0), ink_win_pts[0], u_m)
                else:
                    u_ink = ease_in_out_cubic((tl - 2.45) / 1.25)
                    idx_i = min(len(ink_frames) - 1, round(u_ink * (len(ink_frames) - 1)))
                    cur_pix = ink_frames[idx_i]
                    f_i = u_ink * (len(ink_win_pts) - 1)
                    i_lo = min(len(ink_win_pts) - 2, int(f_i))
                    cursor_pt = (
                        lerp(ink_win_pts[i_lo][0], ink_win_pts[i_lo + 1][0], f_i - i_lo),
                        lerp(ink_win_pts[i_lo][1], ink_win_pts[i_lo + 1][1], f_i - i_lo),
                    )
                    clicking = u_ink < 0.96
            elif tl < 5.75:
                # Smooth arc to Full Name box & type "Alex Rivera"
                u_m = ease_in_out_cubic((tl - 3.85) / 0.45)
                if tl < 4.30:
                    cur_pix = ink_frames[-1]
                    cursor_pt = quad_bezier_pt(ink_win_pts[-1], (ink_win_pts[-1][0], nb[1] - 40.0), nb, u_m)
                    clicking = u_m > 0.85
                else:
                    click_pulse = clamp01((tl - 4.30) / 0.35)
                    u_t = clamp01((tl - 4.35) / 1.25)
                    idx_t = min(len(type_frames) - 1, int(u_t * len(type_frames)))
                    cur_pix = type_frames[idx_t]
                    cursor_pt = (nb[0] + idx_t * 6.5, nb[1])
            elif tl < 6.85:
                u_chk = ease_in_out_cubic((tl - 5.75) / 0.45)
                if tl < 6.20:
                    cur_pix = type_frames[-1]
                    cursor_pt = quad_bezier_pt((nb[0] + 65.0, nb[1]), (nb[0] + 100.0, cb[1] - 50.0), cb, u_chk)
                    clicking = u_chk > 0.86
                else:
                    cur_pix = checked_frame
                    cursor_pt = cb
                    click_pulse = clamp01((tl - 6.20) / 0.38)
            else:
                u_cm = ease_in_out_cubic((tl - 6.85) / 0.48)
                if tl < 7.33:
                    cur_pix = checked_frame
                    cursor_pt = quad_bezier_pt(cb, (cm_pt[0] - 80.0, cb[1] - 90.0), cm_pt, u_cm)
                    clicking = u_cm > 0.86
                else:
                    cur_pix = comment_frame
                    cursor_pt = cm_pt
                    click_pulse = clamp01((tl - 7.33) / 0.45)

            draw_framed_pixmap(p, cur_pix, r2, radius=18, alpha=a2)
            sx, sy = map_win_to_screen(cursor_pt[0], cursor_pt[1], r2)
            draw_cursor(p, sx, sy, clicking=clicking, alpha=a2, click_pulse=click_pulse)

        # ==================== Scene 3: 12.45 - 19.65s Multi-Tab, Pages & Bookmarks ====================
        a3_n = window_alpha(t, 12.45, 19.80, fade=0.45)
        if a3_n > 0.01:
            tl = t - 12.45
            draw_caption(p, cx, height * (0.065 if vertical else 0.05), "Organize & navigate.", "Multi-tab PDFs, page thumbnails & bookmarks", f_title, f_sub, a3_n)

            p_en3 = ease_out_expo(tl / 0.70)
            r3 = scaled_rect(app_rect, lerp(0.96, 1.0, p_en3))
            # Subtle camera glide emphasizing left panel + multi-tab bar
            z3 = lerp(1.0, 1.14 if not vertical else 1.10, ease_in_out_quint(tl / 3.2))
            zc3 = (0.32 if not vertical else 0.42, 0.34, z3)

            if tl < 3.6:
                draw_framed_pixmap(p, nav_pages_frame, r3, radius=18, alpha=a3_n, zoom_crop=zc3)
            else:
                xf_nav = smoothstep((tl - 3.6) / 0.65)
                draw_framed_pixmap(p, nav_pages_frame, r3, radius=18, alpha=a3_n * (1.0 - xf_nav), zoom_crop=zc3)
                if xf_nav > 0.01:
                    draw_framed_pixmap(p, nav_toc_frame, r3, radius=18, alpha=a3_n * xf_nav, zoom_crop=zc3)

        # ==================== Scene 4: 19.5 - 27.6s Live One-Click Sign & Styles ====================
        a4_s = window_alpha(t, 19.50, 27.75, fade=0.45)
        if a4_s > 0.01:
            tl = t - 19.50
            draw_caption(p, cx, height * (0.065 if vertical else 0.05), "Sign in one click.", "Cryptographic certificates · Classic, calligraphic & minimal", f_title, f_sub, a4_s)

            z_prog = ease_in_out_quint(tl / 1.55)
            z_scale = lerp(1.0, 1.24 if vertical else 1.18, z_prog)
            zcrop = (0.48 if vertical else 0.56, 0.72, z_scale)

            cur_s4 = pre_sign_frame
            next_s4: QPixmap | None = None
            xf_s4 = 0.0
            c_x, c_y = sig_center_win[0] - 110, sig_center_win[1] - 130
            clicking4 = False
            click_pulse4 = 0.0
            if tl < 1.5:
                u = ease_in_out_cubic((tl - 0.30) / 1.05)
                p_s = (sig_center_win[0] - 120, sig_center_win[1] - 140)
                c_x, c_y = quad_bezier_pt(p_s, (p_s[0] + 90, sig_center_win[1] - 15), sig_center_win, u)
                clicking4 = 0.84 < u < 0.98
            elif tl < 3.6:
                cur_s4 = style_frames[0]
                c_x, c_y = sig_center_win
                click_pulse4 = clamp01((tl - 1.50) / 0.45)
            elif tl < 5.75:
                cur_s4 = style_frames[0]
                next_s4 = style_frames[1]
                xf_s4 = smoothstep((tl - 3.60) / 0.45)
                c_x, c_y = sig_center_win[0] + 150, sig_center_win[1] - 30
            else:
                cur_s4 = style_frames[1]
                next_s4 = style_frames[2]
                xf_s4 = smoothstep((tl - 5.75) / 0.45)
                c_x, c_y = sig_center_win[0] + 150, sig_center_win[1] - 30

            draw_framed_pixmap(p, cur_s4, app_rect, radius=18, alpha=a4_s * (1.0 - xf_s4), zoom_crop=zcrop)
            if next_s4 is not None and xf_s4 > 0.01:
                draw_framed_pixmap(p, next_s4, app_rect, radius=18, alpha=a4_s * xf_s4, zoom_crop=zcrop)
            sx, sy = map_win_to_screen(c_x, c_y, app_rect, zcrop=zcrop)
            draw_cursor(p, sx, sy, clicking=clicking4, alpha=a4_s, click_pulse=click_pulse4)

        # ==================== Scene 5: 27.45 - 34.85s Themes, Icons & Cross-Platform ====================
        a5_t = window_alpha(t, 27.45, 34.95, fade=0.45)
        if a5_t > 0.01:
            tl = t - 27.45
            if tl < 3.65:
                sub_a = window_alpha(tl, 0.0, 3.65, fade=0.40) * a5_t
                draw_caption(p, cx, height * (0.065 if vertical else 0.05), "Make it yours.", "Adaptive Light & Dark studio themes", f_title, f_sub, sub_a)
                draw_framed_pixmap(p, light_full, app_rect, radius=18, alpha=sub_a)
                wipe = ease_in_out_quint((tl - 0.50) / 2.25)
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
                tl2 = tl - 3.30
                sub_a = clamp01(tl2 / 0.45) * a5_t
                draw_caption(p, cx, height * (0.13 if vertical else 0.12), "Customizable & Free.", "Available on Linux, Windows & macOS", f_title, f_sub, sub_a)
                ico_sz = 200 if not vertical else 190
                spacing = 320 if vertical else 340
                iy_base = height * (0.40 if vertical else 0.41)
                for idx_i, lbl in enumerate(("Swiss Curl", "Curly Sheet", "Mascot")):
                    pop = ease_out_back((tl2 - idx_i * 0.18) / 0.60)
                    if pop <= 0.01:
                        continue
                    sc = ico_sz * clamp01(pop)
                    dy = math.sin(t * 2.8 + idx_i * 1.3) * 6.0
                    ix = cx + (idx_i - 1) * spacing
                    if idx_i == 0:
                        draw_vector_logo(p, ix, iy_base + dy, sc, alpha_l=sub_a * clamp01(pop), with_tile=True)
                    else:
                        ipix = curly_pix if idx_i == 1 else mascot_pix
                        p.save()
                        p.setOpacity(sub_a * clamp01(pop))
                        p.drawPixmap(QRectF(ix - sc * 0.5, iy_base + dy - sc * 0.5, sc, sc), ipix, QRectF(0, 0, ipix.width(), ipix.height()))
                        p.restore()
                    p.save()
                    p.setOpacity(sub_a * clamp01(pop))
                    p.setFont(f_sub)
                    p.setPen(QColor(215, 224, 238))
                    p.drawText(QRectF(ix - 130, iy_base + ico_sz * 0.5 + 18, 260, 44), Qt.AlignmentFlag.AlignCenter, lbl)
                    p.restore()

                p_extra = ease_out_expo((tl2 - 0.55) / 0.60)
                if p_extra > 0.01:
                    py_e = iy_base + ico_sz * 0.5 + 115
                    for idx_pl, (lbl, acc) in enumerate((("Custom UI Scale", False), ("Duplex Print", False), ("Zero Telemetry", True))):
                        px_e = cx + (idx_pl - 1) * (275 if vertical else 260)
                        draw_pill(p, px_e, py_e + 14.0 * (1.0 - p_extra), 236, 46, lbl, f_pill, sub_a * p_extra, accent=acc)

        # ==================== Scene 6: 34.7 - 45.0s Pure-Vector SVG Swirl -> Official Logo ====================
        if t >= 34.70:
            a6 = smoothstep((t - 34.70) / 0.45)
            out_fade = 1.0 - smoothstep((t - 44.15) / 0.85)
            alpha6 = a6 * out_fade
            logo_cx = cx
            logo_cy = height * (0.41 if vertical else 0.39)
            base_size = 290.0 if not vertical else 280.0

            # Progress milestones aligned to 34.8s->40.5s musical riser & 40.5s impact hit
            u_draw = clamp01((t - 35.40) / 4.55)
            s_head = lerp(u_draw, ease_in_out_quint(u_draw), 0.45)
            p_cam = clamp01((t - 35.10) / 4.85)
            k_cam = ease_in_out_quint(p_cam)

            cam_scale = lerp(3.4, 1.0, k_cam)
            rot_deg = -115.0 * (1.0 - k_cam)
            rot_rad = math.radians(rot_deg)
            cos_r, sin_r = math.cos(rot_rad), math.sin(rot_rad)

            hit_wave = math.sin(clamp01((t - 40.50) / 0.50) * math.pi) if 40.50 <= t <= 41.00 else 0.0
            draw_sz = base_size * cam_scale * (1.0 + 0.036 * hit_wave)
            svg_scale = draw_sz / 512.0

            c_now = _sample_station_arr(center_pts, s_head)
            t_now = _sample_station_arr(tangents, s_head)
            hnx = (float(c_now[0]) - 256.0) * svg_scale
            hny = (float(c_now[1]) - 256.0) * svg_scale
            hrx = hnx * cos_r - hny * sin_r
            hry = hnx * sin_r + hny * cos_r
            pan_w = 0.50 * (1.0 - k_cam)
            draw_cx = logo_cx - pan_w * hrx
            draw_cy = logo_cy - pan_w * hry

            def svg_pt_to_screen(pt_512: np.ndarray) -> QPointF:
                sx_l = (float(pt_512[0]) - 256.0) * svg_scale
                sy_l = (float(pt_512[1]) - 256.0) * svg_scale
                rx = sx_l * cos_r - sy_l * sin_r
                ry = sx_l * sin_r + sy_l * cos_r
                return QPointF(draw_cx + rx, draw_cy + ry)

            # Beat 1 (34.70s - 36.45s): Tapered vector crimson entry ribbon sweeps tangentially into the top root
            if t <= 36.50:
                u_lead = ease_out_cubic((t - 34.70) / 0.78)
                u_tail = ease_in_out_cubic((t - 35.42) / 0.92)
                if u_lead > u_tail + 0.005:
                    root_pt = svg_pt_to_screen(center_pts[0])
                    next_pt = svg_pt_to_screen(center_pts[8])
                    tx = next_pt.x() - root_pt.x()
                    ty = next_pt.y() - root_pt.y()
                    tnorm = math.hypot(tx, ty) or 1.0
                    tx, ty = tx / tnorm, ty / tnorm

                    entry_len = min(width, height) * (0.72 if not vertical else 0.58)
                    p0 = QPointF(root_pt.x() - tx * entry_len - 220.0, max(-80.0, root_pt.y() - entry_len * 0.80))
                    c1 = QPointF(p0.x() + 210.0, p0.y() + entry_len * 0.25)
                    c2 = QPointF(root_pt.x() - tx * entry_len * 0.36, root_pt.y() - ty * entry_len * 0.36)

                    def cubic_pt(u: float) -> tuple[QPointF, float, float]:
                        om = 1.0 - u
                        bx = (om**3) * p0.x() + 3 * (om**2) * u * c1.x() + 3 * om * (u**2) * c2.x() + (u**3) * root_pt.x()
                        by = (om**3) * p0.y() + 3 * (om**2) * u * c1.y() + 3 * om * (u**2) * c2.y() + (u**3) * root_pt.y()
                        dx_u = 3 * (om**2) * (c1.x() - p0.x()) + 6 * om * u * (c2.x() - c1.x()) + 3 * (u**2) * (root_pt.x() - c2.x())
                        dy_u = 3 * (om**2) * (c1.y() - p0.y()) + 6 * om * u * (c2.y() - c1.y()) + 3 * (u**2) * (root_pt.y() - c2.y())
                        dn = math.hypot(dx_u, dy_u) or 1.0
                        return QPointF(bx, by), -dy_u / dn, dx_u / dn

                    n_seg = 56
                    left_e: list[QPointF] = []
                    right_e: list[QPointF] = []
                    root_l_pt = svg_pt_to_screen(left_pts[0])
                    root_r_pt = svg_pt_to_screen(right_pts[0])
                    # Make outward normal orientation match left_pts[0] / right_pts[0] across the cut
                    _, nmx_end, nmy_end = cubic_pt(1.0)
                    dot_lr = nmx_end * (root_l_pt.x() - root_r_pt.x()) + nmy_end * (root_l_pt.y() - root_r_pt.y())
                    sign_lr = 1.0 if dot_lr >= 0.0 else -1.0
                    half_w_end = 0.5 * math.hypot(root_l_pt.x() - root_r_pt.x(), root_l_pt.y() - root_r_pt.y())
                    for i_s in range(n_seg + 1):
                        u_s = lerp(u_tail, u_lead, i_s / n_seg)
                        pt_s, nmx, nmy = cubic_pt(u_s)
                        nmx *= sign_lr
                        nmy *= sign_lr
                        frac_s = i_s / n_seg
                        hw = half_w_end * (0.10 + 0.90 * (frac_s**0.72)) * (u_s**0.45)
                        lp = QPointF(pt_s.x() + nmx * hw, pt_s.y() + nmy * hw)
                        rp = QPointF(pt_s.x() - nmx * hw, pt_s.y() - nmy * hw)
                        # Blend seamlessly into the exact flat root corners as u_s -> 1.0
                        if u_s > 0.88:
                            blend_root = smoothstep((u_s - 0.88) / 0.12)
                            lp = QPointF(lerp(lp.x(), root_l_pt.x(), blend_root), lerp(lp.y(), root_l_pt.y(), blend_root))
                            rp = QPointF(lerp(rp.x(), root_r_pt.x(), blend_root), lerp(rp.y(), root_r_pt.y(), blend_root))
                        left_e.append(lp)
                        right_e.append(rp)

                    rib_path = QPainterPath()
                    rib_path.moveTo(left_e[0])
                    for pt_l in left_e[1:]:
                        rib_path.lineTo(pt_l)
                    for pt_r in reversed(right_e):
                        rib_path.lineTo(pt_r)
                    rib_path.closeSubpath()

                    rib_grad = QLinearGradient(left_e[0], left_e[-1])
                    rib_grad.setColorAt(0.0, QColor(159, 29, 31))
                    rib_grad.setColorAt(0.55, QColor(222, 40, 42))
                    rib_grad.setColorAt(1.0, body_color)

                    p.save()
                    p.setOpacity(alpha6 * (1.0 - clamp01((u_tail - 0.80) / 0.20)))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(rib_grad)
                    p.drawPath(rib_path)
                    p.restore()

            # Beat 3 (39.88s+): Pure-vector rounded squircle tile snaps open BEHIND the active SVG curl
            p_tile = clamp01((t - 39.88) / 0.68)
            s_tile = ease_out_back(p_tile)

            # Beat 2 + Beat 3 unified pure-vector render (no crossfade, zero pixelation!)
            if s_head > 0.002:
                # Flanking crisp 2D vector trail arcs while actively unspooling
                if 0.03 < s_head < 0.985:
                    arc_alpha = alpha6 * clamp01(s_head / 0.14) * (1.0 - clamp01((s_head - 0.84) / 0.145))
                    if arc_alpha > 0.01:
                        for offset_sign, stroke_w, col in ((1.0, 2.8, QColor(248, 113, 113)), (-1.0, 2.0, QColor(222, 40, 42))):
                            arc_path = QPainterPath()
                            s0 = max(0.0, s_head - 0.16)
                            started = False
                            for k_a in range(26):
                                sa = lerp(s0, s_head, k_a / 25.0)
                                c_a = _sample_station_arr(center_pts, sa)
                                t_a = _sample_station_arr(tangents, sa)
                                w_a = float(_sample_station_arr(widths[None, :].T, sa)[0])
                                off = max(14.0, w_a * 0.68) * offset_sign
                                pt_a = svg_pt_to_screen(np.array([c_a[0] - t_a[1] * off, c_a[1] + t_a[0] * off]))
                                if not started:
                                    arc_path.moveTo(pt_a)
                                    started = True
                                else:
                                    arc_path.lineTo(pt_a)
                            p.save()
                            p.setOpacity(arc_alpha * 0.52)
                            p.setPen(QPen(col, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                            p.setBrush(Qt.BrushStyle.NoBrush)
                            p.drawPath(arc_path)
                            p.restore()

                draw_vector_logo(
                    p,
                    draw_cx,
                    draw_cy,
                    draw_sz,
                    rot_deg_l=rot_deg,
                    alpha_l=alpha6,
                    with_tile=p_tile > 0.005,
                    tile_scale=s_tile / max(1e-6, cam_scale),
                    tile_alpha=clamp01(p_tile / 0.28),
                    reveal_s=s_head if s_head < 0.999 else None,
                )

                # Moving 2D drawing-head radial gleam tracking active SVG station
                if s_head < 0.985:
                    tip_pt = svg_pt_to_screen(c_now)
                    gleam_r = 46.0 * (cam_scale**0.65)
                    gleam_a = int(140 * alpha6 * (1.0 - clamp01((s_head - 0.84) / 0.145)))
                    if gleam_a > 2:
                        rg_tip = QRadialGradient(tip_pt, gleam_r)
                        rg_tip.setColorAt(0.0, QColor(255, 175, 155, gleam_a))
                        rg_tip.setColorAt(0.45, QColor(222, 40, 42, gleam_a // 2))
                        rg_tip.setColorAt(1.0, QColor(222, 40, 42, 0))
                        p.save()
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(rg_tip)
                        p.drawEllipse(tip_pt, gleam_r, gleam_r)
                        p.restore()

            # Musical impact double radial pulse right on 40.50s
            if 40.50 <= t <= 41.80:
                rp = clamp01((t - 40.50) / 1.20)
                rw = min(width, height) * (0.14 + 0.42 * ease_out_expo(rp))
                ra = int(190 * ((1.0 - rp) ** 1.7))
                p.save()
                p.setOpacity(out_fade)
                p.setPen(QPen(QColor(239, 68, 68, ra), max(1.5, 5.5 * (1.0 - rp))))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(logo_cx, logo_cy), rw, rw)
                if rp > 0.08:
                    rw2 = min(width, height) * (0.10 + 0.30 * ease_out_expo(clamp01((rp - 0.08) / 0.92)))
                    ra2 = int(125 * ((1.0 - rp) ** 2.0))
                    p.setPen(QPen(QColor(248, 250, 252, ra2), max(1.0, 2.5 * (1.0 - rp))))
                    p.drawEllipse(QPointF(logo_cx, logo_cy), rw2, rw2)
                p.restore()

            # Beat 4 (40.65s+): Crisp masked 2D slide-up typography & accent bar lockup
            if t >= 40.65:
                pt = ease_out_expo((t - 40.65) / 0.60)
                pbar = ease_out_expo((t - 40.82) / 0.55)
                pu = ease_out_expo((t - 41.00) / 0.60)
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
    print("Synthesizing 45s stereo soundtrack...")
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
