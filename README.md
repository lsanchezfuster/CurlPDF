<p align="center">
  <img src="docs/logo.png" alt="CurlPDF Logo" width="140"/>
</p>

<h1 align="center">CurlPDF</h1>

<p align="center">
  <strong>Clean, modern, open-source PDF viewer, annotator, form filler, and cryptographic digital signer for Linux &amp; Windows.</strong>
</p>

<p align="center">
  Built with Python, Qt 6 (PySide6), PyMuPDF, and pyHanko — fast startup, crisp rendering, and native PAdES PDF signatures with live adaptive vector stamps.
</p>

<p align="center">
  <strong><a href="https://github.com/lsanchezfuster/CurlPDF/raw/main/dist/curlpdf_0.1.1_all.deb">Download Linux (.deb)</a></strong>
  &nbsp;·&nbsp;
  <strong><a href="https://github.com/lsanchezfuster/CurlPDF/releases/latest">Download Windows Installer (.exe)</a></strong>
  &nbsp;·&nbsp;
  <a href="#quick-install">Install Guide</a>
</p>

---

## First View

### Light Mode
![CurlPDF Light Mode](docs/screenshot-light.png)

### Dark Mode
![CurlPDF Dark Mode](docs/screenshot-dark.png)

---

## Quick Install

### Linux (Debian / Ubuntu / Linux Mint)

The prebuilt `.deb` installer is included in this repository at [`dist/curlpdf_0.1.1_all.deb`](dist/curlpdf_0.1.1_all.deb) and attached to every GitHub Release.

- **Direct download:** [Download `curlpdf_0.1.1_all.deb`](https://github.com/lsanchezfuster/CurlPDF/raw/main/dist/curlpdf_0.1.1_all.deb)

Or download and install from the terminal:

```bash
wget https://github.com/lsanchezfuster/CurlPDF/raw/main/dist/curlpdf_0.1.1_all.deb
sudo apt install ./curlpdf_0.1.1_all.deb
```

Launch **CurlPDF** from your Applications menu or run `curlpdf`. Uninstall with `sudo apt remove curlpdf`.

> **Note:** On first install, the `.deb` creates an isolated Python virtual environment in `/opt/curlpdf/.venv` and installs the dependencies listed in `requirements.txt`.

### Windows (Installer `.exe`)

Download **`CurlPDF_Setup_0.1.1.exe`** from the [**Latest GitHub Release**](https://github.com/lsanchezfuster/CurlPDF/releases/latest) (built automatically by GitHub Actions on every version tag, e.g. `v0.1.1`), run the installer, and launch **CurlPDF** from the Start menu or Desktop shortcut.

---

## Features

- **Digital Signing & Verification**
  - Sign PDFs with **PKCS#12** (`.p12` / `.pfx`), **NSS browser/OS certificates** (`~/.pki/nssdb`, Firefox, Thunderbird), **PKCS#11 hardware tokens / smartcards** (DNIe, OpenSC, YubiKey), or Windows Certificate Store.
  - **Adaptive vector signature stamps** (Classic Adobe-style, Times, Calligraphic Ink Pen, Minimal Transparent, Official Seal, Modern Banner, Signature Focus, including bundled *Fleur De Leah* calligraphic flourishes) that automatically scale to fit any dragged box or prescribed signature field.
  - Optional handwritten PNG/JPG or drawn ink signature image, customizable accent colors, saved certificate profiles (with OS keyring / encrypted storage), and **RFC 3161 TSA timestamps**.
  - Built-in **Signatures** inspector panel to verify cryptographic validity and detect post-signature tampering.

- **Clean PDF Reader & Navigation**
  - Continuous multi-tab document viewer with smooth zooming (`35%`–`500%`), Fit-to-Width, Two-Page Facing view, Display Rotation, Reader Mode (`F11`), and Full-Screen Presentation Mode (`F5`).
  - **Pages** organizer panel (centered previews, drag-and-drop reorder, permanent page rotation, Extract, Merge, Delete).
  - **Contents / Bookmarks** outline (`Ctrl+F` search, click to jump cleanly to exact vertical destination height, add/rename/delete PDF bookmarks).

- **Form Filling, Markups & Threaded Comments**
  - Fill **AcroForm** text fields, checkboxes, radio buttons, and dropdowns directly on the page (`Tab` moves between fields).
  - Place free text overlays, checkmarks (`✓`), crosses (`✗`), shapes (rectangles, ellipses, arrows), freehand ink traces (with opacity control), and embedded images (`Ctrl+Z` / `Ctrl+Y` undo/redo).
  - Background-blended highlights (`Highlight`, `Underline`, `Strikeout`) with adjustable transparency and **threaded sticky-note / markup comments** (author tracking, read-only external protection, replies, and Resolved state).

- **Native CUPS Printing & Polished UI**
  - Linux CUPS `lp` print dialog with printer discovery, two-sided (`two-sided-long-edge` / `short-edge`) printing, grayscale mode, custom page ranges, copies, pages-per-sheet, and live `lp` command preview.
  - Scalable interface (`100%`–`165%`) with synchronized Light / Dark theme (including OS window frame variant on X11 & Windows).

---

## Run from Source

### Linux

```bash
git clone https://github.com/lsanchezfuster/CurlPDF.git
cd CurlPDF
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./run.sh
```

> **Optional system tools on Linux:** `libnss3-tools` (for NSS certificate stores), `opensc` (for PKCS#11 smartcards), `cups-client` (for native `lp` printing), and `x11-utils` (`xprop` for dark window titlebars).

### Windows

```powershell
git clone https://github.com/lsanchezfuster/CurlPDF.git
cd CurlPDF
py -m venv .venv-win
.\.venv-win\Scripts\pip install -r requirements.txt
.\run.ps1
```

---

## Packaging

Build the Debian `.deb` package (`dist/curlpdf_0.1.1_all.deb`):

```bash
./packaging/build_deb.sh
```

Build the Windows standalone bundle (`dist\CurlPDF\CurlPDF.exe`):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```

---

## License

- Application source code is licensed under the [MIT License](LICENSE).
- Bundled calligraphic font `pdf_signer/fonts_data/FleurDeLeah-Regular.ttf` is licensed under the **SIL Open Font License 1.1** (`pdf_signer/fonts_data/OFL-FleurDeLeah.txt`).
