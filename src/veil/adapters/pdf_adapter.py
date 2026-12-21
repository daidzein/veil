"""PDF adapter: extracts LLM-ready masked Markdown by default, with optional visual PDF redaction."""

from __future__ import annotations

from pathlib import Path

import pdfplumber

from ..engine import MaskEngine, MaskResult


def _table_to_markdown(table: list[list[str | None]]) -> str:
    cleaned = [[(cell or "").replace("\n", " ").strip() for cell in row] for row in table if any(row)]
    if not cleaned:
        return ""
    col_count = max(len(r) for r in cleaned)
    normalized = [r + [""] * (col_count - len(r)) for r in cleaned]
    lines = [
        "| " + " | ".join(normalized[0]) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def mask_pdf_to_markdown(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    scale: bool = True,
    preview: bool = False,
) -> MaskResult:
    sections: list[str] = []
    with pdfplumber.open(str(input_path)) as pdf:
        for idx, page in enumerate(pdf.pages, start=1):
            page_parts = [f"## Page {idx}"]
            raw_text = (page.extract_text() or "").strip()
            if raw_text:
                page_parts.append(raw_text)
            tables = page.extract_tables() or []
            for table in tables:
                md_table = _table_to_markdown(table)
                if md_table:
                    page_parts.append(md_table)
            sections.append("\n\n".join(page_parts))

    combined = "\n\n".join(sections)
    result = engine.mask_text(combined, scale=scale)
    if not preview:
        output_path.write_text(result.text, encoding="utf-8")
    return result


def mask_pdf_visual_redact(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    scale: bool = True,
    preview: bool = False,
) -> MaskResult:
    try:
        import fitz  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Visual PDF redaction (--pdf-redact) requires PyMuPDF. Install it with: pip install pymupdf"
        ) from exc

    doc = fitz.open(str(input_path))
    full_text = "\n".join(page.get_text("text") for page in doc)
    result = engine.mask_text(full_text, scale=scale)

    if not preview:
        # Sort longest-first so full names get redacted before shorter fragments
        terms = sorted(result.replacements, key=lambda r: len(r.original), reverse=True)
        for page in doc:
            for rec in terms:
                # Names may be wrapped across lines in the extracted text; search the visual phrase instead
                needle = " ".join(rec.original.split())
                hits = page.search_for(needle) if needle else []
                if not hits and needle != rec.original.strip():
                    hits = page.search_for(rec.original)
                for rect in hits:
                    page.add_redact_annot(rect, text=rec.token, fill=(0, 0, 0), text_color=(1, 1, 1))
            page.apply_redactions()
        doc.save(str(output_path))
    doc.close()

    return MaskResult(
        text=str(output_path),
        replacements=result.replacements,
        scaled_count=result.scaled_count,
        scale_factor=result.scale_factor,
    )
