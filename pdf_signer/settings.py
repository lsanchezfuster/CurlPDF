"""Persistent user preferences, saved certificate history, and credential storage."""

from __future__ import annotations

import getpass
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet

KEYRING_SERVICE = "linux-pdf-signer"

UI_SCALES: dict[str, tuple[str, float]] = {
    "compact": ("100%", 1.0),
    "comfortable": ("120%", 1.2),
    "large": ("140%", 1.4),
    "xlarge": ("165%", 1.65),
}

APP_ICON_CHOICES: dict[str, tuple[str, str, str]] = {
    "swiss_curl": (
        "Flat Swiss Curl",
        "Minimalist vermilion spiral emblem",
        "assets/icons/curlpdf_swiss_curl.png",
    ),
    "curly_sheet": (
        "Swiss Curly Sheet",
        "Minimalist curly-haired document",
        "assets/icons/curlpdf_curly_sheet.png",
    ),
    "mascot": (
        "Cute Mascot",
        "3D smiling curly PDF character",
        "assets/icons/curlpdf_mascot.png",
    ),
}


@dataclass
class SavedCert:
    """A previously used PKCS#12 (.p12 / .pfx) certificate entry."""

    path: str
    label: str
    remember_password: bool = False
    last_used: str = ""


@dataclass
class AppSettings:
    """Persisted application preferences and saved certificate list."""

    saved_certs: list[SavedCert] = field(default_factory=list)
    last_cert_path: str = ""
    cert_source_mode: str = "p12"  # "p12" | "nss" | "win_store" | "pkcs11"
    last_nss_db: str = ""
    last_nss_nickname: str = ""
    last_win_cert_thumbprint: str = ""

    style: str = "classic"
    font_family: str = "sans"
    accent_color: str = "navy"

    image_path: str = ""
    reason: str = ""
    location: str = ""

    show_date: bool = True
    show_reason: bool = True
    show_location: bool = True
    show_border: bool = True

    tsa_preset: str = "none"
    tsa_custom_url: str = ""
    embed_ltv: bool = False

    pkcs11_module_path: str = ""
    pkcs11_token_label: str = ""
    last_dir: str = ""
    ui_scale: str = "compact"
    theme: str = "light"
    app_icon: str = ""
    side_panel_width: int = 0
    nav_panel_width: int = 0
    comment_author: str = ""
    recent_files: list[str] = field(default_factory=list)
    two_page_view: bool = False


def default_comment_author() -> str:
    """Return a clean default author name from the current OS user."""
    try:
        user = getpass.getuser().strip()
        if user:
            return user
    except Exception:
        pass
    env_user = (os.environ.get("USER") or os.environ.get("USERNAME") or "").strip()
    return env_user or "Reviewer"


def get_config_path(config_path: str | Path | None = None) -> Path:
    """Resolve the config file path, honoring PDF_SIGNER_CONFIG / LINUX_PDF_SIGNER_CONFIG."""
    if config_path is not None:
        return Path(config_path)
    env_override = (
        os.environ.get("PDF_SIGNER_CONFIG", "").strip()
        or os.environ.get("LINUX_PDF_SIGNER_CONFIG", "").strip()
    )
    if env_override:
        return Path(env_override)
    if sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "PDFSigner" / "config.json"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "linux-pdf-signer" / "config.json"


def _safe_nonneg_int(val: object, default: int = 0) -> int:
    try:
        return max(0, int(val))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def load_settings(config_path: str | Path | None = None) -> AppSettings:
    """Load persisted settings from disk, returning defaults if absent or corrupt."""
    path = get_config_path(config_path)
    if not path.is_file():
        return AppSettings()

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return AppSettings()
    except Exception:
        return AppSettings()

    certs: list[SavedCert] = []
    for item in raw.get("saved_certs", []):
        if isinstance(item, dict) and item.get("path"):
            certs.append(
                SavedCert(
                    path=str(item["path"]),
                    label=str(item.get("label") or Path(str(item["path"])).name),
                    remember_password=bool(item.get("remember_password", False)),
                    last_used=str(item.get("last_used", "")),
                )
            )

    raw_recent = raw.get("recent_files", [])
    recent = (
        [str(p) for p in raw_recent if isinstance(p, str) and p.strip()][:100]
        if isinstance(raw_recent, list)
        else []
    )

    return AppSettings(
        saved_certs=certs,
        last_cert_path=str(raw.get("last_cert_path", "")),
        cert_source_mode=str(raw.get("cert_source_mode", "p12")),
        last_nss_db=str(raw.get("last_nss_db", "")),
        last_nss_nickname=str(raw.get("last_nss_nickname", "")),
        last_win_cert_thumbprint=str(raw.get("last_win_cert_thumbprint", "")),
        style=str(raw.get("style", "classic")),
        font_family=str(raw.get("font_family", "sans")),
        accent_color=str(raw.get("accent_color", "navy")),
        image_path=str(raw.get("image_path", "")),
        reason=str(raw.get("reason", "")),
        location=str(raw.get("location", "")),
        show_date=bool(raw.get("show_date", True)),
        show_reason=bool(raw.get("show_reason", True)),
        show_location=bool(raw.get("show_location", True)),
        show_border=bool(raw.get("show_border", True)),
        tsa_preset=str(raw.get("tsa_preset", "none")),
        tsa_custom_url=str(raw.get("tsa_custom_url", "")),
        embed_ltv=bool(raw.get("embed_ltv", False)),
        pkcs11_module_path=str(raw.get("pkcs11_module_path", "")),
        pkcs11_token_label=str(raw.get("pkcs11_token_label", "")),
        last_dir=str(raw.get("last_dir", "")),
        ui_scale=str(raw.get("ui_scale", "comfortable")),
        theme=str(raw.get("theme", "light")) if str(raw.get("theme", "light")) in ("light", "dark") else "light",
        app_icon=(
            str(raw.get("app_icon", ""))
            if str(raw.get("app_icon", "")) in APP_ICON_CHOICES
            else ""
        ),
        side_panel_width=_safe_nonneg_int(raw.get("side_panel_width", 0), 0),
        nav_panel_width=_safe_nonneg_int(raw.get("nav_panel_width", 0), 0),
        comment_author=str(raw.get("comment_author", "")).strip(),
        recent_files=recent,
        two_page_view=bool(raw.get("two_page_view", False)),
    )


def resolve_app_icon_path(icon_key: str) -> Path | None:
    """Resolve the PNG path for an icon key (defaults to swiss_curl -> fallback curlpdf.png)."""
    key = icon_key if icon_key in APP_ICON_CHOICES else "swiss_curl"
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    rel = APP_ICON_CHOICES[key][2]
    cand = base / rel
    if cand.is_file():
        return cand
    fallback = base / "assets" / "curlpdf.png"
    return fallback if fallback.is_file() else None


def install_user_desktop_icon(icon_key: str) -> bool:
    """Update the user's Linux desktop launcher icon in ~/.local/share/icons/hicolor."""
    if sys.platform.startswith("win"):
        return False
    src = resolve_app_icon_path(icon_key)
    if src is None or not src.is_file():
        return False
    try:
        from PIL import Image

        xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
        data_root = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
        dir_512 = data_root / "icons" / "hicolor" / "512x512" / "apps"
        dir_256 = data_root / "icons" / "hicolor" / "256x256" / "apps"
        dir_512.mkdir(parents=True, exist_ok=True)
        dir_256.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dir_512 / "curlpdf.png")
        with Image.open(src) as im:
            im.convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS).save(
                dir_256 / "curlpdf.png"
            )
        hicolor_root = data_root / "icons" / "hicolor"
        for cmd in (
            ["gtk-update-icon-cache", "-f", "-t", str(hicolor_root)],
            ["xdg-icon-resource", "forceupdate", "--theme", "hicolor"],
        ):
            try:
                subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=False,
                )
            except Exception:
                pass
        return True
    except Exception:
        return False


def _atomic_write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass

    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=".tmp-", suffix=".part"
    )
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_settings(
    settings: AppSettings, config_path: str | Path | None = None
) -> None:
    """Atomically write settings JSON with private directory permissions."""
    path = get_config_path(config_path)
    payload = asdict(settings)
    data = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    _atomic_write_private(path, data)


def upsert_saved_cert(
    settings: AppSettings,
    path: str,
    label: str,
    remember_password: bool,
) -> None:
    """Insert or update a saved certificate and mark it as most recently used."""
    norm_path = str(Path(path).resolve()) if path else path
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    remaining = [c for c in settings.saved_certs if c.path != norm_path]
    entry = SavedCert(
        path=norm_path,
        label=label.strip() or Path(norm_path).name,
        remember_password=remember_password,
        last_used=now_iso,
    )
    settings.saved_certs = [entry] + remaining
    settings.last_cert_path = norm_path


def remove_saved_cert(settings: AppSettings, path: str) -> None:
    """Remove a certificate from saved_certs and clear last_cert_path if matched."""
    settings.saved_certs = [c for c in settings.saved_certs if c.path != path]
    if settings.last_cert_path == path:
        settings.last_cert_path = (
            settings.saved_certs[0].path if settings.saved_certs else ""
        )


def push_recent_file(
    settings: AppSettings, path: str, max_items: int = 100
) -> None:
    """Record path at the front of settings.recent_files without duplicates."""
    if not path:
        return
    norm = str(Path(path).resolve())
    remaining = [p for p in settings.recent_files if p != norm]
    settings.recent_files = [norm] + remaining[: max(0, max_items - 1)]


def _keyring_disabled() -> bool:
    return os.environ.get("LINUX_PDF_SIGNER_DISABLE_KEYRING", "") == "1"


def _local_store_paths(config_path: str | Path | None = None) -> tuple[Path, Path]:
    cfg_dir = get_config_path(config_path).parent
    return cfg_dir / ".key", cfg_dir / "credentials.enc"


def _get_or_create_fernet(key_path: Path, create: bool) -> Fernet | None:
    if key_path.is_file():
        try:
            return Fernet(key_path.read_bytes().strip())
        except Exception:
            if not create:
                return None
    if not create:
        return None
    key = Fernet.generate_key()
    _atomic_write_private(key_path, key)
    return Fernet(key)


def _load_local_credentials(config_path: str | Path | None = None) -> dict[str, str]:
    key_path, enc_path = _local_store_paths(config_path)
    if not enc_path.is_file():
        return {}
    fernet = _get_or_create_fernet(key_path, create=False)
    if fernet is None:
        return {}
    try:
        plaintext = fernet.decrypt(enc_path.read_bytes())
        data = json.loads(plaintext.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_local_credentials(
    creds: dict[str, str], config_path: str | Path | None = None
) -> bool:
    key_path, enc_path = _local_store_paths(config_path)
    try:
        fernet = _get_or_create_fernet(key_path, create=True)
        if fernet is None:
            return False
        token = fernet.encrypt(json.dumps(creds).encode("utf-8"))
        _atomic_write_private(enc_path, token)
        return True
    except Exception:
        return False


def save_cert_password(cert_path: str, password: str) -> bool:
    """Store certificate password in system keyring, falling back to encrypted local store."""
    if not cert_path:
        return False
    norm = str(Path(cert_path).resolve())

    if not _keyring_disabled():
        try:
            import keyring

            keyring.set_password(KEYRING_SERVICE, norm, password)
            return True
        except Exception:
            pass

    creds = _load_local_credentials()
    creds[norm] = password
    return _save_local_credentials(creds)


def get_cert_password(cert_path: str) -> str | None:
    """Retrieve a stored certificate password from keyring or encrypted local fallback."""
    if not cert_path:
        return None
    norm = str(Path(cert_path).resolve())

    if not _keyring_disabled():
        try:
            import keyring

            pw = keyring.get_password(KEYRING_SERVICE, norm)
            if pw is not None:
                return pw
        except Exception:
            pass

    creds = _load_local_credentials()
    return creds.get(norm)


def delete_cert_password(cert_path: str) -> None:
    """Remove a stored certificate password from both keyring and encrypted local fallback."""
    if not cert_path:
        return
    norm = str(Path(cert_path).resolve())

    if not _keyring_disabled():
        try:
            import keyring

            keyring.delete_password(KEYRING_SERVICE, norm)
        except Exception:
            pass

    creds = _load_local_credentials()
    if norm in creds:
        del creds[norm]
        _save_local_credentials(creds)
