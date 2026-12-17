"""Utilities for loading and inspecting X.509 and PKCS#12 certificates."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.serialization.pkcs12 import (
    load_key_and_certificates,
)
from cryptography.x509.oid import NameOID


@dataclass(frozen=True)
class CertificateInfo:
    """Human-readable metadata extracted from a signing certificate."""

    common_name: str
    organization: str
    serial_number: str
    issuer_cn: str
    not_before: datetime
    not_after: datetime
    subject_dn: str
    p12_path: str
    source_type: str = "p12"  # "p12" | "nss" | "pkcs11"
    source_label: str = ""

    @property
    def display_name(self) -> str:
        """Best human-readable signer name for the visual stamp."""
        if self.common_name:
            return self.common_name
        if self.organization:
            return self.organization
        return self.subject_dn or self.source_label or Path(self.p12_path).name


def _get_attr(name: x509.Name, oid: x509.ObjectIdentifier) -> str:
    attrs = name.get_attributes_for_oid(oid)
    if not attrs:
        return ""
    return str(attrs[0].value).strip()


def extract_cert_info_from_x509(
    cert: x509.Certificate,
    p12_path: str = "",
    source_type: str = "p12",
    source_label: str = "",
) -> CertificateInfo:
    """Build a CertificateInfo dataclass from a cryptography X.509 certificate."""
    subject = cert.subject
    issuer = cert.issuer

    common_name = _get_attr(subject, NameOID.COMMON_NAME)
    if not common_name:
        given = _get_attr(subject, NameOID.GIVEN_NAME)
        surname = _get_attr(subject, NameOID.SURNAME)
        common_name = " ".join(part for part in (given, surname) if part)

    organization = _get_attr(subject, NameOID.ORGANIZATION_NAME)
    serial_number = _get_attr(subject, NameOID.SERIAL_NUMBER)
    issuer_cn = _get_attr(issuer, NameOID.COMMON_NAME) or _get_attr(
        issuer, NameOID.ORGANIZATION_NAME
    )

    not_before = getattr(cert, "not_valid_before_utc", None) or cert.not_valid_before
    not_after = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after

    return CertificateInfo(
        common_name=common_name,
        organization=organization,
        serial_number=serial_number,
        issuer_cn=issuer_cn,
        not_before=not_before,
        not_after=not_after,
        subject_dn=subject.rfc4514_string(),
        p12_path=p12_path,
        source_type=source_type,
        source_label=source_label,
    )


def load_certificate_info_from_bytes(
    raw_bytes: bytes,
    password: str,
    p12_path: str = "",
    source_type: str = "p12",
    source_label: str = "",
) -> CertificateInfo:
    """Validate PKCS#12 bytes with password and extract CertificateInfo."""
    passphrase_bytes = password.encode("utf-8") if password else None

    try:
        private_key, cert, _additional = load_key_and_certificates(
            raw_bytes, passphrase_bytes
        )
    except ValueError as exc:
        raise ValueError(
            "Could not open certificate. Check that the password is correct "
            "and the file is a valid PKCS#12 (.p12/.pfx) bundle."
        ) from exc
    except Exception as exc:
        raise ValueError(f"Failed to read certificate: {exc}") from exc

    if private_key is None or cert is None:
        raise ValueError(
            "The PKCS#12 bundle does not contain both a private key and a certificate."
        )

    return extract_cert_info_from_x509(
        cert,
        p12_path=p12_path,
        source_type=source_type,
        source_label=source_label,
    )


def load_certificate_info(p12_path: str, password: str) -> CertificateInfo:
    """Load a PKCS#12 file, validate the password, and extract signer metadata."""
    path = Path(p12_path)
    if not path.is_file():
        raise ValueError(f"Certificate file not found: {p12_path}")

    return load_certificate_info_from_bytes(
        path.read_bytes(),
        password=password,
        p12_path=str(path),
        source_type="p12",
        source_label=path.name,
    )
