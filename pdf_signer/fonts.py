"""Cross-platform font discovery for Linux, Windows, and macOS."""

from __future__ import annotations

import os
import sys
from pathlib import Path

_IS_WINDOWS = sys.platform.startswith("win")
_IS_MACOS = sys.platform == "darwin"


def _win_fonts_dir() -> Path:
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows"
    return Path(windir) / "Fonts"


def _win_font(name: str) -> str:
    return str(_win_fonts_dir() / name)


def get_reportlab_font_candidates() -> dict[
    str, tuple[tuple[str, str, str, str, str, str], ...]
]:
    """Return ReportLab (regular, bold, italic, reg_name, bold_name, ital_name) candidates."""
    win_sans = (
        (
            _win_font("arial.ttf"),
            _win_font("arialbd.ttf"),
            _win_font("ariali.ttf"),
            "SignerArial",
            "SignerArial-Bold",
            "SignerArial-Italic",
        ),
        (
            _win_font("calibri.ttf"),
            _win_font("calibrib.ttf"),
            _win_font("calibrii.ttf"),
            "SignerCalibri",
            "SignerCalibri-Bold",
            "SignerCalibri-Italic",
        ),
        (
            _win_font("segoeui.ttf"),
            _win_font("segoeuib.ttf"),
            _win_font("segoeuii.ttf"),
            "SignerSegoeUI",
            "SignerSegoeUI-Bold",
            "SignerSegoeUI-Italic",
        ),
    )
    linux_sans = (
        (
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
            "SignerSans",
            "SignerSans-Bold",
            "SignerSans-Italic",
        ),
        (
            "/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf",
            "/usr/share/fonts/truetype/crosextra/Carlito-Bold.ttf",
            "/usr/share/fonts/truetype/crosextra/Carlito-Italic.ttf",
            "SignerCarlito",
            "SignerCarlito-Bold",
            "SignerCarlito-Italic",
        ),
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
            "SignerDejaVu",
            "SignerDejaVu-Bold",
            "SignerDejaVu-Italic",
        ),
    )

    win_times = (
        (
            _win_font("times.ttf"),
            _win_font("timesbd.ttf"),
            _win_font("timesi.ttf"),
            "SignerWinTimes",
            "SignerWinTimes-Bold",
            "SignerWinTimes-Italic",
        ),
    )
    linux_times = (
        (
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
            "SignerTimes",
            "SignerTimes-Bold",
            "SignerTimes-Italic",
        ),
    )

    win_serif = (
        (
            _win_font("georgia.ttf"),
            _win_font("georgiab.ttf"),
            _win_font("georgiai.ttf"),
            "SignerGeorgia",
            "SignerGeorgia-Bold",
            "SignerGeorgia-Italic",
        ),
        *win_times,
    )
    linux_serif = (
        (
            "/usr/share/fonts/truetype/crosextra/Caladea-Regular.ttf",
            "/usr/share/fonts/truetype/crosextra/Caladea-Bold.ttf",
            "/usr/share/fonts/truetype/crosextra/Caladea-Italic.ttf",
            "SignerCaladea",
            "SignerCaladea-Bold",
            "SignerCaladea-Italic",
        ),
        (
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
            "SignerSerif",
            "SignerSerif-Bold",
            "SignerSerif-Italic",
        ),
    )

    win_mono = (
        (
            _win_font("consola.ttf"),
            _win_font("consolab.ttf"),
            _win_font("consolai.ttf"),
            "SignerConsolas",
            "SignerConsolas-Bold",
            "SignerConsolas-Italic",
        ),
        (
            _win_font("cour.ttf"),
            _win_font("courbd.ttf"),
            _win_font("couri.ttf"),
            "SignerCourierNew",
            "SignerCourierNew-Bold",
            "SignerCourierNew-Italic",
        ),
    )
    linux_mono = (
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Oblique.ttf",
            "SignerMono",
            "SignerMono-Bold",
            "SignerMono-Italic",
        ),
    )

    win_cal = (
        (
            _win_font("timesi.ttf"),
            _win_font("timesbi.ttf"),
            _win_font("timesi.ttf"),
            "SignerWinCal",
            "SignerWinCal-Bold",
            "SignerWinCal-Italic",
        ),
        (
            _win_font("georgiai.ttf"),
            _win_font("georgiaz.ttf"),
            _win_font("georgiai.ttf"),
            "SignerWinCalGeorgia",
            "SignerWinCalGeorgia-Bold",
            "SignerWinCalGeorgia-Italic",
        ),
    )
    linux_cal = (
        (
            "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Italic.ttf",
            "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Bold.ttf",
            "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Italic.ttf",
            "SignerCalligraphy",
            "SignerCalligraphy-Bold",
            "SignerCalligraphy-Italic",
        ),
        (
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-BoldItalic.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
            "SignerCalligraphySerif",
            "SignerCalligraphySerif-Bold",
            "SignerCalligraphySerif-Italic",
        ),
    )

    if _IS_WINDOWS:
        sans = win_sans + linux_sans
        times = win_times + linux_times
        serif = win_serif + linux_serif
        mono = win_mono + linux_mono
        cal = win_cal + linux_cal
    else:
        sans = linux_sans + win_sans
        times = linux_times + win_times
        serif = linux_serif + win_serif
        mono = linux_mono + win_mono
        cal = linux_cal + win_cal

    return {
        "sans": sans,
        "times": times,
        "serif": serif,
        "mono": mono,
        "calligraphy": cal,
        "calligraphy_brush": cal,
        "calligraphy_baroque": cal,
    }


def get_baroque_font_candidates() -> tuple[str, ...]:
    """Return ordered TTF/OTF font paths for ornate baroque signatures."""
    bundled = str(
        Path(__file__).resolve().parent / "fonts_data" / "FleurDeLeah-Regular.ttf"
    )
    return (bundled,) + get_calligraphy_font_candidates(brush=False)


def get_calligraphy_font_candidates(brush: bool = False) -> tuple[str, ...]:
    """Return ordered TTF/OTF font paths for calligraphic ink stamps."""
    linux_chancery = (
        "/usr/share/fonts/opentype/urw-base35/Z003-MediumItalic.otf",
        "/usr/share/fonts/opentype/lobstertwo/LobsterTwo-Italic.otf",
        "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Italic.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
    )
    linux_brush = (
        "/usr/share/fonts/opentype/lobstertwo/LobsterTwo-Italic.otf",
        "/usr/share/fonts/opentype/urw-base35/Z003-MediumItalic.otf",
        "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Italic.ttf",
    )
    win_chancery = (
        _win_font("MTCORSVA.TTF"),
        _win_font("Gabriola.ttf"),
        _win_font("segoesc.ttf"),
        _win_font("palai.ttf"),
        _win_font("georgiai.ttf"),
        _win_font("timesi.ttf"),
    )
    win_brush = (
        _win_font("segoesc.ttf"),
        _win_font("Inkfree.ttf"),
        _win_font("MTCORSVA.TTF"),
        _win_font("Gabriola.ttf"),
        _win_font("timesi.ttf"),
    )
    if _IS_WINDOWS:
        return (win_brush + linux_brush) if brush else (win_chancery + linux_chancery)
    return (linux_brush + win_brush) if brush else (linux_chancery + win_chancery)


def get_calligraphy_meta_font_candidates() -> tuple[str, ...]:
    """Return ordered italic serif TTF paths for calligraphy metadata text."""
    linux_meta = (
        "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Italic.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
    )
    win_meta = (
        _win_font("georgiai.ttf"),
        _win_font("timesi.ttf"),
        _win_font("palai.ttf"),
    )
    return (win_meta + linux_meta) if _IS_WINDOWS else (linux_meta + win_meta)


def resolve_ttf_font_path(font_family: str) -> str | None:
    """Return an existing regular Unicode TTF/OTF path for the requested font family."""
    win_map: dict[str, tuple[str, ...]] = {
        "sans": (_win_font("segoeui.ttf"), _win_font("arial.ttf"), _win_font("calibri.ttf")),
        "times": (_win_font("times.ttf"),),
        "serif": (_win_font("georgia.ttf"), _win_font("times.ttf")),
        "calligraphy": get_calligraphy_font_candidates(brush=False),
        "calligraphy_brush": get_calligraphy_font_candidates(brush=True),
        "calligraphy_baroque": get_baroque_font_candidates(),
        "mono": (_win_font("consola.ttf"), _win_font("cour.ttf")),
    }
    linux_map: dict[str, tuple[str, ...]] = {
        "sans": (
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ),
        "times": ("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",),
        "serif": (
            "/usr/share/fonts/truetype/crosextra/Caladea-Regular.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
        ),
        "calligraphy": get_calligraphy_font_candidates(brush=False),
        "calligraphy_brush": get_calligraphy_font_candidates(brush=True),
        "calligraphy_baroque": get_baroque_font_candidates(),
        "mono": ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",),
    }
    primary = win_map if _IS_WINDOWS else linux_map
    secondary = linux_map if _IS_WINDOWS else win_map
    key = font_family if font_family in primary else "sans"
    for candidate in primary[key] + secondary[key]:
        if Path(candidate).is_file():
            return candidate
    return None


def qt_font_family(font_family: str) -> str:
    """Return the best Qt display font family name for the current OS."""
    if _IS_WINDOWS:
        mapping = {
            "sans": "Arial",
            "times": "Times New Roman",
            "serif": "Georgia",
            "calligraphy": "Monotype Corsiva",
            "calligraphy_brush": "Segoe Script",
            "calligraphy_baroque": "Fleur De Leah",
            "mono": "Consolas",
        }
        return mapping.get(font_family, "Arial")
    if _IS_MACOS:
        mapping = {
            "sans": "Helvetica Neue",
            "times": "Times New Roman",
            "serif": "Georgia",
            "calligraphy": "Snell Roundhand",
            "calligraphy_brush": "Brush Script MT",
            "calligraphy_baroque": "Fleur De Leah",
            "mono": "Menlo",
        }
        return mapping.get(font_family, "Helvetica Neue")
    mapping = {
        "sans": "Liberation Sans",
        "times": "Liberation Serif",
        "serif": "Caladea",
        "calligraphy": "Z003",
        "calligraphy_brush": "Lobster Two",
        "calligraphy_baroque": "Fleur De Leah",
        "mono": "DejaVu Sans Mono",
    }
    return mapping.get(font_family, "Liberation Sans")
