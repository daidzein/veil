"""Word (.docx) adapter.

Masks every story part of the package (body, all header/footer variants incl. first-page and even-page,
footnotes, endnotes, comments) and every paragraph inside it - including paragraphs in tables, content
controls (w:sdt), text boxes and hyperlinks, which python-docx's ``doc.paragraphs`` / ``para.runs`` do
not expose. Text split across runs is reassembled per paragraph, transformed once, and written back
into the original runs so hyperlinks, images, fields and formatting survive.
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Callable

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from lxml import etree

from ..engine import MaskEngine, MaskResult, ReplacementRecord

_W_P = qn("w:p")
_W_R = qn("w:r")
_W_RPR = qn("w:rPr")
_W_T = qn("w:t")
_W_TAB = qn("w:tab")
_W_BR = qn("w:br")
_W_CR = qn("w:cr")
_W_NBH = qn("w:noBreakHyphen")
_W_DELTEXT = qn("w:delText")
_W_TYPE = qn("w:type")
_XML_SPACE = qn("xml:space")

# Inline wrappers whose runs belong to the enclosing paragraph's visible text
_RUN_CONTAINERS = frozenset(
    qn(t)
    for t in (
        "w:hyperlink",
        "w:ins",
        "w:smartTag",
        "w:fldSimple",
        "w:sdt",
        "w:sdtContent",
        "w:customXml",
        "w:moveTo",
        "w:dir",
        "w:bdo",
    )
)

_STORY_PART_RE = re.compile(r"^/word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml$")
_UNIT_RE = re.compile(r"\[[A-Z_]+_\d{2,}\]|\w+|\s|[^\w\s]")

Transform = Callable[[str], MaskResult]
Records = dict[tuple[str, str, str], int]


def _is_text_br(el) -> bool:
    return el.get(_W_TYPE) in (None, "textWrapping")


def _is_text_child(el) -> bool:
    tag = el.tag
    return tag in (_W_T, _W_TAB, _W_CR, _W_NBH) or (tag == _W_BR and _is_text_br(el))


def _paragraph_runs(p) -> list:
    """Runs whose text is part of this paragraph (not runs of nested text-box paragraphs)."""
    runs: list = []

    def walk(el) -> None:
        for child in el:
            if child.tag == _W_R:
                runs.append(child)
            elif child.tag in _RUN_CONTAINERS:
                walk(child)

    walk(p)
    return runs


def _run_text(r) -> str:
    parts: list[str] = []
    for child in r:
        tag = child.tag
        if tag == _W_T:
            parts.append(child.text or "")
        elif tag == _W_TAB:
            parts.append("\t")
        elif tag == _W_CR or (tag == _W_BR and _is_text_br(child)):
            parts.append("\n")
        elif tag == _W_NBH:
            parts.append("-")
    return "".join(parts)


def _set_run_text(r, text: str) -> None:
    """Replace only the text-bearing children of a run; drawings, fields, rPr etc. are preserved."""
    children = list(r)
    insert_at = None
    for idx, child in enumerate(children):
        if _is_text_child(child):
            if insert_at is None:
                insert_at = idx
            r.remove(child)
    if insert_at is None:
        insert_at = 1 if (children and children[0].tag == _W_RPR) else 0
    # Recompute index against the pruned child list
    insert_at = min(insert_at, len(r))
    for piece in re.split(r"(\t|\n)", text):
        if not piece:
            continue
        if piece == "\t":
            el = OxmlElement("w:tab")
        elif piece == "\n":
            el = OxmlElement("w:br")
        else:
            el = OxmlElement("w:t")
            el.text = piece
            el.set(_XML_SPACE, "preserve")
        r.insert(insert_at, el)
        insert_at += 1


def _distribute(old_texts: list[str], new_full: str) -> list[str]:
    """Split new_full back across runs, aligning unchanged words to their original runs."""
    owner: list[int] = []
    for i, t in enumerate(old_texts):
        owner.extend([i] * len(t))
    old_full = "".join(old_texts)

    old_units = _UNIT_RE.findall(old_full)
    new_units = _UNIT_RE.findall(new_full)
    if "".join(old_units) != old_full or "".join(new_units) != new_full:  # pragma: no cover - defensive
        out = [""] * len(old_texts)
        first = next((i for i, t in enumerate(old_texts) if t), 0)
        out[first] = new_full
        return out

    old_starts: list[int] = []
    pos = 0
    for u in old_units:
        old_starts.append(pos)
        pos += len(u)

    out = [""] * len(old_texts)
    sm = difflib.SequenceMatcher(a=old_units, b=new_units, autojunk=False)
    last_owner = next((i for i, t in enumerate(old_texts) if t), 0)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                start = old_starts[i1 + k]
                for ci, ch in enumerate(old_units[i1 + k]):
                    last_owner = owner[start + ci]
                    out[last_owner] += ch
            continue
        new_text = "".join(new_units[j1:j2])
        if not new_text:
            continue
        if i1 < i2:
            target = owner[old_starts[i1]]
        elif i1 < len(old_units):
            # Pure insertion: attach to preceding run (or the following one at paragraph start)
            target = last_owner if i1 > 0 else owner[old_starts[i1]]
        else:
            target = last_owner
        out[target] += new_text
        last_owner = target
    return out


def _merge(records_map: Records, res: MaskResult) -> None:
    for rec in res.replacements:
        key = (rec.category, rec.original, rec.token)
        records_map[key] = records_map.get(key, 0) + rec.count


def _process_paragraph(p, transform: Transform, records_map: Records) -> int:
    runs = _paragraph_runs(p)
    old_texts = [_run_text(r) for r in runs]
    full = "".join(old_texts)
    if not full.strip():
        return 0
    res = transform(full)
    _merge(records_map, res)
    if res.text != full:
        for r, old, new in zip(runs, old_texts, _distribute(old_texts, res.text)):
            if new != old:
                _set_run_text(r, new)
    return res.scaled_count


def _process_tree(root, transform: Transform, records_map: Records) -> int:
    scaled = 0
    for p in list(root.iter(_W_P)):
        scaled += _process_paragraph(p, transform, records_map)
    # Tracked deletions still carry the original text inside the file
    for dt in list(root.iter(_W_DELTEXT)):
        if dt.text and dt.text.strip():
            res = transform(dt.text)
            _merge(records_map, res)
            dt.text = res.text
    return scaled


def _story_parts(doc):
    seen: set[int] = set()
    for part in doc.part.package.iter_parts():
        if id(part) in seen:
            continue
        seen.add(id(part))
        if _STORY_PART_RE.match(str(part.partname)):
            yield part


def _process_docx(
    input_path: Path,
    output_path: Path,
    transform: Transform,
    scale_factor: float,
    preview: bool = False,
) -> MaskResult:
    doc = Document(str(input_path))
    records_map: Records = {}
    scaled_count = 0

    for part in _story_parts(doc):
        element = getattr(part, "_element", None)
        if element is not None:
            scaled_count += _process_tree(element, transform, records_map)
        else:
            # Parts python-docx does not model (e.g. footnotes/comments in some versions) are raw blobs
            root = parse_xml(part.blob)
            scaled_count += _process_tree(root, transform, records_map)
            part._blob = etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)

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
