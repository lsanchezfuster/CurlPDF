"""Generate 40-second Horizontal (16:9) & Vertical (9:16) CurlPDF promotional videos."""

from __future__ import annotations

import math
import subprocess
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT_DIR = Path(__file__).resolve().parent.parent
PROMO_DIR = ROOT_DIR / "promo"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

FPS = 30
DURATION_S = 40.0
TOTAL_FRAMES = int(FPS * DURATION_S)


# ---------------------------------------------------------------------------
# Easing & math helpers
# ---------------------------------------------------------------------------
def clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def ease_out_cubic(t: float) -> float:
    t = clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def ease_in_out_cubic(t: float) -> float:
    t = clamp01(t)
    return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2


def ease_out_back(t: float) -> float:
    t = clamp01(t)
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def window_alpha(t: float, t0: float, t1: float, fade: float = 0.35) -> float:
    if t < t0 or t > t1:
        return 0.0
    a_in = clamp01((t - t0) / max(0.05, fade))
    a_out = clamp01((t1 - t) / max(0.05, fade))
    return min(a_in, a_out)


# ---------------------------------------------------------------------------
# Original 120 BPM Electronic Soundtrack (40.0s, Stereo 44.1 kHz)
# ---------------------------------------------------------------------------
def _midi_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def synthesize_soundtrack(wav_path: Path, duration_s: float = DURATION_S, sr: int = 44100) -> None:
    """Synthesize a clean, punchy 120 BPM electronic soundtrack synchronized to scenes."""
    n = int(duration_s * sr)
    t = np.arange(n, dtype=np.float64) / sr
    beat_s = 0.5  # 120 BPM

    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)

    # Chord progression: Am9 (57,60,64,67,71) -> Fmaj7 (53,57,60,64) -> Cmaj9 (48,55,60,64,67) -> G6 (55,59,62,64)
    chords = [
        ([45, 57, 60, 64, 71], [69, 72, 76, 79, 76, 72, 69, 64]),
        ([41, 53, 57, 60, 64], [69, 72, 76, 77, 76, 72, 69, 65]),
        ([48, 55, 60, 64, 71], [72, 76, 79, 83, 79, 76, 72, 67]),
        ([43, 55, 59, 62, 67], [71, 74, 76, 79, 76, 74, 71, 67]),
    ]

    bar_s = 2.0  # 4 beats per chord
    for bar_idx in range(20):
        t_start = bar_idx * bar_s
        if t_start >= duration_s:
            break
        t_end = min(duration_s, t_start + bar_s)
        i0, i1 = int(t_start * sr), int(t_end * sr)
        if i1 <= i0:
            continue
        tb = t[i0:i1] - t_start
        len_b = tb[-1] + 1.0 / sr

        # Pause beat & swell before spiral hit (35.8s), then lush finale chord from 35.8s
        in_riser = 31.0 <= t_start < 35.8
        is_finale = t_start >= 35.8

        chord_notes, arp_notes = chords[bar_idx % len(chords)]
        if is_finale:
            chord_notes = [48, 55, 60, 64, 67, 72]

        # Warm stereo pad with sidechain pump
        env_pad = np.minimum(tb / 0.12, 1.0) * np.minimum((len_b - tb) / 0.18, 1.0)
        beat_phase = (tb % beat_s) / beat_s
        sidechain = 0.55 + 0.45 * np.minimum(beat_phase / 0.35, 1.0)
        if is_finale:
            sidechain = 1.0

        pad_l = np.zeros_like(tb)
        pad_r = np.zeros_like(tb)
        for idx_n, m in enumerate(chord_notes):
            f = _midi_hz(m)
            det = 0.0028 * (1 if idx_n % 2 == 0 else -1)
            w_l = 0.65 * np.sin(2 * np.pi * f * (1.0 + det) * tb) + 0.20 * np.sin(4 * np.pi * f * tb)
            w_r = 0.65 * np.sin(2 * np.pi * f * (1.0 - det) * tb) + 0.20 * np.sin(4 * np.pi * f * tb)
            pad_l += w_l
            pad_r += w_r
        pad_gain = 0.075 if not in_riser else 0.055
        left[i0:i1] += pad_l * env_pad * sidechain * pad_gain
        right[i0:i1] += pad_r * env_pad * sidechain * pad_gain

        # Punchy bass root + melodic 8th-note pluck arp (up to 35.8s)
        if t_start < 35.5:
            f_bass = _midi_hz(chord_notes[0] - 12)
            for b in range(4):
                bt0 = t_start + b * beat_s
                if bt0 >= min(duration_s, 35.8):
                    break
                bi0 = int(bt0 * sr)
                bi1 = min(n, int((bt0 + 0.42) * sr))
                tb_sub = t[bi0:bi1] - bt0
                b_env = np.exp(-tb_sub * 6.5) * np.minimum(tb_sub / 0.006, 1.0)
                sub_sig = (0.8 * np.sin(2 * np.pi * f_bass * tb_sub) + 0.25 * np.sin(4 * np.pi * f_bass * tb_sub)) * b_env * 0.24
                left[bi0:bi1] += sub_sig
                right[bi0:bi1] += sub_sig

            # Melodic pluck arp (skip during 0-2s subtle intro, or keep soft from 1.0s onward)
            if t_start >= 1.5:
                step_s = 0.25
                for step in range(8):
                    st0 = t_start + step * step_s
                    if st0 >= min(duration_s, 35.75):
                        break
                    si0 = int(st0 * sr)
                    si1 = min(n, int((st0 + 0.23) * sr))
                    ts = t[si0:si1] - st0
                    f_arp = _midi_hz(arp_notes[step % len(arp_notes)])
                    a_env = np.exp(-ts * 13.0) * np.minimum(ts / 0.004, 1.0)
                    pluck = (np.sin(2 * np.pi * f_arp * ts) + 0.35 * np.sin(4 * np.pi * f_arp * ts)) * a_env * 0.095
                    pan = 0.38 if step % 2 == 0 else 0.62
                    left[si0:si1] += pluck * (1.2 - pan)
                    right[si0:si1] += pluck * pan

    # Kick, snare/clap & hi-hat groove (from 2.0s to 35.5s, skipping beat before impact at 35.5s)
    rng = np.random.default_rng(42)
    noise_full = rng.standard_normal(n)
    # Simple bright high-pass noise for hats/snare via first difference
    hp_noise = np.diff(noise_full, prepend=0.0) * 0.6

    for beat_idx in range(4, 71):
        bt = beat_idx * beat_s
        if bt >= 35.2:
            break
        # Kick on every beat (except build-up last bar where it doubles to 8ths!)
        bi0 = int(bt * sr)
        bi1 = min(n, int((bt + 0.22) * sr))
        tk = t[bi0:bi1] - bt
        # Exponential pitch drop 135 Hz -> 46 Hz
        phase_k = 2 * np.pi * (46.0 * tk + (135.0 - 46.0) / 38.0 * (1.0 - np.exp(-38.0 * tk)))
        k_env = np.exp(-tk * 14.0) * np.minimum(tk / 0.003, 1.0)
        kick = np.sin(phase_k) * k_env * 0.42
        left[bi0:bi1] += kick
        right[bi0:bi1] += kick

        # Crisp clap/snare on beats 1 and 3 of each bar
        if beat_idx % 2 == 1 and bt < 35.0:
            si1 = min(n, int((bt + 0.16) * sr))
            tsn = t[bi0:si1] - bt
            s_env = np.exp(-tsn * 24.0) * np.minimum(tsn / 0.002, 1.0)
            sn = (hp_noise[bi0:si1] * 0.5 + 0.45 * np.sin(2 * np.pi * 195.0 * tsn) * np.exp(-tsn * 30.0)) * s_env * 0.22
            left[bi0:si1] += sn * 0.95
            right[bi0:si1] += sn * 1.05

        # Off-beat hi-hats
        ht = bt + 0.25
        if ht < 35.3:
            hi0 = int(ht * sr)
            hi1 = min(n, int((ht + 0.07) * sr))
            th = t[hi0:hi1] - ht
            h_env = np.exp(-th * 55.0) * np.minimum(th / 0.001, 1.0)
            hat = hp_noise[hi0:hi1] * h_env * 0.09
            left[hi0:hi1] += hat * 1.1
            right[hi0:hi1] += hat * 0.85

    # Tension sweep riser synchronized to spiraling vortex (31.0s -> 35.8s)
    r0, r1 = int(31.0 * sr), int(35.8 * sr)
    tr = t[r0:r1] - 31.0
    rp = tr / 4.8
    riser_freq = 220.0 * (2.0 ** (rp * 2.2))
    riser_phase = 2 * np.pi * np.cumsum(riser_freq) / sr
    riser_sig = (np.sin(riser_phase) * 0.5 + hp_noise[r0:r1] * 0.22) * (rp ** 1.8) * 0.16
    left[r0:r1] += riser_sig
    right[r0:r1] += riser_sig

    # Impact hit + sub boom + bright chime at logo reveal (35.8s)
    imp0 = int(35.8 * sr)
    imp1 = min(n, int(39.8 * sr))
    ti = t[imp0:imp1] - 35.8
    boom = np.sin(2 * np.pi * (55.0 * ti + 65.0 / 12.0 * (1.0 - np.exp(-12.0 * ti)))) * np.exp(-ti * 2.2) * 0.45
    shimmer = np.zeros_like(ti)
    for idx_c, fm in enumerate((72, 76, 79, 84, 88)):
        ff = _midi_hz(fm)
        shimmer += np.sin(2 * np.pi * ff * ti) * np.exp(-ti * (1.2 + idx_c * 0.25))
    shimmer *= 0.065 * np.minimum(ti / 0.015, 1.0)
    left[imp0:imp1] += boom + shimmer * 1.05
    right[imp0:imp1] += boom + shimmer * 0.95

    # Smooth fade-in (0.0-0.3s) and clean outro fade-out (38.5-40.0s)
    master_env = np.ones(n, dtype=np.float64)
    fi_n = int(0.25 * sr)
    master_env[:fi_n] = np.linspace(0.0, 1.0, fi_n)
    fo_0 = int(38.4 * sr)
    master_env[fo_0:] = np.linspace(1.0, 0.0, n - fo_0) ** 1.6
    left *= master_env
    right *= master_env

    # Soft tanh limiter to prevent any digital clipping
    left = np.tanh(left * 1.15) * 0.88
    right = np.tanh(right * 1.15) * 0.88

    stereo = np.stack([left, right], axis=1)
    pcm16 = np.clip(stereo * 32767.0, -32767, 32767).astype("<i2")
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


# ---------------------------------------------------------------------------
# Visual helpers
# ---------------------------------------------------------------------------
def make_studio_bg(w: int, h: int) -> Image.Image:
    """Create dark obsidian gradient backdrop with subtle crimson aura and hairline grid."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = (xx / w) - 0.5
    ny = (yy / h) - 0.42
    dist2 = nx * nx * 1.3 + ny * ny * 1.3
    glow = np.exp(-dist2 * 4.5)
    red_glow = np.exp(-(nx * nx * 2.2 + (ny - 0.12) ** 2 * 2.5))

    r = np.clip(13.0 + glow * 15.0 + red_glow * 36.0, 0, 255)
    g = np.clip(14.0 + glow * 14.0 + red_glow * 8.0, 0, 255)
    b = np.clip(19.0 + glow * 18.0 + red_glow * 12.0, 0, 255)

    # Subtle architectural hairline grid directly in RGB space
    step = 72
    r[::step, :] = np.minimum(255.0, r[::step, :] + 7.0)
    g[::step, :] = np.minimum(255.0, g[::step, :] + 7.0)
    b[::step, :] = np.minimum(255.0, b[::step, :] + 9.0)
    r[:, ::step] = np.minimum(255.0, r[:, ::step] + 7.0)
    g[:, ::step] = np.minimum(255.0, g[:, ::step] + 7.0)
    b[:, ::step] = np.minimum(255.0, b[:, ::step] + 9.0)

    arr = np.stack([r, g, b], axis=2).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB").convert("RGBA")


def round_card(img: Image.Image, target_w: int, radius: int = 20) -> Image.Image:
    w0, h0 = img.size
    target_h = max(1, round(h0 * (target_w / w0)))
    resized = img.convert("RGBA").resize((target_w, target_h), Image.Resampling.LANCZOS)
    mask = Image.new("L", (target_w, target_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, target_w - 1, target_h - 1], radius=radius, fill=255)
    resized.putalpha(mask)

    pad = 22
    out = Image.new("RGBA", (target_w + 2 * pad, target_h + 2 * pad), (0, 0, 0, 0))
    sh = Image.new("RGBA", (target_w + 2 * pad, target_h + 2 * pad), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        [pad, pad + 6, pad + target_w, pad + target_h + 6],
        radius=radius,
        fill=(0, 0, 0, 140),
    )
    sh = sh.filter(ImageFilter.GaussianBlur(12))
    out.alpha_composite(sh)
    out.alpha_composite(resized, (pad, pad))
    ImageDraw.Draw(out).rounded_rectangle(
        [pad, pad, pad + target_w - 1, pad + target_h - 1],
        radius=radius,
        outline=(255, 255, 255, 42),
        width=2,
    )
    return out


def draw_centered_text(
    draw: ImageDraw.ImageDraw,
    cx: float,
    y: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    draw.text((cx - tw * 0.5, y), text, font=font, fill=fill)


def draw_pill(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    w: float,
    h: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    bg_rgba: tuple[int, int, int, int],
    border_rgba: tuple[int, int, int, int],
    text_rgba: tuple[int, int, int, int],
) -> None:
    x0, y0, x1, y1 = cx - w * 0.5, cy - h * 0.5, cx + w * 0.5, cy + h * 0.5
    draw.rounded_rectangle([x0, y0, x1, y1], radius=h * 0.48, fill=bg_rgba, outline=border_rgba, width=2)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    draw.text((cx - tw * 0.5, cy - th * 0.58 - bbox[1] * 0.35), text, font=font, fill=text_rgba)


def draw_feature_card(
    draw: ImageDraw.ImageDraw,
    x0: float,
    y0: float,
    w: float,
    h: float,
    title: str,
    subtitle: str,
    f_title: ImageFont.FreeTypeFont,
    f_sub: ImageFont.FreeTypeFont,
    alpha: float,
    accent: tuple[int, int, int] = (225, 45, 45),
) -> None:
    a = clamp01(alpha)
    if a <= 0.01:
        return
    bg = (26, 28, 35, int(230 * a))
    border = (255, 255, 255, int(36 * a))
    draw.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=18, fill=bg, outline=border, width=2)
    # Accent pill bar on left edge
    draw.rounded_rectangle(
        [x0 + 16, y0 + 18, x0 + 23, y0 + h - 18],
        radius=4,
        fill=(accent[0], accent[1], accent[2], int(255 * a)),
    )
    draw.text((x0 + 38, y0 + h * 0.22), title, font=f_title, fill=(248, 250, 252, int(255 * a)))
    draw.text((x0 + 38, y0 + h * 0.56), subtitle, font=f_sub, fill=(168, 178, 196, int(255 * a)))


# ---------------------------------------------------------------------------
# Video Renderer
# ---------------------------------------------------------------------------
def render_video(out_mp4: Path, wav_path: Path, width: int, height: int) -> None:
    vertical = height > width
    bg_base = make_studio_bg(width, height)

    # Load app assets
    light_raw = Image.open(ROOT_DIR / "docs" / "screenshot-light.png").convert("RGBA")
    dark_raw = Image.open(ROOT_DIR / "docs" / "screenshot-dark.png").convert("RGBA")

    # Zoomed signature & signing crop (lower center + right sign card area)
    lw, lh = light_raw.size
    sig_crop = light_raw.crop((round(lw * 0.28), round(lh * 0.62), round(lw * 0.99), round(lh * 0.98)))

    # Card sizes tailored cleanly to orientation
    app_w = round(width * (0.90 if vertical else 0.72))
    light_card = round_card(light_raw, app_w, radius=18)
    dark_card = round_card(dark_raw, app_w, radius=18)

    sig_card_w = round(width * (0.88 if vertical else 0.56))
    sig_card = round_card(sig_crop, sig_card_w, radius=18)

    ico_swiss = Image.open(ROOT_DIR / "assets" / "icons" / "curlpdf_swiss_curl.png").convert("RGBA")
    ico_curly = Image.open(ROOT_DIR / "assets" / "icons" / "curlpdf_curly_sheet.png").convert("RGBA")
    ico_mascot = Image.open(ROOT_DIR / "assets" / "icons" / "curlpdf_mascot.png").convert("RGBA")

    ico_size_showcase = 190 if not vertical else 185
    s_swiss = ico_swiss.resize((ico_size_showcase, ico_size_showcase), Image.Resampling.LANCZOS)
    s_curly = ico_curly.resize((ico_size_showcase, ico_size_showcase), Image.Resampling.LANCZOS)
    s_mascot = ico_mascot.resize((ico_size_showcase, ico_size_showcase), Image.Resampling.LANCZOS)

    hero_logo_size = 290 if not vertical else 310
    hero_logo = ico_swiss.resize((hero_logo_size, hero_logo_size), Image.Resampling.LANCZOS)

    # Typography scale
    f_kicker = ImageFont.truetype(FONT_BOLD, 28 if not vertical else 30)
    f_hero = ImageFont.truetype(FONT_BOLD, 74 if not vertical else 62)
    f_h2 = ImageFont.truetype(FONT_BOLD, 50 if not vertical else 44)
    f_sub = ImageFont.truetype(FONT_REG, 30 if not vertical else 24)
    f_card_t = ImageFont.truetype(FONT_BOLD, 27 if not vertical else 30)
    f_card_s = ImageFont.truetype(FONT_REG, 20 if not vertical else 22)
    f_pill = ImageFont.truetype(FONT_BOLD, 22 if not vertical else 24)
    f_brand = ImageFont.truetype(FONT_BOLD, 88 if not vertical else 92)
    f_url = ImageFont.truetype(FONT_REG, 26 if not vertical else 26)

    # Spawn ffmpeg encoding process reading raw RGB24 stdin + wav audio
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
        "rgb24",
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
        "18",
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

    cx = width * 0.5
    rng_p = np.random.default_rng(7)
    # Pre-seeded particles for the spiral finale (initial radius fraction, angle, speed mult, size)
    particles = [
        (
            rng_p.uniform(0.35, 1.05),
            rng_p.uniform(0.0, 2 * math.pi),
            rng_p.uniform(0.85, 1.35),
            rng_p.uniform(3.0, 7.5),
            idx % 3,
        )
        for idx in range(96)
    ]

    for f_idx in range(TOTAL_FRAMES):
        t = f_idx / FPS
        frame = bg_base.copy()
        draw = ImageDraw.Draw(frame, "RGBA")

        # -------------------- Scene 1: 0.0 - 5.0s Hook --------------------
        a1 = window_alpha(t, 0.0, 5.15, fade=0.4)
        if a1 > 0.01:
            p_in = ease_out_cubic(t / 0.85)
            p_in2 = ease_out_cubic((t - 0.55) / 0.85)
            p_in3 = ease_out_cubic((t - 1.3) / 0.85)

            # Subtle drifting decorative spiral ring in background
            ring_r = min(width, height) * (0.30 + 0.04 * math.sin(t * 1.3))
            pts = []
            for k in range(110):
                u = k / 109.0
                ang = u * 3.4 * math.pi + t * 0.55
                rad = ring_r * (1.0 - 0.72 * u)
                pts.append((cx + math.cos(ang) * rad, height * 0.52 + math.sin(ang) * rad))
            draw.line(pts, fill=(225, 45, 45, int(34 * a1)), width=12)

            kicker_y = height * (0.28 if vertical else 0.25) - 24 * (1 - p_in)
            draw_pill(
                draw,
                cx,
                kicker_y,
                320 if vertical else 300,
                46,
                "MEET CURLPDF",
                f_pill,
                (225, 45, 45, int(45 * a1 * p_in)),
                (239, 68, 68, int(190 * a1 * p_in)),
                (255, 220, 220, int(255 * a1 * p_in)),
            )

            h_y = height * (0.37 if vertical else 0.35) + 32 * (1 - p_in)
            if vertical:
                draw_centered_text(draw, cx, h_y, "PDF tools shouldn't", f_hero, (248, 250, 252, int(255 * a1 * p_in)))
                draw_centered_text(draw, cx, h_y + 84, "feel bloated & slow.", f_hero, (248, 250, 252, int(255 * a1 * p_in)))
            else:
                draw_centered_text(draw, cx, h_y, "PDF tools shouldn't feel", f_hero, (248, 250, 252, int(255 * a1 * p_in)))
                draw_centered_text(draw, cx, h_y + 88, "heavy or outdated.", f_hero, (248, 250, 252, int(255 * a1 * p_in)))

            s_y = height * (0.55 if vertical else 0.56) + 26 * (1 - p_in2)
            if vertical:
                draw_centered_text(draw, cx, s_y, "Lighter and faster than", f_sub, (186, 196, 214, int(255 * a1 * p_in2)))
                draw_centered_text(draw, cx, s_y + 44, "Adobe Acrobat or Okular.", f_sub, (186, 196, 214, int(255 * a1 * p_in2)))
            else:
                draw_centered_text(
                    draw,
                    cx,
                    s_y,
                    "Lighter, faster, and cleaner than classical software like Adobe & Okular.",
                    f_sub,
                    (186, 196, 214, int(255 * a1 * p_in2)),
                )

            if p_in3 > 0.01:
                pill_y = height * (0.68 if vertical else 0.69)
                labels = ["100% Free", "Modern Qt6", "Lightweight"]
                span = 310 if vertical else 245
                for idx_l, lbl in enumerate(labels):
                    px_p = cx + (idx_l - 1) * (span if not vertical else 0)
                    py_p = pill_y + (idx_l * 68 if vertical else 0)
                    draw_pill(
                        draw,
                        px_p,
                        py_p,
                        280 if vertical else 218,
                        48,
                        lbl,
                        f_pill,
                        (255, 255, 255, int(18 * a1 * p_in3)),
                        (255, 255, 255, int(55 * a1 * p_in3)),
                        (240, 244, 248, int(255 * a1 * p_in3)),
                    )

        # -------------------- Scene 2: 5.0 - 11.5s Light / Dark Wipe --------------------
        a2 = window_alpha(t, 4.9, 11.7, fade=0.4)
        if a2 > 0.01:
            t_loc = t - 4.9
            p_slide = ease_out_cubic(t_loc / 0.7)
            draw_centered_text(
                draw,
                cx,
                height * (0.075 if vertical else 0.055),
                "Clean, intuitive & effortless",
                f_h2,
                (248, 250, 252, int(255 * a2)),
            )
            draw_centered_text(
                draw,
                cx,
                height * (0.125 if vertical else 0.118),
                "Light & Dark themes · Instant startup · Zero clutter",
                f_sub,
                (176, 186, 204, int(255 * a2)),
            )

            card_x = round((width - light_card.width) * 0.5)
            card_y = round(height * (0.28 if vertical else 0.21) + 45 * (1 - p_slide))

            # Render Light card, then horizontal Dark-mode wipe between t_loc=1.8..4.8
            wipe_p = ease_in_out_cubic((t_loc - 1.8) / 2.6)
            composite_card = light_card.copy()
            split_x = round(composite_card.width * wipe_p)
            if split_x > 0:
                dark_slice = dark_card.crop((0, 0, split_x, dark_card.height))
                composite_card.paste(dark_slice, (0, 0))
            if a2 < 0.99:
                alpha_ch = composite_card.getchannel("A").point(lambda v: int(v * a2))
                composite_card.putalpha(alpha_ch)
            frame.alpha_composite(composite_card, (card_x, card_y))

            if 0.02 < wipe_p < 0.98:
                gx = card_x + split_x
                draw.line(
                    [(gx, card_y + 20), (gx, card_y + light_card.height - 20)],
                    fill=(239, 68, 68, int(235 * a2)),
                    width=5,
                )

            if vertical:
                draw_centered_text(
                    draw,
                    cx,
                    card_y + light_card.height + 55,
                    "Read, highlight, fill forms, organize pages",
                    f_sub,
                    (210, 218, 232, int(255 * a2)),
                )
                draw_centered_text(
                    draw,
                    cx,
                    card_y + light_card.height + 102,
                    "& sign — without fighting the interface.",
                    f_sub,
                    (210, 218, 232, int(255 * a2)),
                )

        # -------------------- Scene 3: 11.5 - 18.0s Sharp Signing & Stamps --------------------
        a3 = window_alpha(t, 11.35, 18.2, fade=0.4)
        if a3 > 0.01:
            t_loc = t - 11.35
            p_in = ease_out_cubic(t_loc / 0.7)
            draw_centered_text(
                draw,
                cx,
                height * (0.07 if vertical else 0.06),
                "Good-looking results in seconds",
                f_h2,
                (248, 250, 252, int(255 * a3)),
            )
            draw_centered_text(
                draw,
                cx,
                height * (0.12 if vertical else 0.125),
                "Adaptive vector & calligraphic stamps + PAdES cryptography",
                f_sub,
                (176, 186, 204, int(255 * a3)),
            )

            sc = sig_card.copy()
            if a3 < 0.99:
                sc.putalpha(sc.getchannel("A").point(lambda v: int(v * a3)))

            if vertical:
                sx = round((width - sc.width) * 0.5)
                sy = round(height * 0.21 + 36 * (1 - p_in))
                frame.alpha_composite(sc, (sx, sy))
                cards = [
                    ("Official Certificates", "PKCS#12 · Hardware Smartcards · NSS"),
                    ("Calligraphic & Classic", "Fleur De Leah flourishes & custom PNGs"),
                    ("Tamper-Evident Trust", "SHA-256 PAdES + RFC 3161 TSA timestamps"),
                ]
                cy0 = sy + sc.height + 42
                for idx_c, (ct, cs) in enumerate(cards):
                    cp = ease_out_cubic((t_loc - 0.4 - idx_c * 0.4) / 0.55)
                    draw_feature_card(
                        draw,
                        width * 0.08 + (1 - cp) * 40,
                        cy0 + idx_c * 142,
                        width * 0.84,
                        120,
                        ct,
                        cs,
                        f_card_t,
                        f_card_s,
                        a3 * cp,
                    )
            else:
                sx = round(width * 0.045 + 30 * (1 - p_in))
                sy = round(height * 0.24)
                frame.alpha_composite(sc, (sx, sy))
                cards = [
                    ("Official Certificates", "PKCS#12, DNIe / PKCS#11 & NSS stores"),
                    ("Good-Looking Stamps", "Calligraphic ink pen, Classic & Seal styles"),
                    ("Cryptographic Proof", "PAdES SHA-256 + Inspector verification"),
                ]
                rx = sx + sc.width + 26
                rw = width - rx - width * 0.045
                for idx_c, (ct, cs) in enumerate(cards):
                    cp = ease_out_cubic((t_loc - 0.4 - idx_c * 0.4) / 0.55)
                    draw_feature_card(
                        draw,
                        rx + (1 - cp) * 40,
                        height * 0.26 + idx_c * 175,
                        rw,
                        144,
                        ct,
                        cs,
                        f_card_t,
                        f_card_s,
                        a3 * cp,
                    )

        # -------------------- Scene 4: 18.0 - 24.5s Free All-in-One Features --------------------
        a4 = window_alpha(t, 17.85, 24.7, fade=0.4)
        if a4 > 0.01:
            t_loc = t - 17.85
            draw_centered_text(
                draw,
                cx,
                height * (0.08 if vertical else 0.085),
                "Everything you actually need",
                f_h2,
                (248, 250, 252, int(255 * a4)),
            )
            draw_centered_text(
                draw,
                cx,
                height * (0.135 if vertical else 0.155),
                "100% Free & Open Source — zero subscriptions or paywalls",
                f_sub,
                (239, 108, 108, int(255 * a4)),
            )

            items = [
                ("Smart Form Filling", "AcroForm text boxes, dropdowns, Tab navigation & checks"),
                ("Precision Annotations", "Background highlights, shapes, freehand ink & Ctrl+Z undo"),
                ("Threaded Comments", "Author tracking, read-only guards, replies & Resolved status"),
                ("Page Organizer", "Drag-and-drop reorder, extract, merge & permanent rotate"),
                ("Fluid 800% Reading", "Instant off-screen memory eviction & native two-sided CUPS print"),
                ("Presentation Ready", "Full-screen presentation mode (F5) & Reader view (F11)"),
            ]
            if vertical:
                cw = width * 0.86
                ch = 158
                x0 = (width - cw) * 0.5
                y_start = height * 0.22
                for idx_i, (it_t, it_s) in enumerate(items):
                    cp = ease_out_cubic((t_loc - idx_i * 0.22) / 0.5)
                    draw_feature_card(
                        draw,
                        x0 + (1 - cp) * 35,
                        y_start + idx_i * (ch + 24),
                        cw,
                        ch,
                        it_t,
                        it_s,
                        f_card_t,
                        f_card_s,
                        a4 * cp,
                    )
            else:
                cols = 2
                gap_x = 34
                gap_y = 28
                cw = (width * 0.84 - gap_x) / 2.0
                ch = 175
                x_left = width * 0.08
                y_start = height * 0.26
                for idx_i, (it_t, it_s) in enumerate(items):
                    col = idx_i % cols
                    row = idx_i // cols
                    cp = ease_out_cubic((t_loc - idx_i * 0.22) / 0.5)
                    draw_feature_card(
                        draw,
                        x_left + col * (cw + gap_x),
                        y_start + row * (ch + gap_y) + (1 - cp) * 24,
                        cw,
                        ch,
                        it_t,
                        it_s,
                        f_card_t,
                        f_card_s,
                        a4 * cp,
                    )

        # -------------------- Scene 5: 24.5 - 31.0s Customizable & All OS --------------------
        a5 = window_alpha(t, 24.35, 31.2, fade=0.4)
        if a5 > 0.01:
            t_loc = t - 24.35
            draw_centered_text(
                draw,
                cx,
                height * (0.085 if vertical else 0.085),
                "Highly customizable. Everywhere.",
                f_h2,
                (248, 250, 252, int(255 * a5)),
            )
            draw_centered_text(
                draw,
                cx,
                height * (0.14 if vertical else 0.155),
                "Choose your own app icon · Scale UI 100%–165% · Light & Dark",
                f_sub,
                (176, 186, 204, int(255 * a5)),
            )

            icons_show = [
                ("Flat Swiss Curl", s_swiss),
                ("Curly Sheet", s_curly),
                ("Cute Mascot", s_mascot),
            ]
            icon_y = round(height * (0.31 if vertical else 0.34))
            spacing = 310 if vertical else 340
            for idx_ic, (iname, ic_img) in enumerate(icons_show):
                cp = ease_out_back((t_loc - idx_ic * 0.28) / 0.65)
                if cp <= 0.01:
                    continue
                float_dy = math.sin(t * 2.6 + idx_ic * 1.4) * 7.0
                ix = round(cx + (idx_ic - 1) * spacing - ic_img.width * 0.5)
                iy = round(icon_y + float_dy + (1 - clamp01(cp)) * 30)
                ic_copy = ic_img.copy()
                if a5 < 0.99:
                    ic_copy.putalpha(ic_copy.getchannel("A").point(lambda v: int(v * a5)))
                frame.alpha_composite(ic_copy, (ix, iy))
                draw_centered_text(
                    draw,
                    cx + (idx_ic - 1) * spacing,
                    iy + ic_img.height + 16,
                    iname,
                    f_card_s,
                    (226, 232, 240, int(255 * a5 * clamp01(cp))),
                )

            p_os = ease_out_cubic((t_loc - 1.3) / 0.6)
            os_y = height * (0.56 if vertical else 0.68)
            draw_centered_text(
                draw,
                cx,
                os_y,
                "Runs natively across all major operating systems",
                f_sub,
                (200, 210, 224, int(255 * a5 * p_os)),
            )
            os_pills = ["Linux (.deb)", "Windows", "macOS"]
            for idx_o, o_lbl in enumerate(os_pills):
                px = cx + (idx_o - 1) * (275 if vertical else 260)
                py = os_y + (95 if vertical else 76)
                draw_pill(
                    draw,
                    px,
                    py,
                    240 if vertical else 225,
                    54,
                    o_lbl,
                    f_pill,
                    (225, 45, 45, int(40 * a5 * p_os)),
                    (239, 68, 68, int(200 * a5 * p_os)),
                    (255, 240, 240, int(255 * a5 * p_os)),
                )

        # -------------------- Scene 6: 31.0 - 40.0s Swirling Spiral -> Logo --------------------
        if t >= 30.85:
            a6_in = clamp01((t - 30.85) / 0.4)
            logo_cx = cx
            logo_cy = height * (0.40 if vertical else 0.37)

            # Swirling contracting multi-arm logarithmic vortex (30.85s -> 35.8s)
            p_swirl = clamp01((t - 30.95) / 4.85)
            # Angular spin accelerates smoothly toward 35.8s
            spin = (p_swirl ** 1.85) * 16.5

            if p_swirl < 1.0:
                swirl_fade = a6_in * (1.0 - clamp01((p_swirl - 0.88) / 0.12))
                max_r = min(width, height) * (0.58 * (1.0 - 0.78 * ease_in_out_cubic(p_swirl)))
                for arm in range(3):
                    arm_off = arm * (2.0 * math.pi / 3.0)
                    pts = []
                    steps_s = 120
                    for k in range(steps_s):
                        u = k / (steps_s - 1.0)
                        # True logarithmic inward curl
                        theta = spin + arm_off + u * 3.8 * math.pi
                        rad = max(6.0, max_r * math.exp(-2.15 * u))
                        pts.append((logo_cx + math.cos(theta) * rad, logo_cy + math.sin(theta) * rad))
                    col_rgb = (235, 52, 46) if arm == 0 else ((205, 34, 34) if arm == 1 else (255, 118, 92))
                    w_arm = round(16 - arm * 3 - p_swirl * 5)
                    draw.line(pts, fill=(col_rgb[0], col_rgb[1], col_rgb[2], int(215 * swirl_fade)), width=max(4, w_arm))

                # Orbiting glowing particles pulled into center
                for r_f, a0, spd, psz, col_i in particles:
                    rad_p = min(width, height) * 0.56 * r_f * (1.0 - 0.90 * ease_in_out_cubic(p_swirl))
                    ang_p = a0 + spin * spd
                    px = logo_cx + math.cos(ang_p) * rad_p
                    py = logo_cy + math.sin(ang_p) * rad_p
                    p_col = (248, 90, 72) if col_i == 0 else ((255, 210, 200) if col_i == 1 else (210, 32, 32))
                    draw.ellipse(
                        [px - psz, py - psz, px + psz, py + psz],
                        fill=(p_col[0], p_col[1], p_col[2], int(200 * swirl_fade)),
                    )

            # Musical impact shockwave & official logo reveal at t = 35.8s
            if t >= 35.45:
                if t >= 35.75:
                    p_ring = clamp01((t - 35.75) / 1.05)
                    r_wave = min(width, height) * (0.08 + 0.45 * ease_out_cubic(p_ring))
                    ring_a = int(210 * (1.0 - p_ring) ** 1.6)
                    draw.ellipse(
                        [logo_cx - r_wave, logo_cy - r_wave, logo_cx + r_wave, logo_cy + r_wave],
                        outline=(239, 68, 68, ring_a),
                        width=max(2, round(10 * (1.0 - p_ring))),
                    )

                p_logo = ease_out_back((t - 35.45) / 0.75)
                sc_logo = max(0.05, 0.25 + 0.75 * p_logo)
                l_w = max(8, round(hero_logo.width * sc_logo))
                l_h = max(8, round(hero_logo.height * sc_logo))
                rot_deg = (1.0 - clamp01((t - 35.45) / 0.55)) * 120.0
                logo_frame = hero_logo.resize((l_w, l_h), Image.Resampling.LANCZOS)
                if rot_deg > 0.5:
                    logo_frame = logo_frame.rotate(-rot_deg, resample=Image.Resampling.BICUBIC, expand=True)
                l_alpha = clamp01((t - 35.45) / 0.35)
                if l_alpha < 0.99:
                    logo_frame.putalpha(logo_frame.getchannel("A").point(lambda v: int(v * l_alpha)))
                frame.alpha_composite(
                    logo_frame,
                    (round(logo_cx - logo_frame.width * 0.5), round(logo_cy - logo_frame.height * 0.5)),
                )

            # Final wordmark lockup (36.1s -> 40.0s)
            if t >= 36.1:
                p_txt = ease_out_cubic((t - 36.1) / 0.65)
                p_url = ease_out_cubic((t - 36.5) / 0.65)
                y_brand = logo_cy + hero_logo.height * 0.5 + (55 if vertical else 38) + 20 * (1 - p_txt)
                draw_centered_text(draw, cx, y_brand, "CurlPDF", f_brand, (248, 250, 252, int(255 * p_txt)))
                draw_centered_text(
                    draw,
                    cx,
                    y_brand + 104,
                    "Light · Modern · Free & Open Source",
                    f_sub,
                    (239, 108, 108, int(255 * p_url)),
                )
                draw_centered_text(
                    draw,
                    cx,
                    y_brand + 158,
                    "github.com/lsanchezfuster/CurlPDF",
                    f_url,
                    (176, 186, 204, int(255 * p_url)),
                )

        proc.stdin.write(frame.convert("RGB").tobytes())

    proc.stdin.close()
    stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg failed ({rc}): {stderr_out}")


def main() -> None:
    PROMO_DIR.mkdir(parents=True, exist_ok=True)
    wav_path = PROMO_DIR / "curlpdf_soundtrack.wav"
    print("Synthesizing 40s stereo soundtrack...")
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
