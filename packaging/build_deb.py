#!/usr/bin/env python3
"""Cross-platform Debian (.deb) package builder for Linux PDF Signer.

Produces a standard dpkg-compatible .deb archive (ar + debian-binary +
control.tar.xz + data.tar.xz) with root:root ownership, exact POSIX
permissions, and LF line endings — works identically on Linux and Windows.
"""

from __future__ import annotations

import io
import tarfile
import time
from pathlib import Path

PKG_NAME = "curlpdf"
VERSION = "0.1.1"
ARCH = "all"


def _ar_entry(name: str, data: bytes, mtime: int) -> bytes:
    """Format a single Unix ar archive member (GNU/Debian format)."""
    hdr = (
        f"{name:<16}"
        f"{mtime:<12d}"
        f"{0:<6d}"
        f"{0:<6d}"
        f"{'100644':<8}"
        f"{len(data):<10d}"
        "`\n"
    ).encode("ascii")
    assert len(hdr) == 60
    pad = b"\n" if (len(data) % 2 == 1) else b""
    return hdr + data + pad


def _add_dir(tf: tarfile.TarFile, arcname: str, mtime: int, mode: int = 0o755) -> None:
    ti = tarfile.TarInfo(name=arcname)
    ti.type = tarfile.DIRTYPE
    ti.mode = mode
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    ti.mtime = mtime
    tf.addfile(ti)


def _add_bytes(
    tf: tarfile.TarFile, arcname: str, data: bytes, mtime: int, mode: int = 0o644
) -> None:
    ti = tarfile.TarInfo(name=arcname)
    ti.type = tarfile.REGTYPE
    ti.size = len(data)
    ti.mode = mode
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    ti.mtime = mtime
    tf.addfile(ti, io.BytesIO(data))


def _add_symlink(tf: tarfile.TarFile, arcname: str, target: str, mtime: int) -> None:
    ti = tarfile.TarInfo(name=arcname)
    ti.type = tarfile.SYMTYPE
    ti.linkname = target
    ti.mode = 0o777
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    ti.mtime = mtime
    tf.addfile(ti)


def build_deb() -> Path:
    root_dir = Path(__file__).resolve().parent.parent
    dist_dir = root_dir / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    out_deb = dist_dir / f"{PKG_NAME}_{VERSION}_{ARCH}.deb"
    now = int(time.time())

    # 1. Build data.tar.xz
    data_buf = io.BytesIO()
    with tarfile.open(fileobj=data_buf, mode="w:xz", format=tarfile.GNU_FORMAT) as dtf:
        for d in (
            "./",
            "./opt/",
            f"./opt/{PKG_NAME}/",
            f"./opt/{PKG_NAME}/assets/",
            f"./opt/{PKG_NAME}/assets/icons/",
            f"./opt/{PKG_NAME}/pdf_signer/",
            "./usr/",
            "./usr/bin/",
            "./usr/share/",
            "./usr/share/applications/",
            "./usr/share/icons/",
            "./usr/share/icons/hicolor/",
            "./usr/share/icons/hicolor/256x256/",
            "./usr/share/icons/hicolor/256x256/apps/",
            "./usr/share/icons/hicolor/512x512/",
            "./usr/share/icons/hicolor/512x512/apps/",
        ):
            _add_dir(dtf, d, now, mode=0o755)

        pkg_src = root_dir / "pdf_signer"
        for py_file in sorted(pkg_src.glob("*.py")):
            raw = py_file.read_bytes().replace(b"\r\n", b"\n")
            _add_bytes(dtf, f"./opt/{PKG_NAME}/pdf_signer/{py_file.name}", raw, now, mode=0o644)

        req_bytes = (root_dir / "requirements.txt").read_bytes().replace(b"\r\n", b"\n")
        _add_bytes(dtf, f"./opt/{PKG_NAME}/requirements.txt", req_bytes, now, mode=0o644)

        svg_bytes = (root_dir / "assets" / "pdf-signer.svg").read_bytes()
        png512_bytes = (root_dir / "assets" / "curlpdf.png").read_bytes()
        png256_bytes = (root_dir / "docs" / "logo.png").read_bytes()
        _add_bytes(dtf, f"./opt/{PKG_NAME}/assets/pdf-signer.svg", svg_bytes, now, mode=0o644)
        _add_bytes(dtf, f"./opt/{PKG_NAME}/assets/curlpdf.png", png512_bytes, now, mode=0o644)
        for ico_png in sorted((root_dir / "assets" / "icons").glob("*.png")):
            _add_bytes(
                dtf,
                f"./opt/{PKG_NAME}/assets/icons/{ico_png.name}",
                ico_png.read_bytes(),
                now,
                mode=0o644,
            )
        _add_bytes(
            dtf,
            f"./usr/share/icons/hicolor/256x256/apps/{PKG_NAME}.png",
            png256_bytes,
            now,
            mode=0o644,
        )
        _add_bytes(
            dtf,
            f"./usr/share/icons/hicolor/512x512/apps/{PKG_NAME}.png",
            png512_bytes,
            now,
            mode=0o644,
        )

        run_sh = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            f'APP_DIR="/opt/{PKG_NAME}"\n'
            'export PYTHONPATH="$APP_DIR${PYTHONPATH:+:$PYTHONPATH}"\n'
            'exec "$APP_DIR/.venv/bin/python" -m pdf_signer "$@"\n'
        ).encode("utf-8")
        _add_bytes(dtf, f"./opt/{PKG_NAME}/run.sh", run_sh, now, mode=0o755)
        _add_symlink(dtf, f"./usr/bin/{PKG_NAME}", f"/opt/{PKG_NAME}/run.sh", now)

        desktop = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Version=1.0\n"
            "Name=CurlPDF\n"
            "GenericName=PDF Digital Signer\n"
            "Comment=Sign, view, organize, and annotate PDF documents with official certificates\n"
            f"Exec=/usr/bin/{PKG_NAME} %F\n"
            f"Path=/opt/{PKG_NAME}\n"
            f"Icon={PKG_NAME}\n"
            "Terminal=false\n"
            "Categories=Office;\n"
            "MimeType=application/pdf;\n"
            "StartupNotify=true\n"
            f"StartupWMClass={PKG_NAME}\n"
        ).encode("utf-8")
        _add_bytes(
            dtf,
            f"./usr/share/applications/{PKG_NAME}.desktop",
            desktop,
            now,
            mode=0o644,
        )

    data_xz = data_buf.getvalue()

    # 2. Build control.tar.xz
    control_txt = (
        f"Package: {PKG_NAME}\n"
        f"Version: {VERSION}\n"
        "Section: utils\n"
        "Priority: optional\n"
        f"Architecture: {ARCH}\n"
        "Maintainer: Linux PDF Signer Contributors <noreply@example.org>\n"
        "Depends: python3 (>= 3.10), python3-venv, python3-pip, libnss3-tools, libxcb-cursor0, libxkbcommon-x11-0\n"
        "Recommends: opensc-pkcs11\n"
        "Description: Linux PDF digital signer, viewer, and editor with adaptive vector stamps\n"
        " Desktop application for signing PDFs with PKCS#12 (.p12/.pfx), NSS browser\n"
        " certificates, and PKCS#11 smartcards using PAdES signatures and live-preview\n"
        " adaptive vector stamps, plus page organization, annotations, ink, and images.\n"
    ).encode("utf-8")

    postinst_txt = (
        "#!/usr/bin/env bash\n"
        "set -e\n"
        f'APP_DIR="/opt/{PKG_NAME}"\n'
        'if [ ! -d "$APP_DIR/.venv" ]; then\n'
        '    echo "Setting up Python virtual environment in $APP_DIR/.venv..."\n'
        '    python3 -m venv "$APP_DIR/.venv"\n'
        '    "$APP_DIR/.venv/bin/pip" install --upgrade pip >/dev/null 2>&1 || true\n'
        '    if ! "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"; then\n'
        '        echo "Warning: Could not install Python dependencies automatically (offline?)." >&2\n'
        '        echo "Run: sudo $APP_DIR/.venv/bin/pip install -r $APP_DIR/requirements.txt" >&2\n'
        "    fi\n"
        "fi\n"
        "update-desktop-database -q /usr/share/applications || true\n"
    ).encode("utf-8")

    ctrl_buf = io.BytesIO()
    with tarfile.open(fileobj=ctrl_buf, mode="w:xz", format=tarfile.GNU_FORMAT) as ctf:
        _add_dir(ctf, "./", now, mode=0o755)
        _add_bytes(ctf, "./control", control_txt, now, mode=0o644)
        _add_bytes(ctf, "./postinst", postinst_txt, now, mode=0o755)
    ctrl_xz = ctrl_buf.getvalue()

    # 3. Assemble ar archive
    deb_bytes = (
        b"!<arch>\n"
        + _ar_entry("debian-binary", b"2.0\n", now)
        + _ar_entry("control.tar.xz", ctrl_xz, now)
        + _ar_entry("data.tar.xz", data_xz, now)
    )
    out_deb.write_bytes(deb_bytes)
    print(f"Built: {out_deb} ({len(deb_bytes):,} bytes)")
    return out_deb


if __name__ == "__main__":
    build_deb()
