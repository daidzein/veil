"""Core 4-pass masking and reversible unmasking engine."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import load_entities, load_patterns
from .scaler import scale_text_currencies
from .vault import Vault

TOKEN_SPAN_RE = re.compile(r"(\[[A-Z_]+_\d{2,}\])")


def normalize_term(text: str) -> str:
    """Case- and whitespace-insensitive key: 'PT  Alpha\\nFood' == 'pt alpha food'."""
    return " ".join(str(text).split()).casefold()


def _term_pattern(term: str) -> str:
    # Any run of whitespace (spaces, NBSP, tabs, line breaks from PDF/Word wrapping) matches any other.
    return r"\s+".join(re.escape(part) for part in term.split())


def _build_alternation(terms) -> re.Pattern[str] | None:
    """Single case-insensitive regex matching any term, longest first, on word boundaries."""
    unique = sorted({t for t in terms if t and t.strip()}, key=len, reverse=True)
    if not unique:
        return None
    body = "|".join(_term_pattern(t) for t in unique)
    return re.compile(rf"(?<!\w)(?:{body})(?!\w)", re.IGNORECASE)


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
        self._dict_lookup: dict[str, tuple[str, str, list[str]]] = {}
        for cat, entries in self.entities.items():
            for entry in entries or []:
                canonical = str(entry.get("canonical") or "").strip()
                if not canonical:
                    continue
                aliases = [str(a).strip() for a in entry.get("aliases", []) or [] if str(a).strip()]
                for term in (canonical, *aliases):
                    self._dict_lookup.setdefault(normalize_term(term), (str(cat).strip().upper(), canonical, aliases))
        self._dict_re = _build_alternation(self._dict_lookup.keys())
        self._vault_re_cache: tuple[int, re.Pattern[str] | None] | None = None

    def lookup_entity(self, value: str) -> tuple[str, str, list[str]] | None:
        """Return (category, canonical, aliases) if value is exactly a configured dictionary name/alias."""
        return self._dict_lookup.get(normalize_term(value))

    def _vault_regex(self) -> re.Pattern[str] | None:
        size = len(self.vault.forward)
        if self._vault_re_cache is None or self._vault_re_cache[0] != size:
            terms = [normalize_term(t) for t in self.vault.forward if len(t.strip()) >= 2]
            self._vault_re_cache = (size, _build_alternation(terms))
        return self._vault_re_cache[1]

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

        # Pass 1: Custom dictionary entities (longest-first, case-insensitive, whitespace-tolerant)
        if self._dict_re is not None:

            def _sub_dict(match: re.Match[str]) -> str:
                raw = match.group(0)
                info = self._dict_lookup.get(normalize_term(raw))
                if info is None:  # pragma: no cover - alternation only matches known terms
                    return raw
                cat, canonical, aliases = info
                tok = self.vault.get_or_create_token(cat, raw, canonical=canonical, aliases=aliases)
                _record(cat, raw, tok)
                return tok

            working = _replace_outside_tokens(working, self._dict_re, _sub_dict)

        # Pass 2: Existing session vault entries (propagates entities discovered in tables/other files)
        vault_re = self._vault_regex()
        if vault_re is not None:

            def _sub_vault(match: re.Match[str]) -> str:
                raw = match.group(0)
                tok = self.vault.forward.get(normalize_term(raw))
                if tok is None:
                    tok = next(
                        (t for k, t in self.vault.forward.items() if normalize_term(k) == normalize_term(raw)),
                        None,
                    )
                if tok is None:  # pragma: no cover
                    return raw
                _record(tok.strip("[]").rsplit("_", 1)[0], raw, tok)
                return tok

            working = _replace_outside_tokens(working, vault_re, _sub_vault)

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
