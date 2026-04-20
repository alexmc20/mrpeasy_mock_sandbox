from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from server.auth import require_basic_auth
from server.database import StockItem, StockLot, get_db
from server.schemas import LOT_STATUS_RECEIVED

router = APIRouter(prefix="/items", tags=["Stock items"], dependencies=[Depends(require_basic_auth)])

_UNIT_IDS: dict[str, int] = {"pcs": 1, "kg": 2, "m": 3, "ea": 4}


def _unit_id_for(unit: str) -> int:
    key = unit.strip().lower()
    if key in _UNIT_IDS:
        return _UNIT_IDS[key]
    return abs(hash(key)) % 9000 + 1000


def _wildcard_to_like_pattern(value: str) -> str:
    """MRPEasy-style `*` wildcards; otherwise substring match."""
    value = value.strip()
    if not value:
        return "%"
    if "*" in value:
        return value.replace("*", "%")
    return f"%{value}%"


def _item_payload(
    item: StockItem,
    in_stock: float,
    available: float,
) -> dict[str, Any]:
    booked = max(in_stock - available, 0.0)
    return {
        "article_id": item.article_id,
        "product_id": item.article_id,
        "deleted": False,
        "code": item.code,
        "title": item.title,
        "icon": None,
        "unit_id": _unit_id_for(item.unit),
        "group_id": 0,
        "group_code": "",
        "group_title": "",
        "is_raw": False,
        "selling_price": None,
        "avg_cost": None,
        "in_stock": float(in_stock),
        "available": float(available),
        "booked": float(booked),
        "expected_total": 0.0,
        "expected_available": 0.0,
        "expected_booked": 0.0,
        "min_quantity": None,
        "standalone_mo": False,
        "tiered_prices": None,
        "revision": "",
        "quality_control": False,
        "onhold_period": None,
        "serials": False,
        "shelf_life": None,
        "parameters": [],
        "purchase_terms": [],
    }


def _aggregates_subquery(db: Session):
    return (
        db.query(
            StockLot.article_id.label("article_id"),
            func.coalesce(func.sum(StockLot.quantity), 0.0).label("in_stock"),
            func.coalesce(func.sum(StockLot.available), 0.0).label("available"),
        )
        .filter(StockLot.status == LOT_STATUS_RECEIVED)
        .group_by(StockLot.article_id)
        .subquery()
    )


@router.get("")
def list_items(
    db: Session = Depends(get_db),
    code: str | None = Query(default=None),
    title: str | None = Query(default=None),
    article_id: int | None = Query(default=None),
    product_id: int | None = Query(default=None),
) -> list[dict[str, Any]]:
    """
    List stock items (MRPEasy OpenAPI: GET /items).
    Supports a subset of filters used by the mock and common clients.
    """
    agg = _aggregates_subquery(db)
    q = (
        db.query(StockItem, func.coalesce(agg.c.in_stock, 0.0), func.coalesce(agg.c.available, 0.0))
        .outerjoin(agg, StockItem.article_id == agg.c.article_id)
    )

    if article_id is not None:
        q = q.filter(StockItem.article_id == article_id)
    if product_id is not None:
        q = q.filter(StockItem.article_id == product_id)
    if code is not None and code.strip():
        q = q.filter(StockItem.code.ilike(_wildcard_to_like_pattern(code)))
    if title is not None and title.strip():
        q = q.filter(StockItem.title.ilike(_wildcard_to_like_pattern(title)))

    rows = q.order_by(StockItem.article_id.asc()).all()
    return [_item_payload(item, float(in_stock), float(available)) for item, in_stock, available in rows]


@router.get("/{item_id}")
def get_item(item_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Get one stock item by article_id (MRPEasy OpenAPI: GET /items/{id})."""
    agg = _aggregates_subquery(db)
    row = (
        db.query(StockItem, func.coalesce(agg.c.in_stock, 0.0), func.coalesce(agg.c.available, 0.0))
        .outerjoin(agg, StockItem.article_id == agg.c.article_id)
        .filter(StockItem.article_id == item_id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    item, in_stock, available = row
    return _item_payload(item, float(in_stock), float(available))
