"""Session vault for reversible token mappings and proportional scale factors."""

from __future__ import annotations

import json
import os
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import get_sessions_dir

_VALID_SESSION_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def generate_scale_factor() -> float:
    rng = secrets.SystemRandom()
    if rng.choice([True, False]):
        val = rng.uniform(0.35, 0.82)
    else:
        val = rng.uniform(1.18, 2.85)
    return round(val, 6)


def sanitize_session_id(session_id: str) -> str:
    cleaned = session_id.strip()
    if not cleaned or not _VALID_SESSION_RE.match(cleaned):
        raise ValueError(f"Invalid session ID '{session_id}'. Use letters, digits, '.', '_', or '-'.")
    return cleaned


@dataclass
class Vault:
    session_id: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"))
    scale_factor: float = field(default_factory=generate_scale_factor)
    counters: dict[str, int] = field(default_factory=dict)
    forward: dict[str, str] = field(default_factory=dict)
    reverse: dict[str, str] = field(default_factory=dict)

    @property
    def path(self) -> Path:
        return get_sessions_dir() / f"{self.session_id}.json"

    @classmethod
    def load(cls, session_id: str, create_if_missing: bool = True) -> "Vault":
        sid = sanitize_session_id(session_id)
        path = get_sessions_dir() / f"{sid}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(
                session_id=data.get("session_id", sid),
                created_at=data.get("created_at", datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")),
                scale_factor=float(data.get("scale_factor", generate_scale_factor())),
                counters={str(k).upper(): int(v) for k, v in (data.get("counters") or {}).items()},
                forward={str(k): str(v) for k, v in (data.get("forward") or {}).items()},
                reverse={str(k): str(v) for k, v in (data.get("reverse") or {}).items()},
            )
        if not create_if_missing:
            raise FileNotFoundError(f"Session vault '{sid}' does not exist.")
        vault = cls(session_id=sid)
        vault.save()
        return vault

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "session_id": self.session_id,
            "created_at": self.created_at,
            "scale_factor": self.scale_factor,
            "counters": self.counters,
            "forward": self.forward,
            "reverse": self.reverse,
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def _norm(text: str) -> str:
        return " ".join(text.split()).casefold()

    def get_or_create_token(
        self,
        category: str,
        raw_value: str,
        canonical: str | None = None,
        aliases: list[str] | None = None,
    ) -> str:
        cat = category.strip().upper()
        display = (canonical or raw_value).strip()
        norm_raw = self._norm(raw_value)
        norm_display = self._norm(display)

        token = self.forward.get(norm_raw) or self.forward.get(norm_display)
        if token is None:
            next_num = self.counters.get(cat, 0) + 1
            self.counters[cat] = next_num
            token = f"[{cat}_{next_num:02d}]"
            self.reverse[token] = display

        self.forward[norm_raw] = token
        self.forward[norm_display] = token
        for alias in aliases or []:
            norm_a = self._norm(alias)
            if norm_a:
                self.forward[norm_a] = token

        return token

    def lookup_reverse(self, token: str) -> str | None:
        return self.reverse.get(token)


def list_sessions() -> list[Vault]:
    sessions: list[Vault] = []
    for p in sorted(get_sessions_dir().glob("*.json")):
        try:
            sessions.append(Vault.load(p.stem, create_if_missing=False))
        except Exception:
            continue
    return sessions


def purge_session(session_id: str) -> bool:
    sid = sanitize_session_id(session_id)
    path = get_sessions_dir() / f"{sid}.json"
    if path.exists():
        path.unlink()
        return True
    return False
