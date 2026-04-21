"""Parse merged MRP CSV JSON stored on `StockItem.mrp_data`."""

from __future__ import annotations

import json
from typing import Any

from server.database import StockItem


def item_mrp_sections(item: StockItem) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if not item.mrp_data:
        return None, None
    try:
        blob = json.loads(item.mrp_data)
    except json.JSONDecodeError:
        return None, None
    if not isinstance(blob, dict):
        return None, None
    art = blob.get("articles")
    inv = blob.get("inventory")
    return (
        art if isinstance(art, dict) else None,
        inv if isinstance(inv, dict) else None,
    )


def merge_mrp_blob(existing: str | None, *, articles: dict | None = None, inventory: dict | None = None) -> str:
    base: dict[str, Any] = {}
    if existing:
        try:
            parsed = json.loads(existing)
            if isinstance(parsed, dict):
                base = parsed
        except json.JSONDecodeError:
            pass
    if articles is not None:
        base["articles"] = articles
    if inventory is not None:
        base["inventory"] = inventory
    return json.dumps(base, ensure_ascii=False)
