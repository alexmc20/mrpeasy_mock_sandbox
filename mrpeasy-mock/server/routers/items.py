from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.auth import require_basic_auth
from server.database import ManufacturingOrder, StockItem, StockLot, get_db
from server.mrp_data import item_mrp_sections
from server.schemas import LOT_STATUS_RECEIVED

router = APIRouter(prefix="/items", tags=["Stock items"], dependencies=[Depends(require_basic_auth)])

_UNIT_IDS: dict[str, int] = {"pcs": 1, "kg": 2, "m": 3, "ea": 4}
_UNIT_NAMES_BY_ID: dict[int, str] = {v: k for k, v in _UNIT_IDS.items()}
_ITEM_META_KEYS = {
    "deleted",
    "icon",
    "group_id",
    "is_raw",
    "is_inventory",
    "selling_price",
    "min_quantity",
    "standalone_mo",
    "tiered_prices",
    "revision",
    "quality_control",
    "onhold_period",
    "serials",
    "shelf_life",
    "parameters",
    "purchase_terms",
    "barcode",
    "min_prod_ord_qty",
    "location_id",
    "weight",
    "weight_unit_id",
}


def _unit_id_for(unit: str) -> int:
    key = unit.strip().lower()
    if key in _UNIT_IDS:
        return _UNIT_IDS[key]
    return abs(hash(key)) % 9000 + 1000


def _unit_name_for(unit_id: int) -> str:
    if unit_id in _UNIT_NAMES_BY_ID:
        return _UNIT_NAMES_BY_ID[unit_id]
    return f"u{unit_id}"


def _next_article_id(db: Session) -> int:
    current_max = db.query(func.max(StockItem.article_id)).scalar()
    return int(current_max or 0) + 1


def _generate_item_code(article_id: int) -> str:
    return f"ITEM-{article_id:06d}"


def _wildcard_to_like_pattern(value: str) -> str:
    """MRPEasy-style `*` wildcards; otherwise substring match."""
    value = value.strip()
    if not value:
        return "%"
    if "*" in value:
        return value.replace("*", "%")
    return f"%{value}%"


def _float_mrp(d: dict[str, Any] | None, key: str) -> float:
    if not d:
        return 0.0
    v = d.get(key)
    if v is None or v == "":
        return 0.0
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return 0.0


def _item_meta(item: StockItem) -> dict[str, Any]:
    if not item.mrp_data:
        return {}
    try:
        payload = json.loads(item.mrp_data)
    except json.JSONDecodeError:
        return {}
    if not isinstance(payload, dict):
        return {}
    meta = payload.get("api_item")
    if isinstance(meta, dict):
        return meta
    return {}


def _save_item_meta(item: StockItem, meta: dict[str, Any]) -> None:
    blob: dict[str, Any] = {}
    if item.mrp_data:
        try:
            parsed = json.loads(item.mrp_data)
            if isinstance(parsed, dict):
                blob = parsed
        except json.JSONDecodeError:
            pass
    blob["api_item"] = meta
    item.mrp_data = json.dumps(blob, ensure_ascii=False)


def _item_payload(item: StockItem, in_stock: float, available: float) -> dict[str, Any]:
    booked = max(in_stock - available, 0.0)
    art, _inv = item_mrp_sections(item)
    meta = _item_meta(item)
    g_code = item.group_code or (art.get("Group number") if art else "") or ""
    g_title = item.group_title or (art.get("Group name") if art else "") or ""

    selling_price: Any = None
    if "selling_price" in meta:
        selling_price = meta.get("selling_price")
    elif art and art.get("Selling price") not in (None, ""):
        selling_price = _float_mrp(art, "Selling price")

    min_quantity: Any = meta.get("min_quantity")
    if "min_quantity" not in meta:
        min_q = art.get("Min. quantity for manufacturing") if art else None
        if min_q not in (None, ""):
            try:
                min_quantity = float(str(min_q).replace(",", ""))
            except ValueError:
                min_quantity = None

    standalone = bool(meta.get("standalone_mo", False))
    if "standalone_mo" not in meta and art and art.get("Standalone MO") not in (None, ""):
        try:
            standalone = bool(int(str(art.get("Standalone MO")).strip()))
        except ValueError:
            standalone = False

    payload = {
        "article_id": item.article_id,
        "product_id": item.article_id,
        "deleted": bool(meta.get("deleted", False)),
        "code": item.code,
        "title": item.title,
        "icon": meta.get("icon"),
        "unit_id": _unit_id_for(item.unit),
        "group_id": int(meta.get("group_id", 0) or 0),
        "group_code": g_code,
        "group_title": g_title,
        "is_raw": bool(meta.get("is_raw", False)),
        "is_inventory": bool(meta.get("is_inventory", True)),
        "selling_price": selling_price,
        "avg_cost": float(item.avg_cost or 0.0),
        "in_stock": float(in_stock),
        "available": float(available),
        "booked": float(booked),
        "expected_total": _float_mrp(art, "Expected, total"),
        "expected_available": _float_mrp(art, "Expected, available"),
        "expected_booked": _float_mrp(art, "Expected, booked"),
        "min_quantity": min_quantity,
        "standalone_mo": standalone,
        "tiered_prices": meta.get("tiered_prices"),
        "revision": str(meta.get("revision", "")),
        "quality_control": bool(meta.get("quality_control", False)),
        "onhold_period": meta.get("onhold_period"),
        "serials": bool(meta.get("serials", False)),
        "shelf_life": meta.get("shelf_life"),
        "parameters": meta.get("parameters", []),
        "purchase_terms": meta.get("purchase_terms", []),
    }
    if "barcode" in meta:
        payload["barcode"] = meta.get("barcode")
    if "min_prod_ord_qty" in meta:
        payload["min_prod_ord_qty"] = meta.get("min_prod_ord_qty")
    if "location_id" in meta:
        payload["location_id"] = meta.get("location_id")
    if "weight" in meta:
        payload["weight"] = meta.get("weight")
    if "weight_unit_id" in meta:
        payload["weight_unit_id"] = meta.get("weight_unit_id")
    return payload


def _as_float(v: Any) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _passes_range_filter(value: float | None, lower: float | None, upper: float | None) -> bool:
    if lower is None and upper is None:
        return True
    if value is None:
        return False
    if lower is not None and value < lower:
        return False
    if upper is not None and value > upper:
        return False
    return True


def _selling_price_scalar(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list):
        prices = []
        for row in value:
            if not isinstance(row, dict):
                continue
            p = _as_float(row.get("price"))
            if p is not None:
                prices.append(p)
        if prices:
            return min(prices)
    return None


def _item_matches_filters(
    payload: dict[str, Any],
    *,
    group_id: int | None,
    group_code: str | None,
    group_title: str | None,
    unit_id: int | None,
    barcode: str | None,
    is_raw: bool | None,
    is_inventory: bool | None,
    standalone_mo: bool | None,
    deleted: bool | None,
    selling_price_min: float | None,
    selling_price_max: float | None,
    avg_cost_min: float | None,
    avg_cost_max: float | None,
    in_stock_min: float | None,
    in_stock_max: float | None,
    available_min: float | None,
    available_max: float | None,
    booked_min: float | None,
    booked_max: float | None,
    expected_total_min: float | None,
    expected_total_max: float | None,
    expected_available_min: float | None,
    expected_available_max: float | None,
    expected_booked_min: float | None,
    expected_booked_max: float | None,
    min_quantity_min: float | None,
    min_quantity_max: float | None,
    revision: str | None,
) -> bool:
    if group_id is not None and payload.get("group_id") != group_id:
        return False
    if group_code is not None and group_code.strip():
        val = str(payload.get("group_code", ""))
        if group_code.replace("*", "").strip():
            if group_code.find("*") >= 0:
                # Keep wildcard behavior consistent with other string filters.
                needle = group_code.strip().replace("*", "").lower()
                if needle and needle not in val.lower():
                    return False
            elif group_code.lower() not in val.lower():
                return False
    if group_title is not None and group_title.strip():
        val = str(payload.get("group_title", ""))
        if group_title.replace("*", "").strip():
            if group_title.find("*") >= 0:
                needle = group_title.strip().replace("*", "").lower()
                if needle and needle not in val.lower():
                    return False
            elif group_title.lower() not in val.lower():
                return False
    if unit_id is not None and int(payload.get("unit_id", -1)) != unit_id:
        return False
    if barcode is not None and barcode.strip():
        if barcode.lower() not in str(payload.get("barcode", "")).lower():
            return False
    if is_raw is not None and bool(payload.get("is_raw", False)) != is_raw:
        return False
    if is_inventory is not None and bool(payload.get("is_inventory", True)) != is_inventory:
        return False
    if standalone_mo is not None and bool(payload.get("standalone_mo", False)) != standalone_mo:
        return False
    if deleted is not None and bool(payload.get("deleted", False)) != deleted:
        return False

    if not _passes_range_filter(_selling_price_scalar(payload.get("selling_price")), selling_price_min, selling_price_max):
        return False
    if not _passes_range_filter(_as_float(payload.get("avg_cost")), avg_cost_min, avg_cost_max):
        return False
    if not _passes_range_filter(_as_float(payload.get("in_stock")), in_stock_min, in_stock_max):
        return False
    if not _passes_range_filter(_as_float(payload.get("available")), available_min, available_max):
        return False
    if not _passes_range_filter(_as_float(payload.get("booked")), booked_min, booked_max):
        return False
    if not _passes_range_filter(_as_float(payload.get("expected_total")), expected_total_min, expected_total_max):
        return False
    if not _passes_range_filter(
        _as_float(payload.get("expected_available")),
        expected_available_min,
        expected_available_max,
    ):
        return False
    if not _passes_range_filter(_as_float(payload.get("expected_booked")), expected_booked_min, expected_booked_max):
        return False
    if not _passes_range_filter(_as_float(payload.get("min_quantity")), min_quantity_min, min_quantity_max):
        return False

    if revision is not None and revision.strip():
        if revision.lower() not in str(payload.get("revision", "")).lower():
            return False
    return True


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
    group_id: int | None = Query(default=None),
    group_code: str | None = Query(default=None),
    group_title: str | None = Query(default=None),
    unit_id: int | None = Query(default=None),
    barcode: str | None = Query(default=None),
    is_raw: bool | None = Query(default=None),
    is_inventory: bool | None = Query(default=None),
    standalone_mo: bool | None = Query(default=None),
    deleted: bool | None = Query(default=None),
    selling_price_min: float | None = Query(default=None),
    selling_price_max: float | None = Query(default=None),
    avg_cost_min: float | None = Query(default=None),
    avg_cost_max: float | None = Query(default=None),
    in_stock_min: float | None = Query(default=None),
    in_stock_max: float | None = Query(default=None),
    available_min: float | None = Query(default=None),
    available_max: float | None = Query(default=None),
    booked_min: float | None = Query(default=None),
    booked_max: float | None = Query(default=None),
    expected_total_min: float | None = Query(default=None),
    expected_total_max: float | None = Query(default=None),
    expected_available_min: float | None = Query(default=None),
    expected_available_max: float | None = Query(default=None),
    expected_booked_min: float | None = Query(default=None),
    expected_booked_max: float | None = Query(default=None),
    min_quantity_min: float | None = Query(default=None),
    min_quantity_max: float | None = Query(default=None),
    revision: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    """
    List stock items (MRPEasy OpenAPI: GET /items).
    The mock accepts the full endpoint and commonly-used filters.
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
    payloads: list[dict[str, Any]] = []
    for item, in_stock, available in rows:
        payload = _item_payload(item, float(in_stock), float(available))
        if _item_matches_filters(
            payload,
            group_id=group_id,
            group_code=group_code,
            group_title=group_title,
            unit_id=unit_id,
            barcode=barcode,
            is_raw=is_raw,
            is_inventory=is_inventory,
            standalone_mo=standalone_mo,
            deleted=deleted,
            selling_price_min=selling_price_min,
            selling_price_max=selling_price_max,
            avg_cost_min=avg_cost_min,
            avg_cost_max=avg_cost_max,
            in_stock_min=in_stock_min,
            in_stock_max=in_stock_max,
            available_min=available_min,
            available_max=available_max,
            booked_min=booked_min,
            booked_max=booked_max,
            expected_total_min=expected_total_min,
            expected_total_max=expected_total_max,
            expected_available_min=expected_available_min,
            expected_available_max=expected_available_max,
            expected_booked_min=expected_booked_min,
            expected_booked_max=expected_booked_max,
            min_quantity_min=min_quantity_min,
            min_quantity_max=min_quantity_max,
            revision=revision,
        ):
            payloads.append(payload)
    return payloads


@router.post("", status_code=status.HTTP_201_CREATED)
def create_item(payload: dict[str, Any], db: Session = Depends(get_db)) -> int:
    """Create one stock item (MRPEasy OpenAPI: POST /items)."""
    title = str(payload.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="title is required")

    article_id = _next_article_id(db)
    code_in = payload.get("code")
    code = str(code_in).strip() if code_in is not None else ""
    if not code:
        code = _generate_item_code(article_id)

    unit = "ea"
    if payload.get("unit_id") is not None:
        try:
            unit = _unit_name_for(int(payload["unit_id"]))
        except (TypeError, ValueError):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="unit_id must be an integer")

    item = StockItem(
        article_id=article_id,
        code=code,
        title=title,
        unit=unit,
        avg_cost=float(payload.get("avg_cost", 0.0) or 0.0),
    )
    if payload.get("group_code") is not None:
        item.group_code = str(payload.get("group_code") or "")[:255] or None
    if payload.get("group_title") is not None:
        item.group_title = str(payload.get("group_title") or "")[:512] or None

    meta = _item_meta(item)
    for key in _ITEM_META_KEYS:
        if key in payload:
            meta[key] = payload[key]
    if meta:
        _save_item_meta(item, meta)

    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Item code already exists")
    return item.article_id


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


@router.put("/{item_id}", status_code=status.HTTP_202_ACCEPTED)
def update_item(item_id: int, payload: dict[str, Any], db: Session = Depends(get_db)) -> Response:
    """Update one stock item (MRPEasy OpenAPI: PUT /items/{id})."""
    item = db.query(StockItem).filter(StockItem.article_id == item_id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")

    if "code" in payload:
        code = str(payload.get("code") or "").strip()
        if not code:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="code cannot be empty")
        item.code = code
    if "title" in payload:
        title = str(payload.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="title cannot be empty")
        item.title = title
    if "unit_id" in payload:
        try:
            item.unit = _unit_name_for(int(payload["unit_id"]))
        except (TypeError, ValueError):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="unit_id must be an integer")
    if "avg_cost" in payload:
        try:
            item.avg_cost = float(payload.get("avg_cost") or 0.0)
        except (TypeError, ValueError):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="avg_cost must be numeric")
    if "group_code" in payload:
        item.group_code = str(payload.get("group_code") or "")[:255] or None
    if "group_title" in payload:
        item.group_title = str(payload.get("group_title") or "")[:512] or None

    if any(key in payload for key in _ITEM_META_KEYS):
        meta = _item_meta(item)
        for key in _ITEM_META_KEYS:
            if key in payload:
                meta[key] = payload[key]
        _save_item_meta(item, meta)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Item code already exists")
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(item_id: int, db: Session = Depends(get_db)) -> Response:
    """Delete one stock item (MRPEasy OpenAPI: DELETE /items/{id})."""
    item = db.query(StockItem).filter(StockItem.article_id == item_id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    db.query(StockLot).filter(StockLot.article_id == item_id).delete(synchronize_session=False)
    db.query(ManufacturingOrder).filter(ManufacturingOrder.article_id == item_id).delete(synchronize_session=False)
    db.query(StockItem).filter(StockItem.article_id == item_id).delete(synchronize_session=False)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
