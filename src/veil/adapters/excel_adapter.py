"""Excel (.xlsx) and CSV (.csv) adapters with header-aware masking and formula preservation."""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

import openpyxl

from ..engine import MaskEngine, MaskResult, ReplacementRecord
from ..scaler import scale_numeric_cell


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


def _merge_records(records_map: dict[tuple[str, str, str], int], recs: list[ReplacementRecord]) -> None:
    for r in recs:
        key = (r.category, r.original, r.token)
        records_map[key] = records_map.get(key, 0) + r.count


def mask_xlsx_file(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    scale: bool = True,
    header_row: int = 1,
    extra_scale_cols: list[str] | None = None,
    preview: bool = False,
) -> MaskResult:
    wb = openpyxl.load_workbook(input_path, data_only=False)
    records_map: dict[tuple[str, str, str], int] = {}
    scaled_count = 0

    for ws in wb.worksheets:
        if ws.max_row < header_row:
            continue
        headers = [ws.cell(row=header_row, column=c).value or "" for c in range(1, ws.max_column + 1)]
        entity_cols, price_cols = classify_headers(headers, engine.column_rules, extra_scale_cols)

        for r in range(header_row + 1, ws.max_row + 1):
            for c in range(1, ws.max_column + 1):
                cell = ws.cell(row=r, column=c)
                val = cell.value
                if val is None or val == "":
                    continue

                # Preserve Excel formulas untouched so Excel recalculates automatically
                if isinstance(val, str) and val.startswith("="):
                    continue

                col_idx = c - 1
                if col_idx in entity_cols and isinstance(val, str):
                    cat = entity_cols[col_idx]
                    tok = engine.vault.get_or_create_token(cat, val)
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
    header_row: int = 1,
    extra_scale_cols: list[str] | None = None,
    preview: bool = False,
) -> MaskResult:
    wb = openpyxl.load_workbook(input_path, data_only=False)
    records_map: dict[tuple[str, str, str], int] = {}
    unscaled_count = 0

    for ws in wb.worksheets:
        if ws.max_row < header_row:
            continue
        headers = [ws.cell(row=header_row, column=c).value or "" for c in range(1, ws.max_column + 1)]
        _, price_cols = classify_headers(headers, engine.column_rules, extra_scale_cols)

        for r in range(header_row + 1, ws.max_row + 1):
            for c in range(1, ws.max_column + 1):
                cell = ws.cell(row=r, column=c)
                val = cell.value
                if val is None or val == "":
                    continue
                if isinstance(val, str) and val.startswith("="):
                    continue

                col_idx = c - 1
                if col_idx in price_cols and unscale and isinstance(val, (int, float)) and not isinstance(val, bool):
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
    header_row: int = 1,
    extra_scale_cols: list[str] | None = None,
    preview: bool = False,
) -> MaskResult:
    with input_path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))

    records_map: dict[tuple[str, str, str], int] = {}
    scaled_count = 0

    if len(rows) >= header_row:
        headers = rows[header_row - 1]
        entity_cols, price_cols = classify_headers(headers, engine.column_rules, extra_scale_cols)

        for r_idx in range(header_row, len(rows)):
            row = rows[r_idx]
            for c_idx, val in enumerate(row):
                if not val or val.startswith("="):
                    continue
                if c_idx in entity_cols:
                    cat = entity_cols[c_idx]
                    tok = engine.vault.get_or_create_token(cat, val)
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
    header_row: int = 1,
    extra_scale_cols: list[str] | None = None,
    preview: bool = False,
) -> MaskResult:
    with input_path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))

    records_map: dict[tuple[str, str, str], int] = {}
    unscaled_count = 0

    if len(rows) >= header_row:
        headers = rows[header_row - 1]
        _, price_cols = classify_headers(headers, engine.column_rules, extra_scale_cols)

        for r_idx in range(header_row, len(rows)):
            row = rows[r_idx]
            for c_idx, val in enumerate(row):
                if not val or val.startswith("="):
                    continue
                if c_idx in price_cols and unscale:
                    num = _try_parse_number(val)
                    if num is not None:
                        row[c_idx] = str(scale_numeric_cell(num, engine.vault.scale_factor, inverse=True))
                        unscaled_count += 1
                        continue
                res = engine.unmask_text(val, unscale=unscale)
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
