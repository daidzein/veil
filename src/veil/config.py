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


def load_entities() -> dict[str, list[dict[str, Any]]]:
    data = yaml.safe_load(get_entities_path().read_text(encoding="utf-8")) or {}
    raw = data.get("entities", {})
    normalized: dict[str, list[dict[str, Any]]] = {}
    for cat, entries in raw.items():
        cat_upper = str(cat).strip().upper()
        normalized[cat_upper] = []
        for item in entries or []:
            if isinstance(item, str):
                normalized[cat_upper].append({"canonical": item.strip(), "aliases": []})
            elif isinstance(item, dict) and item.get("canonical"):
                normalized[cat_upper].append(
                    {
                        "canonical": str(item["canonical"]).strip(),
                        "aliases": [str(a).strip() for a in (item.get("aliases") or []) if str(a).strip()],
                    }
                )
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

    entities = load_entities()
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
