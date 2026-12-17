"""Certificate discovery for Linux NSS, Windows Certificate Store (CNG/CAPI), and PKCS#11."""

from __future__ import annotations

import ctypes
import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509

from .cert_utils import (
    CertificateInfo,
    extract_cert_info_from_x509,
    load_certificate_info_from_bytes,
)

IS_WINDOWS = sys.platform.startswith("win")

_LINUX_PKCS11_MODULE_CANDIDATES = (
    "/usr/lib/x86_64-linux-gnu/opensc-pkcs11.so",
    "/usr/lib/opensc-pkcs11.so",
    "/usr/lib64/opensc-pkcs11.so",
    "/usr/lib/x86_64-linux-gnu/libpkcs11-dnie.so",
    "/usr/lib/libpkcs11-dnie.so",
    "/usr/lib/x86_64-linux-gnu/onepin-opensc-pkcs11.so",
)


def _windows_pkcs11_candidates() -> tuple[str, ...]:
    sysroot = Path(os.environ.get("SystemRoot") or r"C:\Windows")
    pf = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
    pf86 = Path(os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)")
    return (
        str(sysroot / "System32" / "opensc-pkcs11.dll"),
        str(sysroot / "System32" / "onepin-opensc-pkcs11.dll"),
        str(sysroot / "System32" / "UsrPkcs11.dll"),
        str(sysroot / "System32" / "dnie-pkcs11.dll"),
        str(pf / "OpenSC Project" / "OpenSC" / "pkcs11" / "opensc-pkcs11.dll"),
        str(pf / "OpenSC Project" / "OpenSC" / "pkcs11" / "onepin-opensc-pkcs11.dll"),
        str(pf86 / "OpenSC Project" / "OpenSC" / "pkcs11" / "opensc-pkcs11.dll"),
        str(pf / "FNMT" / "DNIe" / "UsrPkcs11.dll"),
        str(pf86 / "FNMT" / "DNIe" / "UsrPkcs11.dll"),
    )


def find_nss_databases() -> list[tuple[str, str]]:
    """Return discovered NSS certificate databases as (label, directory_path)."""
    dbs: list[tuple[str, str]] = []
    home = Path.home()

    sys_nss = home / ".pki" / "nssdb"
    if (sys_nss / "cert9.db").is_file() or (sys_nss / "cert8.db").is_file():
        dbs.append(("System / Chrome (~/.pki/nssdb)", str(sys_nss)))

    ff_roots = [home / ".mozilla" / "firefox"]
    if IS_WINDOWS:
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            ff_roots.append(Path(appdata) / "Mozilla" / "Firefox" / "Profiles")
    for ff_root in ff_roots:
        if ff_root.is_dir():
            for prof in sorted(ff_root.iterdir()):
                if prof.is_dir() and (
                    (prof / "cert9.db").is_file() or (prof / "cert8.db").is_file()
                ):
                    dbs.append((f"Firefox ({prof.name})", str(prof)))

    return dbs


def list_nss_personal_certs(nss_dir: str) -> list[str]:
    """List personal certificate nicknames (with private keys) inside an NSS DB."""
    if not shutil.which("certutil"):
        raise RuntimeError(
            "'certutil' (libnss3-tools) is not installed. "
            "Install it with: sudo apt install libnss3-tools"
        )

    proc = subprocess.run(
        ["certutil", "-L", "-d", f"sql:{nss_dir}"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        raise ValueError(f"Failed to list NSS certificates: {err}")

    nicknames: list[str] = []
    for raw_line in proc.stdout.splitlines():
        line = raw_line.rstrip()
        if not line or line.startswith("Certificate Nickname") or set(line.strip()) <= {"-"}:
            continue
        parts = line.rsplit(None, 1)
        if len(parts) != 2:
            continue
        nickname, trust = parts[0].strip(), parts[1].strip()
        if nickname and "u" in trust:
            nicknames.append(nickname)
    return nicknames


def export_nss_cert_to_p12_bytes(
    nss_dir: str,
    nickname: str,
    db_password: str = "",
) -> tuple[bytes, str]:
    """Export a personal certificate + key from an NSS DB into ephemeral PKCS#12 bytes."""
    if not shutil.which("pk12util"):
        raise RuntimeError(
            "'pk12util' (libnss3-tools) is not installed. "
            "Install it with: sudo apt install libnss3-tools"
        )

    ephemeral_pw = secrets.token_urlsafe(24)

    with tempfile.TemporaryDirectory(prefix="nss-p12-") as tmp_dir:
        try:
            os.chmod(tmp_dir, 0o700)
        except OSError:
            pass

        tmp_path = Path(tmp_dir)
        out_p12 = tmp_path / "export.p12"
        p12_pw_file = tmp_path / "p12.pw"
        db_pw_file = tmp_path / "db.pw"

        p12_pw_file.write_text(ephemeral_pw + "\n", encoding="utf-8")
        db_pw_file.write_text(
            f"{db_password}\n" if db_password else "\n", encoding="utf-8"
        )
        for p in (p12_pw_file, db_pw_file):
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass

        cmd = [
            "pk12util",
            "-o",
            str(out_p12),
            "-n",
            nickname,
            "-d",
            f"sql:{nss_dir}",
            "-w",
            str(p12_pw_file),
            "-k",
            str(db_pw_file),
        ]
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not out_p12.is_file():
            err = (proc.stderr or proc.stdout).strip()
            raise ValueError(
                f"Could not export '{nickname}' from NSS database: {err or 'pk12util failed'}"
            )

        return out_p12.read_bytes(), ephemeral_pw


def load_nss_certificate(
    nss_dir: str,
    nickname: str,
    db_password: str = "",
) -> tuple[CertificateInfo, bytes, str]:
    """Export and inspect a personal certificate from NSS; returns (info, p12_bytes, pw)."""
    p12_bytes, ephem_pw = export_nss_cert_to_p12_bytes(
        nss_dir=nss_dir,
        nickname=nickname,
        db_password=db_password,
    )
    info = load_certificate_info_from_bytes(
        p12_bytes,
        password=ephem_pw,
        p12_path="",
        source_type="nss",
        source_label=f"NSS: {nickname}",
    )
    return info, p12_bytes, ephem_pw


def find_pkcs11_modules() -> list[str]:
    """Return existing PKCS#11 shared library paths on the system."""
    candidates = (
        _windows_pkcs11_candidates() if IS_WINDOWS else _LINUX_PKCS11_MODULE_CANDIDATES
    )
    found: list[str] = []
    for candidate in candidates:
        if Path(candidate).is_file() and candidate not in found:
            found.append(candidate)
    return found


def list_pkcs11_tokens(module_path: str) -> list[str]:
    """List available PKCS#11 token labels for the given module library."""
    if not Path(module_path).is_file():
        raise ValueError(f"PKCS#11 module not found: {module_path}")
    try:
        import pkcs11
    except ImportError as exc:
        raise RuntimeError(
            "python-pkcs11 is not installed. Install it to use smartcards."
        ) from exc

    lib = pkcs11.lib(module_path)
    labels: list[str] = []
    for tok in lib.get_tokens():
        label = (getattr(tok, "label", "") or "").strip()
        if label:
            labels.append(label)
    return labels


def load_pkcs11_cert_info(
    module_path: str,
    pin: str,
    token_label: str | None = None,
) -> CertificateInfo:
    """Open a PKCS#11 session briefly to verify PIN and read the signing certificate."""
    if not Path(module_path).is_file():
        raise ValueError(f"PKCS#11 module not found: {module_path}")

    from pyhanko.config.pkcs11 import TokenCriteria
    from pyhanko.sign.pkcs11 import PKCS11Signer, open_pkcs11_session

    criteria = TokenCriteria(label=token_label) if token_label else None
    try:
        with open_pkcs11_session(
            lib_location=module_path,
            token_criteria=criteria,
            user_pin=pin or None,
        ) as session:
            signer = PKCS11Signer(pkcs11_session=session)
            asn1_cert = signer.signing_cert
            if asn1_cert is None:
                raise ValueError("No signing certificate found on the PKCS#11 token.")
            cert_der = asn1_cert.dump()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"PKCS#11 token error: {exc}") from exc

    cert = x509.load_der_x509_certificate(cert_der)
    label = token_label or Path(module_path).name
    return extract_cert_info_from_x509(
        cert,
        p12_path="",
        source_type="pkcs11",
        source_label=f"PKCS#11: {label}",
    )


# ---------------------------------------------------------------- Windows Certificate Store
@dataclass(frozen=True)
class WindowsStoreCertEntry:
    """Summary of a personal signing certificate in Windows CurrentUser\\My store."""

    thumbprint: str
    label: str
    info: CertificateInfo
    cert_der: bytes


if IS_WINDOWS:
    from ctypes import POINTER, Structure, byref, c_char_p, c_ubyte, c_uint32, c_void_p, c_wchar_p, cast, create_string_buffer

    _CERT_KEY_PROV_INFO_PROP_ID = 2
    _CERT_NCRYPT_KEY_HANDLE_PROP_ID = 78
    _CERT_FIND_SHA1_HASH = 0x00010000
    _X509_ASN_ENCODING = 0x00000001
    _PKCS_7_ASN_ENCODING = 0x00010000
    _CRYPT_ACQUIRE_PREFER_NCRYPT_KEY_FLAG = 0x00020000
    _CERT_NCRYPT_KEY_SPEC = 0xFFFFFFFF
    _BCRYPT_PAD_PKCS1 = 0x00000002
    _HP_HASHVAL = 0x0002
    _CALG_SHA_256 = 0x0000800C
    _CALG_SHA_384 = 0x0000800D
    _CALG_SHA_512 = 0x0000800E

    class _CRYPTOAPI_BLOB(Structure):
        _fields_ = [("cbData", c_uint32), ("pbData", POINTER(c_ubyte))]

    class _CERT_CONTEXT(Structure):
        _fields_ = [
            ("dwCertEncodingType", c_uint32),
            ("pbCertEncoded", POINTER(c_ubyte)),
            ("cbCertEncoded", c_uint32),
            ("pCertInfo", c_void_p),
            ("hCertStore", c_void_p),
        ]

    class _BCRYPT_PKCS1_PADDING_INFO(Structure):
        _fields_ = [("pszAlgId", c_wchar_p)]

    _crypt32 = ctypes.WinDLL("crypt32.dll", use_last_error=True)
    _ncrypt = ctypes.WinDLL("ncrypt.dll", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32.dll", use_last_error=True)

    _crypt32.CertOpenSystemStoreW.argtypes = [c_void_p, c_wchar_p]
    _crypt32.CertOpenSystemStoreW.restype = c_void_p

    _crypt32.CertCloseStore.argtypes = [c_void_p, c_uint32]
    _crypt32.CertCloseStore.restype = ctypes.c_int

    _crypt32.CertEnumCertificatesInStore.argtypes = [c_void_p, POINTER(_CERT_CONTEXT)]
    _crypt32.CertEnumCertificatesInStore.restype = POINTER(_CERT_CONTEXT)

    _crypt32.CertFreeCertificateContext.argtypes = [POINTER(_CERT_CONTEXT)]
    _crypt32.CertFreeCertificateContext.restype = ctypes.c_int

    _crypt32.CertGetCertificateContextProperty.argtypes = [
        POINTER(_CERT_CONTEXT),
        c_uint32,
        c_void_p,
        POINTER(c_uint32),
    ]
    _crypt32.CertGetCertificateContextProperty.restype = ctypes.c_int

    _crypt32.CertFindCertificateInStore.argtypes = [
        c_void_p,
        c_uint32,
        c_uint32,
        c_uint32,
        c_void_p,
        POINTER(_CERT_CONTEXT),
    ]
    _crypt32.CertFindCertificateInStore.restype = POINTER(_CERT_CONTEXT)

    _crypt32.CryptAcquireCertificatePrivateKey.argtypes = [
        POINTER(_CERT_CONTEXT),
        c_uint32,
        c_void_p,
        POINTER(c_void_p),
        POINTER(c_uint32),
        POINTER(ctypes.c_int),
    ]
    _crypt32.CryptAcquireCertificatePrivateKey.restype = ctypes.c_int

    _ncrypt.NCryptSignHash.argtypes = [
        c_void_p,
        c_void_p,
        c_char_p,
        c_uint32,
        c_char_p,
        c_uint32,
        POINTER(c_uint32),
        c_uint32,
    ]
    _ncrypt.NCryptSignHash.restype = ctypes.c_long

    _ncrypt.NCryptFreeObject.argtypes = [c_void_p]
    _ncrypt.NCryptFreeObject.restype = ctypes.c_long

    _advapi32.CryptCreateHash.argtypes = [
        c_void_p,
        c_uint32,
        c_void_p,
        c_uint32,
        POINTER(c_void_p),
    ]
    _advapi32.CryptCreateHash.restype = ctypes.c_int

    _advapi32.CryptSetHashParam.argtypes = [c_void_p, c_uint32, c_char_p, c_uint32]
    _advapi32.CryptSetHashParam.restype = ctypes.c_int

    _advapi32.CryptSignHashW.argtypes = [
        c_void_p,
        c_uint32,
        c_wchar_p,
        c_uint32,
        c_char_p,
        POINTER(c_uint32),
    ]
    _advapi32.CryptSignHashW.restype = ctypes.c_int

    _advapi32.CryptDestroyHash.argtypes = [c_void_p]
    _advapi32.CryptDestroyHash.restype = ctypes.c_int

    _advapi32.CryptReleaseContext.argtypes = [c_void_p, c_uint32]
    _advapi32.CryptReleaseContext.restype = ctypes.c_int


def _cert_has_private_key(p_ctx) -> bool:
    for prop_id in (_CERT_KEY_PROV_INFO_PROP_ID, _CERT_NCRYPT_KEY_HANDLE_PROP_ID):
        sz = c_uint32(0)
        if _crypt32.CertGetCertificateContextProperty(p_ctx, prop_id, None, byref(sz)):
            if sz.value > 0:
                return True
    return False


def list_windows_store_certs() -> list[WindowsStoreCertEntry]:
    """List personal certificates with private keys in Windows CurrentUser\\My store."""
    if not IS_WINDOWS:
        return []
    store = _crypt32.CertOpenSystemStoreW(None, "MY")
    if not store:
        return []
    entries: list[WindowsStoreCertEntry] = []
    p_ctx = POINTER(_CERT_CONTEXT)()
    try:
        while True:
            p_ctx = _crypt32.CertEnumCertificatesInStore(store, p_ctx)
            if not p_ctx:
                break
            if not _cert_has_private_key(p_ctx):
                continue
            der = ctypes.string_at(p_ctx.contents.pbCertEncoded, p_ctx.contents.cbCertEncoded)
            thumbprint = hashlib.sha1(der).hexdigest().upper()
            try:
                cert = x509.load_der_x509_certificate(der)
            except Exception:
                continue
            info = extract_cert_info_from_x509(
                cert,
                p12_path="",
                source_type="win_store",
                source_label=f"Windows Store ({thumbprint[:8]})",
            )
            expiry = info.not_after.strftime("%Y-%m-%d")
            issuer_short = info.issuer_cn or "Unknown CA"
            label = f"{info.display_name} — {issuer_short} (exp. {expiry})"
            entries.append(
                WindowsStoreCertEntry(
                    thumbprint=thumbprint,
                    label=label,
                    info=info,
                    cert_der=der,
                )
            )
    finally:
        if p_ctx:
            _crypt32.CertFreeCertificateContext(p_ctx)
        _crypt32.CertCloseStore(store, 0)
    return entries


def load_windows_store_cert_info(thumbprint: str) -> CertificateInfo:
    """Resolve a personal certificate by SHA-1 thumbprint from Windows CurrentUser\\My."""
    target = (thumbprint or "").replace(" ", "").upper()
    for entry in list_windows_store_certs():
        if entry.thumbprint == target:
            return entry.info
    raise ValueError(
        f"Certificate with thumbprint '{thumbprint}' was not found in Windows Personal Store."
    )


def _windows_sign_digest_with_thumbprint(
    thumbprint: str,
    digest: bytes,
    digest_algorithm: str,
    is_ecdsa: bool,
) -> bytes:
    """Sign a pre-computed digest using Windows CNG (NCryptSignHash) or legacy CAPI."""
    if not IS_WINDOWS:
        raise RuntimeError("Windows Certificate Store signing is only supported on Windows.")

    sha1_bytes = bytes.fromhex(thumbprint.replace(" ", ""))
    store = _crypt32.CertOpenSystemStoreW(None, "MY")
    if not store:
        raise RuntimeError("Could not open Windows Personal ('MY') certificate store.")

    p_ctx = None
    h_key = c_void_p(0)
    key_spec = c_uint32(0)
    caller_free = ctypes.c_int(0)
    try:
        buf = (c_ubyte * len(sha1_bytes)).from_buffer_copy(sha1_bytes)
        blob = _CRYPTOAPI_BLOB(len(sha1_bytes), buf)
        p_ctx = _crypt32.CertFindCertificateInStore(
            store,
            _X509_ASN_ENCODING | _PKCS_7_ASN_ENCODING,
            0,
            _CERT_FIND_SHA1_HASH,
            byref(blob),
            None,
        )
        if not p_ctx:
            raise ValueError(f"Certificate '{thumbprint}' not found in Windows Store.")

        ok = _crypt32.CryptAcquireCertificatePrivateKey(
            p_ctx,
            _CRYPT_ACQUIRE_PREFER_NCRYPT_KEY_FLAG,
            None,
            byref(h_key),
            byref(key_spec),
            byref(caller_free),
        )
        if not ok or not h_key.value:
            err = ctypes.get_last_error()
            raise RuntimeError(
                f"Could not acquire private key from Windows Certificate Store (WinError {err})."
            )

        alg_upper = digest_algorithm.lower().replace("-", "")
        cng_alg_map = {"sha256": "SHA256", "sha384": "SHA384", "sha512": "SHA512"}
        cng_alg = cng_alg_map.get(alg_upper, "SHA256")

        if key_spec.value == _CERT_NCRYPT_KEY_SPEC:
            if is_ecdsa:
                pad_ptr = None
                flags = 0
            else:
                pad = _BCRYPT_PKCS1_PADDING_INFO(cng_alg)
                pad_ptr = byref(pad)
                flags = _BCRYPT_PAD_PKCS1

            sig_len = c_uint32(0)
            status = _ncrypt.NCryptSignHash(
                h_key,
                pad_ptr,
                digest,
                len(digest),
                None,
                0,
                byref(sig_len),
                flags,
            )
            if status != 0 or sig_len.value == 0:
                raise RuntimeError(f"NCryptSignHash (size) failed: 0x{status & 0xFFFFFFFF:08X}")

            sig_buf = create_string_buffer(sig_len.value)
            out_len = c_uint32(0)
            status = _ncrypt.NCryptSignHash(
                h_key,
                pad_ptr,
                digest,
                len(digest),
                sig_buf,
                sig_len.value,
                byref(out_len),
                flags,
            )
            if status != 0:
                raise RuntimeError(f"NCryptSignHash failed: 0x{status & 0xFFFFFFFF:08X}")
            raw_sig = sig_buf.raw[: out_len.value]
            if is_ecdsa:
                from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

                half = len(raw_sig) // 2
                r = int.from_bytes(raw_sig[:half], "big")
                s = int.from_bytes(raw_sig[half:], "big")
                return encode_dss_signature(r, s)
            return raw_sig

        # Legacy CryptoAPI fallback (HCRYPTPROV)
        calg_map = {
            "sha256": _CALG_SHA_256,
            "sha384": _CALG_SHA_384,
            "sha512": _CALG_SHA_512,
        }
        calg = calg_map.get(alg_upper, _CALG_SHA_256)
        h_hash = c_void_p(0)
        if not _advapi32.CryptCreateHash(h_key, calg, None, 0, byref(h_hash)):
            raise RuntimeError(f"CryptCreateHash failed (WinError {ctypes.get_last_error()}).")
        try:
            if not _advapi32.CryptSetHashParam(h_hash, _HP_HASHVAL, digest, 0):
                raise RuntimeError(
                    f"CryptSetHashParam failed (WinError {ctypes.get_last_error()})."
                )
            sig_len = c_uint32(0)
            if not _advapi32.CryptSignHashW(h_hash, key_spec.value, None, 0, None, byref(sig_len)):
                raise RuntimeError(
                    f"CryptSignHashW (size) failed (WinError {ctypes.get_last_error()})."
                )
            sig_buf = create_string_buffer(sig_len.value)
            if not _advapi32.CryptSignHashW(
                h_hash, key_spec.value, None, 0, sig_buf, byref(sig_len)
            ):
                raise RuntimeError(
                    f"CryptSignHashW failed (WinError {ctypes.get_last_error()})."
                )
            # CAPI returns RSA signatures in little-endian byte order.
            return sig_buf.raw[: sig_len.value][::-1]
        finally:
            _advapi32.CryptDestroyHash(h_hash)
    finally:
        if caller_free.value and h_key.value:
            if key_spec.value == _CERT_NCRYPT_KEY_SPEC:
                _ncrypt.NCryptFreeObject(h_key)
            else:
                _advapi32.CryptReleaseContext(h_key, 0)
        if p_ctx:
            _crypt32.CertFreeCertificateContext(p_ctx)
        _crypt32.CertCloseStore(store, 0)


def create_windows_store_signer(thumbprint: str):
    """Build a pyHanko Signer backed by Windows Certificate Store (CNG/CAPI)."""
    from asn1crypto import x509 as asn1_x509
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    from pyhanko.sign.signers import Signer
    from pyhanko_certvalidator.registry import SimpleCertificateStore

    target = (thumbprint or "").replace(" ", "").upper()
    matched = None
    for entry in list_windows_store_certs():
        if entry.thumbprint == target:
            matched = entry
            break
    if matched is None:
        raise ValueError(f"Certificate '{thumbprint}' not found in Windows Store.")

    crypto_cert = x509.load_der_x509_certificate(matched.cert_der)
    pub_key = crypto_cert.public_key()
    is_ecdsa = isinstance(pub_key, ec.EllipticCurvePublicKey)
    if isinstance(pub_key, rsa.RSAPublicKey):
        sig_size = (pub_key.key_size + 7) // 8
    elif is_ecdsa:
        sig_size = 144
    else:
        sig_size = 256

    asn1_cert = asn1_x509.Certificate.load(matched.cert_der)
    cert_store = SimpleCertificateStore()
    cert_store.register(asn1_cert)

    class _WindowsStoreSigner(Signer):
        def __init__(self) -> None:
            super().__init__(
                prefer_pss=False,
                embed_roots=True,
                signing_cert=asn1_cert,
                cert_registry=cert_store,
            )

        async def async_sign_raw(
            self, data: bytes, digest_algorithm: str, dry_run: bool = False
        ) -> bytes:
            if dry_run:
                return bytes(sig_size)
            alg_norm = digest_algorithm.lower().replace("-", "")
            hasher = hashlib.new(alg_norm)
            hasher.update(data)
            digest = hasher.digest()
            return _windows_sign_digest_with_thumbprint(
                thumbprint=target,
                digest=digest,
                digest_algorithm=alg_norm,
                is_ecdsa=is_ecdsa,
            )

    return _WindowsStoreSigner()
