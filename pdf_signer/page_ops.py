"""PDF page organization (delete, reorder, extract, merge) and document metadata."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import pymupdf


@dataclass(frozen=True)
class DocumentProperties:
    """Structured metadata and technical summary for an opened PDF document."""

    file_name: str
    file_path: str
    file_size_bytes: int
    page_count: int
    page_size_summary: str
    pdf_version: str
    title: str
    author: str
    subject: str
    keywords: str
    creator: str
    producer: str
    creation_date: str
    mod_date: str
    is_encrypted: bool
    permissions_summary: str
    signature_count: int


_STANDARD_SIZES_MM: tuple[tuple[str, float, float], ...] = (
    ("A3", 297.0, 420.0),
    ("A4", 210.0, 297.0),
    ("A5", 148.0, 210.0),
    ("Letter", 215.9, 279.4),
    ("Legal", 215.9, 355.6),
)


def _format_page_size(w_pt: float, h_pt: float) -> str:
    w_mm = w_pt * 25.4 / 72.0
    h_mm = h_pt * 25.4 / 72.0
    label = ""
    for name, sw, sh in _STANDARD_SIZES_MM:
        if abs(w_mm - sw) <= 3.0 and abs(h_mm - sh) <= 3.0:
            label = f" ({name} Portrait)"
            break
        if abs(w_mm - sh) <= 3.0 and abs(h_mm - sw) <= 3.0:
            label = f" ({name} Landscape)"
            break
    return f"{w_mm:.1f} × {h_mm:.1f} mm ({w_pt:.0f} × {h_pt:.0f} pt){label}"


def _format_permissions(perms: int) -> str:
    flags: list[str] = []
    if perms & pymupdf.PDF_PERM_PRINT:
        flags.append("Print")
    if perms & pymupdf.PDF_PERM_MODIFY:
        flags.append("Modify")
    if perms & pymupdf.PDF_PERM_COPY:
        flags.append("Copy")
    if perms & pymupdf.PDF_PERM_ANNOTATE:
        flags.append("Annotate")
    if perms & pymupdf.PDF_PERM_FORM:
        flags.append("Fill Forms")
    return ", ".join(flags) if flags else "Restricted"


def has_existing_signatures(pdf_source: str | Path | bytes, password: str = "") -> bool:
    """Return True if the PDF contains at least one signed digital signature field."""
    try:
        if isinstance(pdf_source, (bytes, bytearray)):
            doc = pymupdf.open(stream=bytes(pdf_source), filetype="pdf")
        else:
            doc = pymupdf.open(str(pdf_source))
    except Exception:
        return False
    try:
        if doc.needs_pass and password:
            doc.authenticate(password)
        if doc.needs_pass:
            return False
        for page in doc:
            for w in page.widgets() or ():
                if int(w.field_type) == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                    if getattr(w, "is_signed", False):
                        return True
                    try:
                        ktype, kval = doc.xref_get_key(w.xref, "V")
                        if ktype == "xref" and kval and kval != "null":
                            return True
                    except Exception:
                        pass
        # Fallback check for AcroForm /Sig objects that may have no page widget
        for xref in range(1, doc.xref_length()):
            try:
                t_kind, t_val = doc.xref_get_key(xref, "Type")
                if t_kind == "name" and t_val == "/Sig":
                    br_kind, _ = doc.xref_get_key(xref, "ByteRange")
                    if br_kind != "null":
                        return True
            except Exception:
                continue
        return False
    finally:
        doc.close()


def count_signed_fields(doc: pymupdf.Document) -> int:
    """Count signed signature objects present in an already-opened PyMuPDF Document."""
    count = 0
    seen_sig_xrefs: set[int] = set()
    try:
        for page in doc:
            for w in page.widgets() or ():
                if int(w.field_type) != pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                    continue
                if getattr(w, "is_signed", False):
                    ktype, kval = doc.xref_get_key(w.xref, "V")
                    if ktype == "xref" and kval:
                        sx = int(kval.split()[0])
                        if sx not in seen_sig_xrefs:
                            seen_sig_xrefs.add(sx)
                            count += 1
                    else:
                        count += 1
    except Exception:
        pass
    return count


def get_document_properties(
    doc: pymupdf.Document, pdf_path: str
) -> DocumentProperties:
    """Extract human-readable metadata and technical properties from a PDF."""
    p = Path(pdf_path)
    try:
        file_size = p.stat().st_size if p.is_file() else 0
    except OSError:
        file_size = 0

    meta = doc.metadata or {}
    page_count = len(doc)
    if page_count > 0:
        r0 = doc[0].rect
        size_summary = _format_page_size(float(r0.width), float(r0.height))
    else:
        size_summary = "None"

    pdf_ver = str(meta.get("format") or "PDF")
    return DocumentProperties(
        file_name=p.name,
        file_path=str(p),
        file_size_bytes=file_size,
        page_count=page_count,
        page_size_summary=size_summary,
        pdf_version=pdf_ver,
        title=str(meta.get("title") or "").strip(),
        author=str(meta.get("author") or "").strip(),
        subject=str(meta.get("subject") or "").strip(),
        keywords=str(meta.get("keywords") or "").strip(),
        creator=str(meta.get("creator") or "").strip(),
        producer=str(meta.get("producer") or "").strip(),
        creation_date=str(meta.get("creationDate") or "").strip(),
        mod_date=str(meta.get("modDate") or "").strip(),
        is_encrypted=bool(doc.is_encrypted),
        permissions_summary=_format_permissions(int(doc.permissions)),
        signature_count=count_signed_fields(doc),
    )


def parse_page_range(spec: str, page_count: int) -> list[int]:
    """Parse a 1-based page range string like '1-3, 5, 7-8' into 0-based page indices."""
    if page_count <= 0:
        raise ValueError("Document has no pages.")
    raw = (spec or "").strip()
    if not raw:
        raise ValueError("Enter a page range, e.g. 1-3, 5.")
    indices: list[int] = []
    seen: set[int] = set()
    for part in raw.split(","):
        tok = part.strip()
        if not tok:
            continue
        if "-" in tok:
            pieces = tok.split("-", 1)
            try:
                start = int(pieces[0].strip())
                end = int(pieces[1].strip())
            except ValueError as exc:
                raise ValueError(f"Invalid range '{tok}'.") from exc
            if start < 1 or end < 1 or start > page_count or end > page_count:
                raise ValueError(
                    f"Page numbers in '{tok}' must be between 1 and {page_count}."
                )
            step = 1 if start <= end else -1
            for p_num in range(start, end + step, step):
                idx = p_num - 1
                if idx not in seen:
                    seen.add(idx)
                    indices.append(idx)
        else:
            try:
                p_num = int(tok)
            except ValueError as exc:
                raise ValueError(f"Invalid page number '{tok}'.") from exc
            if p_num < 1 or p_num > page_count:
                raise ValueError(
                    f"Page number {p_num} must be between 1 and {page_count}."
                )
            idx = p_num - 1
            if idx not in seen:
                seen.add(idx)
                indices.append(idx)
    if not indices:
        raise ValueError("No valid pages specified.")
    return indices


def _open_with_password(path: str, password: str = "") -> pymupdf.Document:
    doc = pymupdf.open(path)
    if doc.needs_pass:
        if not password or not doc.authenticate(password):
            doc.close()
            raise ValueError("PDF is password-protected; valid password required.")
    return doc


def delete_pages_from_pdf(
    input_path: str,
    output_path: str,
    page_indices: Sequence[int],
    password: str = "",
) -> int:
    """Delete specified 0-based page indices from a PDF and save to output_path.

    Returns the remaining page count.
    """
    raw = Path(input_path).read_bytes()
    doc = pymupdf.open(stream=raw, filetype="pdf")
    try:
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                raise ValueError("PDF is password-protected; valid password required.")
        total = len(doc)
        to_delete = sorted({int(i) for i in page_indices if 0 <= int(i) < total})
        if not to_delete:
            raise ValueError("No valid pages selected to delete.")
        if len(to_delete) >= total:
            raise ValueError("Cannot delete all pages from a PDF.")
        keep = [i for i in range(total) if i not in set(to_delete)]
        doc.select(keep)
        Path(output_path).write_bytes(doc.tobytes(deflate=True))
        return len(doc)
    finally:
        doc.close()


def reorder_pages_in_pdf(
    input_path: str,
    output_path: str,
    new_order: Sequence[int],
    password: str = "",
) -> None:
    """Reorder pages according to new_order (a permutation of 0..N-1)."""
    raw = Path(input_path).read_bytes()
    doc = pymupdf.open(stream=raw, filetype="pdf")
    try:
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                raise ValueError("PDF is password-protected; valid password required.")
        total = len(doc)
        order = [int(i) for i in new_order]
        if len(order) != total or sorted(order) != list(range(total)):
            raise ValueError("New page order must contain each page index exactly once.")
        doc.select(order)
        Path(output_path).write_bytes(doc.tobytes(deflate=True))
    finally:
        doc.close()


def extract_pages_from_pdf(
    input_path: str,
    output_path: str,
    page_indices: Sequence[int],
    password: str = "",
) -> int:
    """Extract specified 0-based page indices into a new PDF file."""
    src = _open_with_password(input_path, password=password)
    try:
        total = len(src)
        indices = [int(i) for i in page_indices if 0 <= int(i) < total]
        if not indices:
            raise ValueError("No valid pages selected to extract.")
        out_doc = pymupdf.open()
        try:
            for idx in indices:
                out_doc.insert_pdf(src, from_page=idx, to_page=idx)
            Path(output_path).write_bytes(out_doc.tobytes(deflate=True))
            return len(out_doc)
        finally:
            out_doc.close()
    finally:
        src.close()


def merge_pdf_into(
    input_path: str,
    merge_path: str,
    output_path: str,
    insert_at: int | None = None,
    password: str = "",
    merge_password: str = "",
) -> int:
    """Insert all pages of merge_path into input_path at insert_at (None = append)."""
    raw = Path(input_path).read_bytes()
    base = pymupdf.open(stream=raw, filetype="pdf")
    other = _open_with_password(merge_path, password=merge_password)
    try:
        if base.needs_pass:
            if not password or not base.authenticate(password):
                raise ValueError("PDF is password-protected; valid password required.")
        start_at = -1 if insert_at is None else max(0, min(int(insert_at), len(base)))
        base.insert_pdf(other, start_at=start_at)
        Path(output_path).write_bytes(base.tobytes(deflate=True))
        return len(base)
    finally:
        other.close()
        base.close()
