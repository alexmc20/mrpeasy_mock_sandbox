"""Inventory rows matching MRPeasy OpenAPI InventoryItem / InventorySummary."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from server.database import ManufacturingOrder, StockItem, StockLot
from server.mrp_data import item_mrp_sections
from server.schemas import LOT_STATUS_RECEIVED, STATUS_IN_PROGRESS


def _money_str(value: float) -> str:
    return f"{float(value):.2f}"


def _float_cell(val: object, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(str(val).replace(",", "").strip())
    except ValueError:
        return default


def _wip_from_mrp(item: StockItem, mo_wip: float) -> tuple[float, float]:
    """
    Prefer WIP from manufacturing orders; if zero, use WIP Quantity / WIP Cost
    from imported inventory snapshot, then articles 'Work in progress'.
    """
    if mo_wip > 0:
        cost = mo_wip * float(item.avg_cost or 0.0)
        return float(mo_wip), cost
    _, inv = item_mrp_sections(item)
    if inv:
        wq = inv.get("WIP Quantity")
        if wq not in (None, ""):
            q = _float_cell(wq, 0.0)
            wc_raw = inv.get("WIP Cost")
            if wc_raw not in (None, ""):
                return q, _float_cell(wc_raw, q * float(item.avg_cost or 0.0))
            return q, q * float(item.avg_cost or 0.0)
    art, _ = item_mrp_sections(item)
    if art:
        w = art.get("Work in progress")
        if w not in (None, ""):
            q = _float_cell(w, 0.0)
            return q, q * float(item.avg_cost or 0.0)
    return 0.0, 0.0


def _inventory_rows(db: Session) -> list[tuple[StockItem, float, float, float]]:
    """Returns (item, on_hand_qty, total_cost_numeric, wip_qty) per stock item."""
    wip_sq = (
        select(
            ManufacturingOrder.article_id.label("article_id"),
            func.coalesce(func.sum(ManufacturingOrder.quantity), 0.0).label("wip_qty"),
        )
        .where(ManufacturingOrder.status == STATUS_IN_PROGRESS)
        .group_by(ManufacturingOrder.article_id)
        .subquery()
    )

    lot_sq = (
        select(
            StockLot.article_id.label("article_id"),
            func.coalesce(func.sum(StockLot.quantity), 0.0).label("on_hand_qty"),
            func.coalesce(
                func.sum(
                    StockLot.quantity * func.coalesce(StockLot.unit_cost, StockItem.avg_cost, 0.0),
                ),
                0.0,
            ).label("total_cost_val"),
        )
        .select_from(StockLot)
        .join(StockItem, StockItem.article_id == StockLot.article_id)
        .where(StockLot.status == LOT_STATUS_RECEIVED)
        .group_by(StockLot.article_id)
        .subquery()
    )

    rows = (
        db.query(
            StockItem,
            func.coalesce(lot_sq.c.on_hand_qty, 0.0).label("on_hand_qty"),
            func.coalesce(lot_sq.c.total_cost_val, 0.0).label("total_cost_val"),
            func.coalesce(wip_sq.c.wip_qty, 0.0).label("wip_qty"),
        )
        .outerjoin(lot_sq, lot_sq.c.article_id == StockItem.article_id)
        .outerjoin(wip_sq, wip_sq.c.article_id == StockItem.article_id)
        .order_by(StockItem.article_id.asc())
        .all()
    )
    return [(row[0], float(row[1]), float(row[2]), float(row[3])) for row in rows]


def inventory_item_dict(
    item: StockItem,
    on_hand_qty: float,
    total_cost_val: float,
    wip_qty: float,
) -> dict[str, Any]:
    avg = (total_cost_val / on_hand_qty) if on_hand_qty > 0 else float(item.avg_cost or 0.0)
    wip_q, wip_c = _wip_from_mrp(item, float(wip_qty))
    return {
        "article_id": item.article_id,
        "product_id": item.article_id,
        "product_code": item.code,
        "product_title": item.title,
        "group_code": item.group_code or "",
        "group_title": item.group_title or "",
        "quantity": float(on_hand_qty),
        "total_cost": _money_str(total_cost_val),
        "avg_cost": _money_str(avg),
        "wip_quantity": float(wip_q) if wip_q else None,
        "wip_cost": _money_str(wip_c) if wip_q else None,
    }


def list_inventory_items(db: Session) -> list[dict[str, Any]]:
    return [inventory_item_dict(item, q, tc, wq) for item, q, tc, wq in _inventory_rows(db)]


def get_inventory_item_dict(db: Session, article_id: int) -> dict[str, Any] | None:
    for item, q, tc, wq in _inventory_rows(db):
        if item.article_id == article_id:
            return inventory_item_dict(item, q, tc, wq)
    return None


def inventory_summary_dict(db: Session) -> dict[str, Any]:
    rows = _inventory_rows(db)
    qty = sum(r[1] for r in rows)
    total_cost_val = sum(r[2] for r in rows)
    wip_q = 0.0
    wip_cost_val = 0.0
    for item, _on_hand, _tc, mo_wip in rows:
        wq, wc = _wip_from_mrp(item, float(mo_wip))
        wip_q += wq
        wip_cost_val += wc
    return {
        "quantity": float(qty),
        "cost": _money_str(total_cost_val),
        "wip_quantity": float(wip_q),
        "wip_cost": _money_str(wip_cost_val),
    }
