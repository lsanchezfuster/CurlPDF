#!/usr/bin/env python3
"""Generate samples/all_features_test.pdf showcasing every feature in Linux PDF Signer."""

from __future__ import annotations

from pathlib import Path
import sys

import pymupdf

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from pdf_signer.form_tools import set_widget_value


def _add_text_widget(
    page: pymupdf.Page,
    name: str,
    rect: tuple[float, float, float, float],
    *,
    fontsize: float = 11.0,
    font: str = "Helv",
    multiline: bool = False,
    value: str = "",
) -> None:
    w = pymupdf.Widget()
    w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w.field_name = name
    w.rect = pymupdf.Rect(*rect)
    w.text_font = font
    w.text_fontsize = fontsize
    w.border_color = (0.35, 0.45, 0.62)
    w.border_width = 1.0
    w.fill_color = (0.97, 0.98, 1.0)
    if multiline:
        w.field_flags = pymupdf.PDF_TX_FIELD_IS_MULTILINE
    if value:
        w.field_value = value
    page.add_widget(w)


def _add_checkbox_widget(
    page: pymupdf.Page,
    name: str,
    rect: tuple[float, float, float, float],
    *,
    checked: bool = False,
) -> None:
    w = pymupdf.Widget()
    w.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
    w.field_name = name
    w.rect = pymupdf.Rect(*rect)
    w.border_color = (0.25, 0.35, 0.55)
    w.border_width = 1.1
    w.fill_color = (0.98, 0.99, 1.0)
    w.field_value = checked
    page.add_widget(w)
    if checked:
        for added in reversed(list(page.widgets())):
            if added.field_name == name:
                set_widget_value(page.parent, added, True)
                break


def _add_combobox_widget(
    page: pymupdf.Page,
    name: str,
    rect: tuple[float, float, float, float],
    choices: list[str],
    *,
    default: str = "",
    fontsize: float = 11.0,
) -> None:
    w = pymupdf.Widget()
    w.field_type = pymupdf.PDF_WIDGET_TYPE_COMBOBOX
    w.field_name = name
    w.rect = pymupdf.Rect(*rect)
    w.choice_values = choices
    w.text_font = "Helv"
    w.text_fontsize = fontsize
    w.border_color = (0.35, 0.45, 0.62)
    w.border_width = 1.0
    w.fill_color = (0.97, 0.98, 1.0)
    w.field_value = default or choices[0]
    page.add_widget(w)


def _add_sig_widget(
    page: pymupdf.Page,
    name: str,
    rect: tuple[float, float, float, float],
) -> None:
    w = pymupdf.Widget()
    w.field_type = pymupdf.PDF_WIDGET_TYPE_SIGNATURE
    w.field_name = name
    w.rect = pymupdf.Rect(*rect)
    w.border_color = (0.15, 0.35, 0.78)
    w.border_width = 1.2
    w.fill_color = (0.94, 0.97, 1.0)
    page.add_widget(w)


def _draw_section_header(page: pymupdf.Page, y: float, title: str) -> None:
    shape = page.new_shape()
    shape.draw_rect(pymupdf.Rect(54, y, 541, y + 20))
    shape.finish(color=None, fill=(0.91, 0.94, 0.98))
    shape.commit()
    page.insert_text(
        (60, y + 14),
        title,
        fontsize=11,
        fontname="helv",
        color=(0.10, 0.22, 0.45),
    )


def create_all_features_pdf(out_path: str | Path) -> Path:
    """Create a 2-page PDF with text, AcroForm inputs, checkboxes, dropdowns, gaps, and signature boxes."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open()

    # ================================================================= Page 1
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text(
        (54, 48),
        "Linux PDF Signer — Complete Interactive Test Document",
        fontsize=16,
        fontname="helv",
        color=(0.08, 0.14, 0.26),
    )
    p1.insert_text(
        (54, 65),
        "Test text selection, highlight, underline, form fields, dropdowns, free-text gaps & prescribed signature boxes.",
        fontsize=9.5,
        fontname="helv",
        color=(0.35, 0.42, 0.52),
    )

    # Section 1: Sample text for Highlight, Underline, Select + Copy
    _draw_section_header(p1, 82, "1. Select, Copy, Highlight & Underline Test Text")
    p1.insert_textbox(
        pymupdf.Rect(58, 108, 536, 178),
        "Drag across words with Highlight or Underline tools to snap cleanly to lines. "
        "In default Select mode, drag over this text and press Ctrl+C to copy it.\n"
        "Texto de prueba con tildes y caracteres españoles: á, é, í, ó, ú, ñ, ü, ¡Hola! ¿Cómo estás? "
        "Evaluación académica de María García López y José Núñez.",
        fontsize=10.5,
        fontname="helv",
        color=(0.12, 0.14, 0.18),
    )

    # Section 2: Fillable AcroForm Text & Multiline Fields
    _draw_section_header(p1, 186, "2. AcroForm Text Fields & Multi-line Comments")
    p1.insert_text((58, 226), "Full Name:", fontsize=10.5, fontname="helv")
    _add_text_widget(p1, "full_name", (150, 212, 536, 232), fontsize=11.0, font="Helv")

    p1.insert_text((58, 256), "Email / ID:", fontsize=10.5, fontname="helv")
    _add_text_widget(p1, "email_id", (150, 242, 345, 262), fontsize=11.0, font="Helv")

    p1.insert_text((360, 256), "Date:", fontsize=10.5, fontname="helv")
    _add_text_widget(p1, "date_field", (400, 242, 536, 262), fontsize=11.0, font="Helv")

    p1.insert_text((58, 286), "Comments:", fontsize=10.5, fontname="helv")
    _add_text_widget(
        p1,
        "comments_multiline",
        (150, 272, 536, 338),
        fontsize=10.5,
        font="Helv",
        multiline=True,
    )

    # Section 3: Checkboxes & Dropdowns (ComboBox)
    _draw_section_header(p1, 352, "3. Checkboxes & Dropdown Menus (Click Forms)")
    _add_checkbox_widget(p1, "chk_terms", (60, 384, 75, 399))
    p1.insert_text((82, 396), "I accept the terms & conditions", fontsize=10, fontname="helv")

    _add_checkbox_widget(p1, "chk_copy", (260, 384, 275, 399), checked=True)
    p1.insert_text((282, 396), "Send signed copy", fontsize=10, fontname="helv")

    _add_checkbox_widget(p1, "chk_urgent", (415, 384, 430, 399))
    p1.insert_text((437, 396), "Urgent review", fontsize=10, fontname="helv")

    p1.insert_text((58, 424), "Options:", fontsize=10, fontname="helv")
    _add_checkbox_widget(p1, "opt_a", (115, 412, 129, 426))
    p1.insert_text((135, 424), "Option A", fontsize=10, fontname="helv")
    _add_checkbox_widget(p1, "opt_b", (205, 412, 219, 426))
    p1.insert_text((225, 424), "Option B", fontsize=10, fontname="helv")
    _add_checkbox_widget(p1, "opt_c", (295, 412, 309, 426))
    p1.insert_text((315, 424), "Option C", fontsize=10, fontname="helv")

    p1.insert_text((58, 458), "Department:", fontsize=10.5, fontname="helv")
    _add_combobox_widget(
        p1,
        "dept_dropdown",
        (150, 444, 330, 464),
        ["Engineering", "Research", "Administration", "Legal", "Faculty"],
    )

    p1.insert_text((345, 458), "Country:", fontsize=10.5, fontname="helv")
    _add_combobox_widget(
        p1,
        "country_dropdown",
        (400, 444, 536, 464),
        ["Spain", "France", "Germany", "Italy", "Portugal", "Other"],
    )

    # Section 4: Non-AcroForm Printed Gaps & Check Boxes
    _draw_section_header(p1, 480, "4. Plain Text Gaps & Manual Boxes (T Text / Check / Cross tools)")
    p1.insert_text(
        (58, 520),
        "City: ________________________    Postal Code: _____________",
        fontsize=10.5,
        fontname="helv",
    )
    p1.insert_text(
        (58, 550),
        "Role:  [   ] Student    [   ] Researcher    [   ] Professor    [   ] External",
        fontsize=10.5,
        fontname="helv",
    )

    # Section 5: Prescribed Signature Field #1
    _draw_section_header(p1, 574, "5. Prescribed Signature Box (Click directly to snap & sign)")
    p1.insert_text(
        (58, 610),
        "Applicant Signature (click inside the dashed blue box below):",
        fontsize=10.5,
        fontname="helv",
    )
    _add_sig_widget(p1, "Applicant_Signature", (58, 622, 308, 702))

    # ================================================================= Page 2
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text(
        (54, 54),
        "Page 2 — Multi-Page Review, Approval & Second Signature",
        fontsize=15,
        fontname="helv",
        color=(0.08, 0.14, 0.26),
    )
    _draw_section_header(p2, 74, "6. Supervisor Review & Second Prescribed Signature Box")
    p2.insert_textbox(
        pymupdf.Rect(58, 102, 536, 160),
        "This second page lets you verify smooth continuous mouse scrolling, Fit Width / Zoom controls, "
        "Presentation mode (F5), and multi-page signing.\n"
        "Confirmación final del documento firmado digitalmente.",
        fontsize=10.5,
        fontname="helv",
        color=(0.12, 0.14, 0.18),
    )

    p2.insert_text((58, 188), "Approval Status:", fontsize=10.5, fontname="helv")
    _add_combobox_widget(
        p2,
        "approval_status",
        (165, 174, 370, 194),
        ["Approved", "Approved with Comments", "Pending Review"],
    )

    p2.insert_text((58, 222), "Reviewer Name:", fontsize=10.5, fontname="helv")
    _add_text_widget(p2, "reviewer_name", (165, 208, 536, 228), fontsize=11.0, font="Helv")

    p2.insert_text(
        (58, 268),
        "Supervisor Prescribed Signature Box:",
        fontsize=10.5,
        fontname="helv",
    )
    _add_sig_widget(p2, "Supervisor_Signature", (58, 280, 308, 360))

    # Internal clickable link on Page 1 -> Page 2
    p1 = doc[0]
    link_rect = pymupdf.Rect(420, 760, 540, 782)
    p1.insert_text(
        (430, 775),
        "Jump to Page 2 →",
        fontsize=10.0,
        fontname="helv",
        color=(0.12, 0.32, 0.78),
    )
    p1.insert_link(
        {"kind": pymupdf.LINK_GOTO, "from": link_rect, "page": 1}
    )

    # Embedded Bookmarks / Table of Contents for Contents tab testing
    doc.set_toc(
        [
            [1, "Page 1 — Interactive Form & Signing", 1],
            [2, "1. Highlight, Underline & Search Text", 1],
            [2, "2. Fillable Text & Multiline Boxes", 1],
            [2, "3. Checkboxes & Dropdowns", 1],
            [2, "4. Plain Text Gaps & Manual Boxes", 1],
            [2, "5. Prescribed Signature Box", 1],
            [1, "Page 2 — Supervisor Review & Approval", 2],
            [2, "6. Second Prescribed Signature Box", 2],
        ]
    )

    doc.save(str(out))
    doc.close()
    return out


if __name__ == "__main__":
    dest = Path(__file__).resolve().parent / "all_features_test.pdf"
    created = create_all_features_pdf(dest)
    print(f"Created: {created}")
