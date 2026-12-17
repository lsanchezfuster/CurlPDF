"""Built-in PDF digital signature inspector powered by pyHanko."""

from __future__ import annotations

import ssl
from dataclasses import dataclass
from pathlib import Path

from asn1crypto import x509 as asn1_x509
from cryptography import x509
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign.validation import validate_pdf_signature
from pyhanko.sign.validation.status import ModificationLevel, SignatureCoverageLevel
from pyhanko_certvalidator import ValidationContext

from .cert_utils import extract_cert_info_from_x509


@dataclass(frozen=True)
class SignatureInspection:
    """Human-readable validation summary for a single PDF signature field."""

    field_name: str
    signer_cn: str
    issuer_cn: str
    signing_time: str
    md_algorithm: str
    subfilter: str
    intact: bool
    valid_crypto: bool
    covers_whole_doc: bool
    modification_level: str
    status_label: str
    status_level: str  # "valid" | "warning" | "invalid"
    details: str
    ca_trusted: bool = False


_CACHED_SYSTEM_ROOTS: list[asn1_x509.Certificate] | None = None


def _load_system_trust_roots() -> list[asn1_x509.Certificate]:
    """Load OS CA trust roots via Python's SSL store (works on Linux, Windows, macOS)."""
    global _CACHED_SYSTEM_ROOTS
    if _CACHED_SYSTEM_ROOTS is not None:
        return _CACHED_SYSTEM_ROOTS
    roots: list[asn1_x509.Certificate] = []
    try:
        ctx = ssl.create_default_context()
        for der in ctx.get_ca_certs(binary_form=True):
            try:
                roots.append(asn1_x509.Certificate.load(der))
            except Exception:
                continue
    except Exception:
        pass
    _CACHED_SYSTEM_ROOTS = roots
    return roots


def _format_mod_level(level: object) -> str:
    if level == ModificationLevel.NONE:
        return "None (Unmodified)"
    if level == ModificationLevel.LTA_UPDATES:
        return "LTA / Timestamp Updates Only"
    if level == ModificationLevel.FORM_FILLING:
        return "Form Filling / Incremental Signatures"
    if level == ModificationLevel.ANNOTATIONS:
        return "Annotations Modified"
    if level == ModificationLevel.OTHER:
        return "Document Altered After Signing"
    return str(level) if level is not None else "Unknown"


def inspect_pdf_signatures(
    pdf_path: str,
    *,
    allow_fetching: bool = False,
    password: str = "",
) -> list[SignatureInspection]:
    """Inspect all embedded PDF signatures and return structured validation results."""
    path = Path(pdf_path)
    if not path.is_file():
        return []

    results: list[SignatureInspection] = []
    trust_roots = _load_system_trust_roots()
    vc = ValidationContext(
        trust_roots=trust_roots or None,
        allow_fetching=bool(allow_fetching),
    )

    with path.open("rb") as fh:
        reader = PdfFileReader(fh, strict=False)
        if getattr(reader, "security_handler", None) is not None and password:
            try:
                reader.decrypt(password)
            except Exception:
                pass
        sigs = reader.embedded_signatures
        if not sigs:
            return []

        for sig in sigs:
            field_name = str(sig.field_name or "Signature")
            signer_cn = "Unknown Signer"
            issuer_cn = "Unknown Issuer"
            try:
                if sig.signer_cert is not None:
                    cert = x509.load_der_x509_certificate(sig.signer_cert.dump())
                    info = extract_cert_info_from_x509(cert)
                    signer_cn = info.display_name
                    issuer_cn = info.issuer_cn or "Unknown Issuer"
            except Exception:
                pass

            subfilter = str(sig.sig_object.get("/SubFilter", "")) or "Unknown"

            try:
                status = validate_pdf_signature(sig, signer_validation_context=vc)
                intact = bool(status.intact)
                trusted = bool(getattr(status, "trusted", False))
                crypt_ok = intact and (
                    status.modification_level != ModificationLevel.OTHER
                )
                covers_all = status.coverage == SignatureCoverageLevel.ENTIRE_FILE
                mod_level = _format_mod_level(status.modification_level)

                dt = getattr(status, "signer_reported_dt", None)
                if dt is not None:
                    signing_time = dt.strftime("%Y-%m-%d %H:%M:%S %Z").strip()
                else:
                    raw_m = sig.sig_object.get("/M", "")
                    signing_time = str(raw_m) if raw_m else "Not specified"

                md_alg = str(getattr(sig, "md_algorithm", "") or "Unknown").upper()

                if not intact:
                    status_level = "invalid"
                    status_label = "Invalid (Document Tampered / Digest Mismatch)"
                elif status.modification_level == ModificationLevel.OTHER:
                    status_level = "invalid"
                    status_label = "Invalid (Disallowed Modifications After Signing)"
                elif not covers_all:
                    status_level = "warning"
                    status_label = "Intact (Signed Revision; Later Updates Exist)"
                elif trusted:
                    status_level = "valid"
                    status_label = "Valid & CA Trusted (Covers Entire PDF)"
                else:
                    status_level = "valid"
                    status_label = "Cryptographically Intact (Covers Entire PDF)"

                if trusted:
                    trust_note = (
                        "CA Trusted (Online Checked)"
                        if allow_fetching
                        else "CA Trusted (System Store)"
                    )
                else:
                    trust_note = (
                        "Untrusted / Self-Signed CA"
                        if trust_roots
                        else "CA Not Checked / Self-Signed Offline"
                    )
                details = (
                    f"Integrity: {'OK' if intact else 'FAILED'} | "
                    f"Trust: {trust_note} | "
                    f"Changes: {mod_level}"
                )
            except Exception as exc:
                intact = False
                trusted = False
                crypt_ok = False
                covers_all = False
                mod_level = "Error"
                signing_time = "Unknown"
                md_alg = "Unknown"
                status_level = "invalid"
                status_label = "Validation Error"
                details = str(exc)

            results.append(
                SignatureInspection(
                    field_name=field_name,
                    signer_cn=signer_cn,
                    issuer_cn=issuer_cn,
                    signing_time=signing_time,
                    md_algorithm=md_alg,
                    subfilter=subfilter,
                    intact=intact,
                    valid_crypto=crypt_ok,
                    covers_whole_doc=covers_all,
                    modification_level=mod_level,
                    status_label=status_label,
                    status_level=status_level,
                    details=details,
                    ca_trusted=trusted,
                )
            )

    return results
