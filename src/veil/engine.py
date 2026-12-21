"""Core 4-pass masking and reversible unmasking engine."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import load_entities, load_patterns
from .scaler import scale_text_currencies
from .vault import Vault

TOKEN_SPAN_RE = re.compile(r"(\[[A-Z_]+_\d{2,}\])")


@dataclass
class ReplacementRecord:
    category: str
    original: str
    token: str
    count: int = 1


@dataclass
class MaskResult:
    text: str
    replacements: list[ReplacementRecord] = field(default_factory=list)
    scaled_count: int = 0
    scale_factor: float = 1.0


def _replace_outside_tokens(
    text: str,
    pattern: re.Pattern[str],
    repl_fn: Callable[[re.Match[str]], str],
) -> str:
    """Apply regex substitution only to segments outside existing [TOKEN_NN] spans."""
    if not text:
        return text
    parts = TOKEN_SPAN_RE.split(text)
    for idx in range(0, len(parts), 2):
        if parts[idx]:
            parts[idx] = pattern.sub(repl_fn, parts[idx])
    return "".join(parts)


class MaskEngine:
    def __init__(
        self,
        vault: Vault,
        entities: dict[str, list[dict[str, Any]]] | None = None,
        patterns_cfg: dict[str, Any] | None = None,
    ) -> None:
        self.vault = vault
        self.entities = entities if entities is not None else load_entities()
        self.patterns_cfg = patterns_cfg if patterns_cfg is not None else load_patterns()

    @property
    def column_rules(self) -> dict[str, Any]:
        return self.patterns_cfg.get("column_rules", {})

    def mask_text(self, text: str, scale: bool = True) -> MaskResult:
        if not text:
            return MaskResult(text=text, scale_factor=self.vault.scale_factor)

        working = text
        counts: dict[tuple[str, str, str], int] = {}

        def _record(category: str, original: str, token: str) -> None:
            key = (category, original, token)
            counts[key] = counts.get(key, 0) + 1

        # Pass 1: Custom dictionary entities (longest-first, case-insensitive)
        dict_terms: list[tuple[str, str, str, list[str]]] = []
        for cat, entries in self.entities.items():
            for entry in entries:
                canonical = entry["canonical"]
                aliases = entry.get("aliases", [])
                all_names = [canonical, *aliases]
                for term in all_names:
                    if term:
                        dict_terms.append((term, cat, canonical, aliases))

        dict_terms.sort(key=lambda item: len(item[0]), reverse=True)
        for term, cat, canonical, aliases in dict_terms:
            pat = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)

            def _sub_dict(match: re.Match[str], _cat: str = cat, _can: str = canonical, _al: list[str] = aliases) -> str:
                tok = self.vault.get_or_create_token(_cat, match.group(0), canonical=_can, aliases=_al)
                _record(_cat, match.group(0), tok)
                return tok

            working = _replace_outside_tokens(working, pat, _sub_dict)

        # Pass 2: Existing session vault entries (propagates entities discovered in tables/other files)
        vault_terms = sorted(self.vault.forward.items(), key=lambda kv: len(kv[0]), reverse=True)
        for norm_term, token in vault_terms:
            if not norm_term or len(norm_term) < 2:
                continue
            pat = re.compile(rf"(?<!\w){re.escape(norm_term)}(?!\w)", re.IGNORECASE)
            cat = token.strip("[]").rsplit("_", 1)[0]

            def _sub_vault(match: re.Match[str], _cat: str = cat, _tok: str = token) -> str:
                _record(_cat, match.group(0), _tok)
                return _tok

            working = _replace_outside_tokens(working, pat, _sub_vault)

        # Pass 3: Regex patterns (EMAIL, PHONE, NPWP_NIK, BATCH, SKU, etc.)
        for cat, spec in (self.patterns_cfg.get("patterns") or {}).items():
            regex_str = spec.get("regex") if isinstance(spec, dict) else str(spec)
            if not regex_str:
                continue
            pat = re.compile(regex_str)
            cat_upper = str(cat).strip().upper()

            def _sub_regex(match: re.Match[str], _cat: str = cat_upper) -> str:
                raw = match.group(0)
                tok = self.vault.get_or_create_token(_cat, raw)
                _record(_cat, raw, tok)
                return tok

            working = _replace_outside_tokens(working, pat, _sub_regex)

        # Pass 4: Proportional currency scaling
        scaled_count = 0
        if scale:
            working, scaled_count = scale_text_currencies(working, self.vault.scale_factor, inverse=False)

        records = [
            ReplacementRecord(category=cat, original=orig, token=tok, count=cnt)
            for (cat, orig, tok), cnt in counts.items()
        ]
        return MaskResult(
            text=working,
            replacements=records,
            scaled_count=scaled_count,
            scale_factor=self.vault.scale_factor,
        )

    def unmask_text(self, text: str, unscale: bool = True) -> MaskResult:
        if not text:
            return MaskResult(text=text, scale_factor=self.vault.scale_factor)

        working = text
        counts: dict[tuple[str, str, str], int] = {}

        # Restore tokens longest-first
        for token, original in sorted(self.vault.reverse.items(), key=lambda kv: len(kv[0]), reverse=True):
            if token in working:
                occurrences = working.count(token)
                working = working.replace(token, original)
                cat = token.strip("[]").rsplit("_", 1)[0]
                counts[(cat, token, original)] = counts.get((cat, token, original), 0) + occurrences

        # Unscale currency strings
        unscaled_count = 0
        if unscale:
            working, unscaled_count = scale_text_currencies(working, self.vault.scale_factor, inverse=True)

        records = [
            ReplacementRecord(category=cat, original=tok, token=orig, count=cnt)
            for (cat, tok, orig), cnt in counts.items()
        ]
        return MaskResult(
            text=working,
            replacements=records,
            scaled_count=unscaled_count,
            scale_factor=self.vault.scale_factor,
        )
