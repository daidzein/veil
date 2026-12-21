"""Configuration and path resolution for veil."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import yaml

DEFAULT_ENTITIES: dict[str, Any] = {
    "entities": {
        "COMPANY": [],
        "CLIENT": [],
        "SUPPLIER": [],
        "PRODUCT": [],
        "PERSON": [],
    }
}

DEFAULT_PATTERNS: dict[str, Any] = {
    "patterns": {
        "EMAIL": {"regex": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"},
        "PHONE": {"regex": r"(?<!\d)(?:\+62|62|0)8[1-9][0-9\-\s]{7,12}(?!\d)"},
        "NPWP_NIK": {"regex": r"\b(?:\d{2}\.\d{3}\.\d{3}\.\d-\d{3}\.\d{3}|\d{16})\b"},
        "BATCH": {"regex": r"\b(?:[A-Z]{2}\d{6}|LOT[-_ ]?[A-Z0-9]{4,12})\b"},
        "SKU": {"regex": r"\bSKU[-_ ]?[A-Z0-9]{3,12}\b"},
    },
    "column_rules": {
        "entity_columns": {
            "CLIENT": ["customer", "client", "buyer", "pembeli", "pelanggan"],
            "SUPPLIER": ["supplier", "vendor", "pemasok", "manufacturer", "pabrik"],
            "PRODUCT": ["product", "nama barang", "item name", "material", "label", "produk"],
            "SKU": ["sku", "item code", "material code", "kode barang", "kode"],
            "BATCH": ["batch", "lot", "no batch", "batch no", "lot no"],
            "PERSON": ["pic", "contact", "sales", "qa", "nama", "person"],
        },
        "price_columns": [
            "price",
            "harga",
            "cost",
            "biaya",
            "amount",
            "total",
            "nilai",
            "subtotal",
            "unit price",
            "harga satuan",
            "idr",
            "usd",
            "rp",
        ],
    },
}


def get_veil_home() -> Path:
    env_home = os.environ.get("VEIL_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".veil").resolve()


def _repo_config_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "config"


def ensure_veil_dirs() -> Path:
    home = get_veil_home()
    cfg_dir = home / "config"
    sessions_dir = home / "sessions"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    sessions_dir.mkdir(parents=True, exist_ok=True)

    repo_cfg = _repo_config_dir()
    entities_dst = cfg_dir / "entities.yaml"
    patterns_dst = cfg_dir / "patterns.yaml"

    if not entities_dst.exists():
        repo_entities = repo_cfg / "entities.yaml"
        if repo_entities.exists():
            shutil.copy2(repo_entities, entities_dst)
        else:
            entities_dst.write_text(yaml.safe_dump(DEFAULT_ENTITIES, sort_keys=False), encoding="utf-8")

    if not patterns_dst.exists():
        repo_patterns = repo_cfg / "patterns.yaml"
        if repo_patterns.exists():
            shutil.copy2(repo_patterns, patterns_dst)
        else:
            patterns_dst.write_text(yaml.safe_dump(DEFAULT_PATTERNS, sort_keys=False), encoding="utf-8")

    return home


def get_entities_path() -> Path:
    return ensure_veil_dirs() / "config" / "entities.yaml"


def get_patterns_path() -> Path:
    return ensure_veil_dirs() / "config" / "patterns.yaml"


def get_sessions_dir() -> Path:
    return ensure_veil_dirs() / "sessions"


# Plural / lowercase / Indonesian spellings users commonly type for the canonical categories
_CATEGORY_SYNONYMS: dict[str, str] = {
    "COMPANIES": "COMPANY",
    "CLIENTS": "CLIENT",
    "CUSTOMER": "CLIENT",
    "CUSTOMERS": "CLIENT",
    "SUPPLIERS": "SUPPLIER",
    "VENDOR": "SUPPLIER",
    "VENDORS": "SUPPLIER",
    "PRODUCTS": "PRODUCT",
    "PERSONS": "PERSON",
    "PEOPLE": "PERSON",
}
_CANONICAL_KEYS = ("canonical", "name", "value", "term")
_KNOWN_CATEGORIES = frozenset(DEFAULT_ENTITIES["entities"])


def _normalize_category(cat: Any) -> str:
    cat_upper = str(cat).strip().upper().replace(" ", "_").replace("-", "_")
    return _CATEGORY_SYNONYMS.get(cat_upper, cat_upper)


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if v is not None and str(v).strip()]
    text = str(value).strip()
    return [text] if text else []


def _normalize_entries(entries: Any) -> list[dict[str, Any]]:
    """Accept every reasonable YAML shape for a category's entries.

    - ``CLIENT: PT Alpha``                         (single string - NOT iterated char by char)
    - ``CLIENT: [PT Alpha, PT Beta]``              (list of strings)
    - ``CLIENT: [{canonical|name: .., aliases: ..}]``  (aliases may be a list or a single string)
    - ``CLIENT: {PT Alpha: [Alpha], PT Beta: }``   (mapping canonical -> aliases)
    """
    out: list[dict[str, Any]] = []
    if entries is None:
        return out
    if isinstance(entries, dict):
        if any(k in entries for k in _CANONICAL_KEYS):
            entries = [entries]
        else:
            entries = [{"canonical": k, "aliases": v} for k, v in entries.items()]
    elif not isinstance(entries, (list, tuple)):
        entries = [entries]

    for item in entries:
        if item is None:
            continue
        if isinstance(item, dict):
            canonical = next((item[k] for k in _CANONICAL_KEYS if item.get(k) not in (None, "")), None)
            if canonical is None and len(item) == 1:
                # - PT Alpha: [Alpha, PA]
                (canonical, aliases_raw), = item.items()
            else:
                aliases_raw = item.get("aliases", item.get("alias"))
            if canonical is None or not str(canonical).strip():
                continue
            canonical_s = str(canonical).strip()
            aliases = [a for a in _as_str_list(aliases_raw) if a.casefold() != canonical_s.casefold()]
            out.append({"canonical": canonical_s, "aliases": aliases})
        else:
            text = str(item).strip()
            if text:
                out.append({"canonical": text, "aliases": []})
    return out


def _parse_entities_file(path: Path) -> dict[str, list[dict[str, Any]]]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
    if not isinstance(data, dict):
        return {}
    raw = data.get("entities")
    if not isinstance(raw, dict):
        raw = {}
    # Also accept categories written at the YAML root (forgotten / mis-indented "entities:" key)
    raw = dict(raw)
    for key, val in data.items():
        if key == "entities" or not isinstance(key, str):
            continue
        if _normalize_category(key) in _KNOWN_CATEGORIES:
            raw.setdefault(key, val)

    normalized: dict[str, list[dict[str, Any]]] = {}
    for cat, entries in raw.items():
        _merge_into(normalized, _normalize_category(cat), _normalize_entries(entries))
    return normalized


def _merge_into(
    target: dict[str, list[dict[str, Any]]],
    cat: str,
    entries: list[dict[str, Any]],
) -> None:
    bucket = target.setdefault(cat, [])
    for entry in entries:
        existing = next((e for e in bucket if e["canonical"].casefold() == entry["canonical"].casefold()), None)
        if existing is None:
            bucket.append({"canonical": entry["canonical"], "aliases": list(entry["aliases"])})
            continue
        known = {a.casefold() for a in existing["aliases"]}
        for alias in entry["aliases"]:
            if alias.casefold() not in known:
                existing["aliases"].append(alias)
                known.add(alias.casefold())


def _load_user_entities() -> dict[str, list[dict[str, Any]]]:
    return _parse_entities_file(get_entities_path())


def load_entities() -> dict[str, list[dict[str, Any]]]:
    """Load dictionary entities from ~/.veil/config/entities.yaml merged with the repo's config/entities.yaml.

    The runtime file is only seeded from the repo template once (on first run), so names that a user
    later adds to the repo's ``config/entities.yaml`` (as that file's header instructs) used to be
    silently ignored. Both files are now honoured; entries are de-duplicated case-insensitively.
    """
    normalized = _load_user_entities()
    repo_file = _repo_config_dir() / "entities.yaml"
    try:
        same_file = repo_file.exists() and repo_file.resolve() == get_entities_path().resolve()
    except OSError:
        same_file = False
    if repo_file.exists() and not same_file:
        try:
            repo_entities = _parse_entities_file(repo_file)
        except (OSError, yaml.YAMLError):
            repo_entities = {}
        for cat, entries in repo_entities.items():
            _merge_into(normalized, cat, entries)
    return normalized


def save_entities(entities: dict[str, list[dict[str, Any]]]) -> None:
    path = get_entities_path()
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump({"entities": entities}, sort_keys=False, allow_unicode=True), encoding="utf-8")
    os.replace(tmp, path)


def add_entity(category: str, canonical: str, aliases: list[str] | None = None) -> dict[str, Any]:
    cat = category.strip().upper()
    canonical_clean = canonical.strip()
    alias_list = [a.strip() for a in (aliases or []) if a.strip() and a.strip().casefold() != canonical_clean.casefold()]

    # Only rewrite the user's own file (never fold the repo template into it)
    entities = _load_user_entities()
    cat = _normalize_category(cat)
    entities.setdefault(cat, [])

    for entry in entities[cat]:
        if entry["canonical"].casefold() == canonical_clean.casefold():
            existing_cf = {a.casefold() for a in entry["aliases"]}
            for a in alias_list:
                if a.casefold() not in existing_cf:
                    entry["aliases"].append(a)
                    existing_cf.add(a.casefold())
            save_entities(entities)
            return entry

    new_entry = {"canonical": canonical_clean, "aliases": alias_list}
    entities[cat].append(new_entry)
    save_entities(entities)
    return new_entry


def load_patterns() -> dict[str, Any]:
    data = yaml.safe_load(get_patterns_path().read_text(encoding="utf-8")) or {}
    return {
        "patterns": data.get("patterns", DEFAULT_PATTERNS["patterns"]),
        "column_rules": data.get("column_rules", DEFAULT_PATTERNS["column_rules"]),
    }


def get_active_session_id() -> str:
    active_file = ensure_veil_dirs() / "active_session.txt"
    if active_file.exists():
        val = active_file.read_text(encoding="utf-8").strip()
        if val:
            return val
    return "default"


def set_active_session_id(session_id: str) -> None:
    active_file = ensure_veil_dirs() / "active_session.txt"
    active_file.write_text(session_id.strip(), encoding="utf-8")
