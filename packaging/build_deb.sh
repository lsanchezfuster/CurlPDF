#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_NAME="curlpdf"
VERSION="0.1.1"
ARCH="all"
DIST_DIR="$ROOT_DIR/dist"
OUT_DEB="$DIST_DIR/${PKG_NAME}_${VERSION}_${ARCH}.deb"

STAGE_DIR="$(mktemp -d)"
trap 'rm -rf "$STAGE_DIR"' EXIT
chmod 0755 "$STAGE_DIR"

mkdir -p "$DIST_DIR"
mkdir -p "$STAGE_DIR/DEBIAN"
chmod 0755 "$STAGE_DIR/DEBIAN"
mkdir -p "$STAGE_DIR/opt/$PKG_NAME/assets/icons"
mkdir -p "$STAGE_DIR/usr/bin"
mkdir -p "$STAGE_DIR/usr/share/applications"
mkdir -p "$STAGE_DIR/usr/share/icons/hicolor/256x256/apps"
mkdir -p "$STAGE_DIR/usr/share/icons/hicolor/512x512/apps"

# Copy application source & assets (excluding __pycache__)
rsync -a --exclude='__pycache__' --exclude='*.pyc' \
  "$ROOT_DIR/pdf_signer" "$STAGE_DIR/opt/$PKG_NAME/"
cp "$ROOT_DIR/requirements.txt" "$STAGE_DIR/opt/$PKG_NAME/requirements.txt"
cp "$ROOT_DIR/assets/curlpdf.png" "$STAGE_DIR/opt/$PKG_NAME/assets/curlpdf.png"
cp "$ROOT_DIR/assets/pdf-signer.svg" "$STAGE_DIR/opt/$PKG_NAME/assets/pdf-signer.svg"
cp "$ROOT_DIR/assets/icons/"*.png "$STAGE_DIR/opt/$PKG_NAME/assets/icons/"

cat > "$STAGE_DIR/opt/$PKG_NAME/run.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
APP_DIR="/opt/$PKG_NAME"
export PYTHONPATH="\$APP_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec "\$APP_DIR/.venv/bin/python" -m pdf_signer "\$@"
EOF
chmod 0755 "$STAGE_DIR/opt/$PKG_NAME/run.sh"

ln -s "/opt/$PKG_NAME/run.sh" "$STAGE_DIR/usr/bin/$PKG_NAME"
cp "$ROOT_DIR/docs/logo.png" \
  "$STAGE_DIR/usr/share/icons/hicolor/256x256/apps/$PKG_NAME.png"
cp "$ROOT_DIR/assets/curlpdf.png" \
  "$STAGE_DIR/usr/share/icons/hicolor/512x512/apps/$PKG_NAME.png"

cat > "$STAGE_DIR/usr/share/applications/$PKG_NAME.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=CurlPDF
GenericName=PDF Viewer, Annotator & Digital Signer
Comment=Read, fill forms, annotate, print, and digitally sign PDF documents
Exec=/usr/bin/$PKG_NAME %F
Path=/opt/$PKG_NAME
Icon=$PKG_NAME
Terminal=false
Categories=Office;
MimeType=application/pdf;
StartupNotify=true
StartupWMClass=$PKG_NAME
EOF
chmod 0644 "$STAGE_DIR/usr/share/applications/$PKG_NAME.desktop"

cat > "$STAGE_DIR/DEBIAN/control" <<EOF
Package: $PKG_NAME
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: Linux PDF Signer Contributors <noreply@example.org>
Depends: python3 (>= 3.10), python3-venv, python3-pip, libnss3-tools, libxcb-cursor0, libxkbcommon-x11-0
Recommends: opensc-pkcs11
Description: Linux PDF digital signer with Adobe-style adaptive vector stamps
 Desktop application for signing PDFs with PKCS#12 (.p12/.pfx), NSS browser
 certificates, and PKCS#11 smartcards using PAdES signatures and live-preview
 adaptive vector stamps.
EOF
chmod 0644 "$STAGE_DIR/DEBIAN/control"

cat > "$STAGE_DIR/DEBIAN/postinst" <<EOF
#!/usr/bin/env bash
set -e
APP_DIR="/opt/$PKG_NAME"
if [ ! -d "\$APP_DIR/.venv" ]; then
    echo "Setting up Python virtual environment in \$APP_DIR/.venv..."
    python3 -m venv "\$APP_DIR/.venv"
    "\$APP_DIR/.venv/bin/pip" install --upgrade pip >/dev/null 2>&1 || true
    if ! "\$APP_DIR/.venv/bin/pip" install -r "\$APP_DIR/requirements.txt"; then
        echo "Warning: Could not install Python dependencies automatically (offline?)." >&2
        echo "Run: sudo \$APP_DIR/.venv/bin/pip install -r \$APP_DIR/requirements.txt" >&2
    fi
fi
update-desktop-database -q /usr/share/applications || true
gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
xdg-icon-resource forceupdate --theme hicolor >/dev/null 2>&1 || true
EOF
chmod 0755 "$STAGE_DIR/DEBIAN/postinst"

find "$STAGE_DIR" -type d -exec chmod 0755 {} +
dpkg-deb --build --root-owner-group "$STAGE_DIR" "$OUT_DEB"
echo "Built: $OUT_DEB"
