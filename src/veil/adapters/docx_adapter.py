"""Word (.docx) adapter with split-run reconstruction across body, tables, headers, and footers."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from docx import Document

from ..engine import MaskEngine, MaskResult, ReplacementRecord


def _process_paragraph(
    para,
    transform: Callable[[str], MaskResult],
    records_map: dict[tuple[str, str, str], int],
) -> int:
    full_text = para.text
    if not full_text:
        return 0
    res = transform(full_text)
    if res.text != full_text:
        if para.runs:
            para.runs[0].text = res.text
            for run in para.runs[1:]:
                run.text = ""
        else:
            para.text = res.text
    for r in res.replacements:
        key = (r.category, r.original, r.token)
        records_map[key] = records_map.get(key, 0) + r.count
    return res.scaled_count


def _process_table(
    table,
    transform: Callable[[str], MaskResult],
    records_map: dict[tuple[str, str, str], int],
) -> int:
    scaled = 0
    seen_cells: set[int] = set()
    for row in table.rows:
        for cell in row.cells:
            cell_id = id(cell._tc)
            if cell_id in seen_cells:
                continue
            seen_cells.add(cell_id)
            for para in cell.paragraphs:
                scaled += _process_paragraph(para, transform, records_map)
            for nested in cell.tables:
                scaled += _process_table(nested, transform, records_map)
    return scaled


def _process_docx(
    input_path: Path,
    output_path: Path,
    transform: Callable[[str], MaskResult],
    scale_factor: float,
    preview: bool = False,
) -> MaskResult:
    doc = Document(str(input_path))
    records_map: dict[tuple[str, str, str], int] = {}
    scaled_count = 0

    for para in doc.paragraphs:
        scaled_count += _process_paragraph(para, transform, records_map)

    for table in doc.tables:
        scaled_count += _process_table(table, transform, records_map)

    for section in doc.sections:
        for container in (section.header, section.footer):
            if container is None:
                continue
            for para in container.paragraphs:
                scaled_count += _process_paragraph(para, transform, records_map)
            for table in container.tables:
                scaled_count += _process_table(table, transform, records_map)

    if not preview:
        doc.save(str(output_path))

    return MaskResult(
        text=str(output_path),
        replacements=[ReplacementRecord(cat, orig, tok, cnt) for (cat, orig, tok), cnt in records_map.items()],
        scaled_count=scaled_count,
        scale_factor=scale_factor,
    )


def mask_docx_file(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    scale: bool = True,
    preview: bool = False,
) -> MaskResult:
    return _process_docx(
        input_path=input_path,
        output_path=output_path,
        transform=lambda s: engine.mask_text(s, scale=scale),
        scale_factor=engine.vault.scale_factor,
        preview=preview,
    )


def unmask_docx_file(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    unscale: bool = True,
    preview: bool = False,
) -> MaskResult:
    return _process_docx(
        input_path=input_path,
        output_path=output_path,
        transform=lambda s: engine.unmask_text(s, unscale=unscale),
        scale_factor=engine.vault.scale_factor,
        preview=preview,
    )
