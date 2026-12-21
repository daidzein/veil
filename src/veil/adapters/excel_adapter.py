"""Excel (.xlsx) and CSV (.csv) adapters with header-aware masking and formula preservation."""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

import openpyxl

from ..engine import MaskEngine, MaskResult, ReplacementRecord
from ..scaler import scale_numeric_cell

# How many leading rows to scan for the header when no explicit header row is given
HEADER_SCAN_ROWS = 20


def _matches_keyword(header: str, keyword: str) -> bool:
    h = header.strip().casefold()
    k = keyword.strip().casefold()
    if not h or not k:
        return False
    return bool(re.search(rf"(?<!\w){re.escape(k)}(?!\w)", h))


def classify_headers(
    headers: list[str],
    column_rules: dict[str, Any],
    extra_scale_cols: list[str] | None = None,
) -> tuple[dict[int, str], set[int]]:
    """Map column index -> entity category and identify price column indices."""
    entity_map: dict[int, str] = {}
    price_cols: set[int] = set()

    entity_rules: dict[str, list[str]] = column_rules.get("entity_columns", {})
    price_keywords: list[str] = list(column_rules.get("price_columns", []))
    extra_cf = {c.strip().casefold() for c in (extra_scale_cols or []) if c.strip()}

    for idx, raw_header in enumerate(headers):
        h = str(raw_header or "").strip()
        if not h:
            continue

        if h.casefold() in extra_cf or any(_matches_keyword(h, kw) for kw in price_keywords):
            price_cols.add(idx)
            continue

        for cat, keywords in entity_rules.items():
            if any(_matches_keyword(h, kw) for kw in keywords):
                entity_map[idx] = str(cat).strip().upper()
                break

    return entity_map, price_cols


def detect_header_row(
    rows: list[list[Any]],
    column_rules: dict[str, Any],
    extra_scale_cols: list[str] | None = None,
    header_row: int | None = None,
) -> int:
    """Return the 1-indexed header row.

    An explicit ``header_row`` always wins. Otherwise the first rows are scanned and the earliest row
    with the most recognised entity/price headers is used (reports often have title rows above the
    real header, which previously left every Customer/Product column unclassified).
    """
    if header_row is not None:
        return header_row
    best_row, best_score = 1, 0
    for idx, row in enumerate(rows[:HEADER_SCAN_ROWS], start=1):
        # Only short label-like text cells can be headers
        labels = [v if isinstance(v, str) and len(v) <= 60 else "" for v in row]
        entity_cols, price_cols = classify_headers(labels, column_rules, extra_scale_cols)
        score = len(entity_cols) + len(price_cols)
        if score > best_score:
            best_row, best_score = idx, score
    return best_row


def _merge_records(records_map: dict[tuple[str, str, str], int], recs: list[ReplacementRecord]) -> None:
    for r in recs:
        key = (r.category, r.original, r.token)
        records_map[key] = records_map.get(key, 0) + r.count


def _entity_cell_token(engine: MaskEngine, cat: str, val: str) -> tuple[str, str]:
    """Tokenize a whole entity-column cell, reusing the dictionary token when the value is a known name/alias."""
    known = engine.lookup_entity(val)
    if known is not None:
        known_cat, canonical, aliases = known
        return known_cat, engine.vault.get_or_create_token(known_cat, val, canonical=canonical, aliases=aliases)
    return cat, engine.vault.get_or_create_token(cat, val)


def _is_entity_value(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip()) and not val.startswith("=")


def mask_xlsx_file(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    scale: bool = True,
    header_row: int | None = None,
    extra_scale_cols: list[str] | None = None,
    preview: bool = False,
) -> MaskResult:
    wb = openpyxl.load_workbook(input_path, data_only=False)
    records_map: dict[tuple[str, str, str], int] = {}
    scaled_count = 0

    # Phase 1: classify every sheet and register all entity-column values in the vault FIRST, so that the
    # same names inside free-text cells are masked regardless of sheet / column / row order.
    layouts: list[tuple[Any, int, dict[int, str], set[int]]] = []
    for ws in wb.worksheets:
        if ws.max_row < 1:
            continue
        scan = [
            [c.value for c in row]
            for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, HEADER_SCAN_ROWS))
        ]
        hdr = detect_header_row(scan, engine.column_rules, extra_scale_cols, header_row)
        if ws.max_row < hdr:
            layouts.append((ws, hdr, {}, set()))
            continue
        headers = [ws.cell(row=hdr, column=c).value or "" for c in range(1, ws.max_column + 1)]
        entity_cols, price_cols = classify_headers(headers, engine.column_rules, extra_scale_cols)
        layouts.append((ws, hdr, entity_cols, price_cols))
        for r in range(hdr + 1, ws.max_row + 1):
            for col_idx, cat in entity_cols.items():
                val = ws.cell(row=r, column=col_idx + 1).value
                if _is_entity_value(val):
                    _entity_cell_token(engine, cat, val)

    # Phase 2: rewrite cells
    for ws, hdr, entity_cols, price_cols in layouts:
        for r in range(1, ws.max_row + 1):
            for c in range(1, ws.max_column + 1):
                cell = ws.cell(row=r, column=c)
                val = cell.value

                if cell.comment is not None and cell.comment.text:
                    res = engine.mask_text(cell.comment.text, scale=False)
                    if res.text != cell.comment.text:
                        cell.comment.text = res.text
                        _merge_records(records_map, res.replacements)

                if val is None or val == "":
                    continue

                # Preserve Excel formulas untouched so Excel recalculates automatically
                if isinstance(val, str) and val.startswith("="):
                    continue

                col_idx = c - 1
                if r <= hdr:
                    # Title rows and the header row: mask names but never scale or tokenize labels
                    if isinstance(val, str):
                        res = engine.mask_text(val, scale=False)
                        cell.value = res.text
                        _merge_records(records_map, res.replacements)
                elif col_idx in entity_cols and _is_entity_value(val):
                    cat, tok = _entity_cell_token(engine, entity_cols[col_idx], val)
                    cell.value = tok
                    key = (cat, val, tok)
                    records_map[key] = records_map.get(key, 0) + 1
                elif col_idx in price_cols and scale:
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        cell.value = scale_numeric_cell(val, engine.vault.scale_factor, inverse=False)
                        scaled_count += 1
                    elif isinstance(val, str):
                        res = engine.mask_text(val, scale=True)
                        cell.value = res.text
                        _merge_records(records_map, res.replacements)
                        scaled_count += res.scaled_count
                elif isinstance(val, str):
                    res = engine.mask_text(val, scale=scale)
                    cell.value = res.text
                    _merge_records(records_map, res.replacements)
                    scaled_count += res.scaled_count

    if not preview:
        wb.save(output_path)

    return MaskResult(
        text=str(output_path),
        replacements=[ReplacementRecord(cat, orig, tok, cnt) for (cat, orig, tok), cnt in records_map.items()],
        scaled_count=scaled_count,
        scale_factor=engine.vault.scale_factor,
    )


def unmask_xlsx_file(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    unscale: bool = True,
    header_row: int | None = None,
    extra_scale_cols: list[str] | None = None,
    preview: bool = False,
) -> MaskResult:
    wb = openpyxl.load_workbook(input_path, data_only=False)
    records_map: dict[tuple[str, str, str], int] = {}
    unscaled_count = 0

    for ws in wb.worksheets:
        if ws.max_row < 1:
            continue
        scan = [
            [c.value for c in row]
            for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, HEADER_SCAN_ROWS))
        ]
        hdr = detect_header_row(scan, engine.column_rules, extra_scale_cols, header_row)
        price_cols: set[int] = set()
        if ws.max_row >= hdr:
            headers = [ws.cell(row=hdr, column=c).value or "" for c in range(1, ws.max_column + 1)]
            _, price_cols = classify_headers(headers, engine.column_rules, extra_scale_cols)

        for r in range(1, ws.max_row + 1):
            for c in range(1, ws.max_column + 1):
                cell = ws.cell(row=r, column=c)
                val = cell.value

                if cell.comment is not None and cell.comment.text:
                    res = engine.unmask_text(cell.comment.text, unscale=False)
                    if res.text != cell.comment.text:
                        cell.comment.text = res.text
                        _merge_records(records_map, res.replacements)

                if val is None or val == "":
                    continue
                if isinstance(val, str) and val.startswith("="):
                    continue

                col_idx = c - 1
                if r <= hdr:
                    if isinstance(val, str):
                        res = engine.unmask_text(val, unscale=False)
                        cell.value = res.text
                        _merge_records(records_map, res.replacements)
                elif col_idx in price_cols and unscale and isinstance(val, (int, float)) and not isinstance(val, bool):
                    cell.value = scale_numeric_cell(val, engine.vault.scale_factor, inverse=True)
                    unscaled_count += 1
                elif isinstance(val, str):
                    res = engine.unmask_text(val, unscale=unscale)
                    cell.value = res.text
                    _merge_records(records_map, res.replacements)
                    unscaled_count += res.scaled_count

    if not preview:
        wb.save(output_path)

    return MaskResult(
        text=str(output_path),
        replacements=[ReplacementRecord(cat, orig, tok, cnt) for (cat, orig, tok), cnt in records_map.items()],
        scaled_count=unscaled_count,
        scale_factor=engine.vault.scale_factor,
    )


def _try_parse_number(text: str) -> int | float | None:
    stripped = text.strip()
    if not stripped:
        return None
    try:
        if re.fullmatch(r"-?\d+", stripped):
            return int(stripped)
        if re.fullmatch(r"-?\d+\.\d+", stripped):
            return float(stripped)
    except ValueError:
        return None
    return None


def mask_csv_file(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    scale: bool = True,
    header_row: int | None = None,
    extra_scale_cols: list[str] | None = None,
    preview: bool = False,
) -> MaskResult:
    with input_path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))

    records_map: dict[tuple[str, str, str], int] = {}
    scaled_count = 0

    hdr = detect_header_row(rows, engine.column_rules, extra_scale_cols, header_row)
    entity_cols: dict[int, str] = {}
    price_cols: set[int] = set()
    if len(rows) >= hdr:
        entity_cols, price_cols = classify_headers(rows[hdr - 1], engine.column_rules, extra_scale_cols)

    # Phase 1: register entity-column values before masking free text
    for row in rows[hdr:]:
        for c_idx, cat in entity_cols.items():
            if c_idx < len(row) and _is_entity_value(row[c_idx]):
                _entity_cell_token(engine, cat, row[c_idx])

    # Phase 2: rewrite
    for r_idx, row in enumerate(rows):
        for c_idx, val in enumerate(row):
            if not val or val.startswith("="):
                continue
            if r_idx < hdr:
                res = engine.mask_text(val, scale=False)
                row[c_idx] = res.text
                _merge_records(records_map, res.replacements)
            elif c_idx in entity_cols and _is_entity_value(val):
                cat, tok = _entity_cell_token(engine, entity_cols[c_idx], val)
                row[c_idx] = tok
                key = (cat, val, tok)
                records_map[key] = records_map.get(key, 0) + 1
            elif c_idx in price_cols and scale:
                num = _try_parse_number(val)
                if num is not None:
                    row[c_idx] = str(scale_numeric_cell(num, engine.vault.scale_factor, inverse=False))
                    scaled_count += 1
                else:
                    res = engine.mask_text(val, scale=True)
                    row[c_idx] = res.text
                    _merge_records(records_map, res.replacements)
                    scaled_count += res.scaled_count
            else:
                res = engine.mask_text(val, scale=scale)
                row[c_idx] = res.text
                _merge_records(records_map, res.replacements)
                scaled_count += res.scaled_count

    if not preview:
        with output_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerows(rows)

    return MaskResult(
        text=str(output_path),
        replacements=[ReplacementRecord(cat, orig, tok, cnt) for (cat, orig, tok), cnt in records_map.items()],
        scaled_count=scaled_count,
        scale_factor=engine.vault.scale_factor,
    )


def unmask_csv_file(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    unscale: bool = True,
    header_row: int | None = None,
    extra_scale_cols: list[str] | None = None,
    preview: bool = False,
) -> MaskResult:
    with input_path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))

    records_map: dict[tuple[str, str, str], int] = {}
    unscaled_count = 0

    hdr = detect_header_row(rows, engine.column_rules, extra_scale_cols, header_row)
    price_cols: set[int] = set()
    if len(rows) >= hdr:
        _, price_cols = classify_headers(rows[hdr - 1], engine.column_rules, extra_scale_cols)

    for r_idx, row in enumerate(rows):
        for c_idx, val in enumerate(row):
            if not val or val.startswith("="):
                continue
            if r_idx >= hdr and c_idx in price_cols and unscale:
                num = _try_parse_number(val)
                if num is not None:
                    row[c_idx] = str(scale_numeric_cell(num, engine.vault.scale_factor, inverse=True))
                    unscaled_count += 1
                    continue
            res = engine.unmask_text(val, unscale=unscale and r_idx >= hdr)
            row[c_idx] = res.text
            _merge_records(records_map, res.replacements)
            unscaled_count += res.scaled_count

    if not preview:
        with output_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerows(rows)

    return MaskResult(
        text=str(output_path),
        replacements=[ReplacementRecord(cat, orig, tok, cnt) for (cat, orig, tok), cnt in records_map.items()],
        scaled_count=unscaled_count,
        scale_factor=engine.vault.scale_factor,
    )
