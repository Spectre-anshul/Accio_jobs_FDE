"""Brand settings loader (brands.yaml)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from app.config import settings

PATH = Path(__file__).with_name("brands.yaml")


@lru_cache(maxsize=1)
def _load() -> dict:
    try:
        return yaml.safe_load(PATH.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return {}


def brand_config(name: str | None) -> dict:
    data = _load()
    base = dict(data.get("default") or {})
    base.setdefault("allowed_actions", ["reattempt", "address", "prepaid", "rto"])
    base.setdefault("languages", ["en", "hinglish", "hi", "ta"])
    base.setdefault("tone", "friendly")
    base.setdefault("ops_contact", settings.ops_contact)
    for k, v in (data.get("brands") or {}).items():
        if name and k.strip().lower() == name.strip().lower():
            base.update(v or {})
            break
    return base
