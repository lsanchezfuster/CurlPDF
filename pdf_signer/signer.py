"""PDF digital signing engine powered by pyHanko and PyMuPDF."""

from __future__ import annotations

import tempfile
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path

import pymupdf
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign import fields, signers, timestamps
from pyhanko.stamp import StaticStampStyle
from pyhanko_certvalidator import ValidationContext

from .stamp import StampConfig, generate_stamp_pdf

TSA_PRESETS: dict[str, tuple[str, str]] = {
    "none": ("None (Local Clock)", ""),
    "digicert": ("DigiCert TSA", "http://timestamp.digicert.com"),
    "sectigo": ("Sectigo TSA", "http://timestamp.sectigo.com"),
    "freetsa": ("FreeTSA", "https://freetsa.org/tsr"),
    "custom": ("Custom URL...", ""),
}


def resolve_tsa_url(tsa_preset: str, custom_url: str = "") -> str:
    """Resolve the effective TSA URL from a preset key and optional custom URL."""
    if tsa_preset == "custom":
        return custom_url.strip()
    if tsa_preset in TSA_PRESETS:
        return TSA_PRESETS[tsa_preset][1]
    return custom_url.strip()


def visual_rect_to_pdf_box(
    page: pymupdf.Page,
    vis_rect: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Convert a visual (top-left, rotated) rect in points to PDF user-space (llx, lly, urx, ury).

    Handles page /Rotate (0, 90, 180, 270) and non-zero CropBox offsets.
    """
    x0, y0, x1, y1 = vis_rect
    rect = pymupdf.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    # Map visual page coordinates -> unrotated cropbox-relative top-left coords.
    derot = rect * page.derotation_matrix
    crop = page.cropbox
    mb = page.mediabox

    # Shift by cropbox offset into unrotated mediabox top-left coords.
    ux0 = derot.x0 + crop.x0
    uy0 = derot.y0 + crop.y0
    ux1 = derot.x1 + crop.x0
    uy1 = derot.y1 + crop.y0

    # Flip Y from PyMuPDF top-left origin to PDF bottom-left user space.
    y_sum = mb.y0 + mb.y1
    llx = min(ux0, ux1)
    urx = max(ux0, ux1)
    lly = y_sum - max(uy0, uy1)
    ury = y_sum - min(uy0, uy1)

    return (round(llx, 2), round(lly, 2), round(urx, 2), round(ury, 2))


def _next_signature_field_name(reader: PdfFileReader) -> str:
    """Return a unique signature field name not yet present in the PDF."""
    existing: set[str] = set()
    try:
        for item in fields.enumerate_sig_fields(reader):
            if item and item[0]:
                existing.add(str(item[0]))
    except Exception:
        pass

    idx = 1
    while f"Signature_{idx}" in existing:
        idx += 1
    return f"Signature_{idx}"


def _has_empty_sig_field(reader: PdfFileReader, field_name: str) -> bool:
    """Return True if field_name exists in reader as an unsigned signature field."""
    try:
        for name, sig_obj, _ref in fields.enumerate_sig_fields(reader):
            if name and str(name) == field_name:
                return sig_obj is None
    except Exception:
        pass
    return False


def sign_pdf(
    input_pdf_path: str,
    output_pdf_path: str,
    p12_path: str | None = None,
    password: str = "",
    page_index: int = 0,
    vis_rect: tuple[float, float, float, float] = (72.0, 650.0, 312.0, 725.0),
    stamp_config: StampConfig | None = None,
    tsa_url: str = "",
    *,
    p12_bytes: bytes | None = None,
    pkcs11_module: str | None = None,
    pkcs11_pin: str = "",
    pkcs11_token_label: str | None = None,
    windows_cert_thumbprint: str | None = None,
    embed_ltv: bool = False,
    existing_field_name: str | None = None,
    pdf_password: str = "",
) -> str:
    """Sign a PDF incrementally using PKCS#12, PKCS#11 smartcard, or Windows Certificate Store.

    Uses closed files inside a TemporaryDirectory so Windows file-locking never fails.

    Returns:
        The signature field name created in the signed PDF.
    """
    in_path = Path(input_pdf_path)
    out_path = Path(output_pdf_path)
    if not in_path.is_file():
        raise FileNotFoundError(f"Input PDF not found: {input_pdf_path}")
    if stamp_config is None:
        raise ValueError("stamp_config is required.")

    # Compute exact PDF box and visual stamp dimensions via PyMuPDF.
    with pymupdf.open(str(in_path)) as doc:
        if doc.needs_pass:
            if not pdf_password or not doc.authenticate(pdf_password):
                raise ValueError("Input PDF is encrypted and requires a valid password.")
        if page_index < 0 or page_index >= len(doc):
            raise ValueError(f"Page index {page_index} out of range (0..{len(doc) - 1}).")
        page = doc[page_index]
        page_rot = int(page.rotation) % 360
        pdf_box = visual_rect_to_pdf_box(page, vis_rect)

    vis_w = abs(vis_rect[2] - vis_rect[0])
    vis_h = abs(vis_rect[3] - vis_rect[1])
    stamp_bytes = generate_stamp_pdf(vis_w, vis_h, stamp_config)
    if page_rot != 0:
        box_w = max(1.0, pdf_box[2] - pdf_box[0])
        box_h = max(1.0, pdf_box[3] - pdf_box[1])
        with pymupdf.open(stream=stamp_bytes, filetype="pdf") as stamp_doc:
            with pymupdf.open() as rot_doc:
                out_page = rot_doc.new_page(width=box_w, height=box_h)
                out_page.show_pdf_page(
                    out_page.rect,
                    stamp_doc,
                    0,
                    rotate=page_rot,
                )
                stamp_bytes = rot_doc.tobytes(deflate=True)

    clean_tsa = tsa_url.strip()
    timestamper = timestamps.HTTPTimeStamper(clean_tsa) if clean_tsa else None
    use_ltv = bool(embed_ltv and clean_tsa)
    val_ctx = ValidationContext(allow_fetching=True) if use_ltv else None

    with tempfile.TemporaryDirectory(prefix="pdf-sign-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        stamp_file = tmp_root / "stamp.pdf"
        stamp_file.write_bytes(stamp_bytes)

        session_ctx = nullcontext(None)
        if pkcs11_module:
            from pyhanko.config.pkcs11 import TokenCriteria
            from pyhanko.sign.pkcs11 import open_pkcs11_session

            criteria = (
                TokenCriteria(label=pkcs11_token_label) if pkcs11_token_label else None
            )
            session_ctx = open_pkcs11_session(
                lib_location=pkcs11_module,
                token_criteria=criteria,
                user_pin=pkcs11_pin or None,
            )
        elif windows_cert_thumbprint:
            pass
        elif p12_bytes is not None:
            p12_file = tmp_root / "ephemeral.p12"
            p12_file.write_bytes(p12_bytes)
            p12_path = str(p12_file)
        elif not p12_path:
            raise ValueError(
                "Provide a PKCS#12 file/bytes, PKCS#11 module, or Windows certificate."
            )

        with session_ctx as pkcs11_session:
            if pkcs11_module:
                from pyhanko.sign.pkcs11 import PKCS11Signer

                cms_signer: signers.Signer = PKCS11Signer(
                    pkcs11_session=pkcs11_session
                )
            elif windows_cert_thumbprint:
                from .cert_sources import create_windows_store_signer

                cms_signer = create_windows_store_signer(windows_cert_thumbprint)
            else:
                passphrase = password.encode("utf-8") if password else None
                loaded = signers.SimpleSigner.load_pkcs12(
                    pfx_file=p12_path,
                    passphrase=passphrase,
                )
                if loaded is None:
                    raise ValueError("Failed to load PKCS#12 signer.")
                cms_signer = loaded

            stamp_style = StaticStampStyle.from_pdf_file(
                str(stamp_file),
                border_width=0,
            )

            # Read source bytes first so input and output can safely be the same file.
            pdf_bytes = in_path.read_bytes()
            in_buf = BytesIO(pdf_bytes)
            reader = PdfFileReader(in_buf, strict=False)
            if getattr(reader, "security_handler", None) is not None and pdf_password:
                reader.decrypt(pdf_password)
            use_existing = bool(
                existing_field_name and _has_empty_sig_field(reader, existing_field_name)
            )
            if use_existing:
                field_name = str(existing_field_name)
                field_spec = None
            else:
                field_name = _next_signature_field_name(reader)
                field_spec = fields.SigFieldSpec(
                    sig_field_name=field_name,
                    on_page=page_index,
                    box=pdf_box,
                )

            in_buf.seek(0)
            writer = IncrementalPdfFileWriter(in_buf, strict=False)
            if getattr(writer, "security_handler", None) is not None and pdf_password:
                writer.encrypt(pdf_password)

            sig_meta = signers.PdfSignatureMetadata(
                field_name=field_name,
                md_algorithm="sha256",
                reason=stamp_config.reason.strip() or None,
                location=stamp_config.location.strip() or None,
                name=stamp_config.signer_name.strip() or None,
                subfilter=fields.SigSeedSubFilter.PADES,
                embed_validation_info=use_ltv,
                use_pades_lta=use_ltv,
                validation_context=val_ctx,
            )

            pdf_signer = signers.PdfSigner(
                signature_meta=sig_meta,
                signer=cms_signer,
                timestamper=timestamper,
                stamp_style=stamp_style,
                new_field_spec=field_spec,
            )

            out_buf = BytesIO()
            pdf_signer.sign_pdf(
                writer,
                existing_fields_only=use_existing,
                output=out_buf,
            )
            out_path.write_bytes(out_buf.getvalue())

    return field_name
