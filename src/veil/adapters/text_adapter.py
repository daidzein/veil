"""Plain text and Markdown file adapter."""

from __future__ import annotations

from pathlib import Path

from ..engine import MaskEngine, MaskResult


def mask_text_file(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    scale: bool = True,
    preview: bool = False,
) -> MaskResult:
    content = input_path.read_text(encoding="utf-8")
    result = engine.mask_text(content, scale=scale)
    if not preview:
        output_path.write_text(result.text, encoding="utf-8")
    return result


def unmask_text_file(
    input_path: Path,
    output_path: Path,
    engine: MaskEngine,
    unscale: bool = True,
    preview: bool = False,
) -> MaskResult:
    content = input_path.read_text(encoding="utf-8")
    result = engine.unmask_text(content, unscale=unscale)
    if not preview:
        output_path.write_text(result.text, encoding="utf-8")
    return result
