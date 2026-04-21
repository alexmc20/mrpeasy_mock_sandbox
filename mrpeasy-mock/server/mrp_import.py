"""Import live MRP CSV exports (articles + inventory) into stock_items and stock_lots."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from server.database import StockItem, StockLot
from server.mrp_data import merge_mrp_blob
from server.schemas import LOT_STATUS_RECEIVED

MRP_SYNC_PREFIX = "MRP-SYNC-"


def _to_float(val: object, default: float = 0.0) -> float:
    if val is None:
        return default
    s = str(val).strip()
    if not s:
        return default
    return float(s.replace(",", ""))


def _row_dict(raw: dict[str, str]) -> dict[str, str]:
    """Normalize CSV row: strip keys and string values."""
    out: dict[str, str] = {}
    for k, v in raw.items():
        if k is None:
            continue
        key = k.strip()
        if isinstance(v, str):
            out[key] = v.strip()
        elif v is None:
            out[key] = ""
        else:
            out[key] = str(v).strip()
    return out


def _next_article_id(db: Session) -> int:
    current_max = db.query(func.max(StockItem.article_id)).scalar()
    return int(current_max or 0) + 1


def _delete_mrp_sync_lots(db: Session, article_id: int) -> None:
    db.query(StockLot).filter(
        StockLot.article_id == article_id,
        StockLot.man_ord_id.is_(None),
        StockLot.code.like(f"{MRP_SYNC_PREFIX}%"),
    ).delete(synchronize_session=False)


def _replace_mrp_sync_lot(
    db: Session,
    article_id: int,
    quantity: float,
    available: float,
    *,
    unit_cost: float | None,
    item_avg_cost: float,
) -> None:
    _delete_mrp_sync_lots(db, article_id)
    uc = unit_cost if unit_cost is not None else (item_avg_cost if item_avg_cost else None)
    lot = StockLot(
        code="PENDING",
        article_id=article_id,
        man_ord_id=None,
        quantity=max(quantity, 0.0),
        available=max(min(available, quantity), 0.0),
        status=LOT_STATUS_RECEIVED,
        unit_cost=uc,
    )
    db.add(lot)
    db.flush()
    lot.code = f"{MRP_SYNC_PREFIX}{article_id:08d}"


def _get_or_create_item(db: Session, code: str) -> StockItem:
    item = db.query(StockItem).filter(StockItem.code == code).first()
    if item is not None:
        return item
    new_id = _next_article_id(db)
    item = StockItem(
        article_id=new_id,
        code=code,
        title=code,
        unit="ea",
        avg_cost=0.0,
    )
    db.add(item)
    db.flush()
    return item


def _open_csv_reader(source: Path | str | bytes, encoding: str) -> tuple[csv.DictReader, io.TextIOWrapper | io.StringIO | None]:
    if isinstance(source, bytes):
        text = source.decode(encoding)
        sio = io.StringIO(text)
        return csv.DictReader(sio), None
    path = Path(source).expanduser().resolve()
    fh = path.open("r", encoding=encoding, newline="")
    return csv.DictReader(fh), fh


def import_articles_csv(db: Session, source: Path | str | bytes, *, encoding: str = "utf-8-sig") -> int:
    """
    Import the articles export: upserts stock items, stores the full row in mrp_data['articles'],
    and replaces the MRP-SYNC lot from In stock / Available.
    Returns number of data rows processed.
    """
    reader, fh = _open_csv_reader(source, encoding)
    try:
        if reader.fieldnames is None:
            raise ValueError("CSV is missing a header row")
        count = 0
        for raw in reader:
            row = _row_dict(raw)
            code = row.get("Part No.") or ""
            if not code:
                continue
            title = row.get("Part description") or code
            uom = row.get("UoM") or "ea"
            cost_cell = row.get("Cost") or ""
            avg = _to_float(cost_cell, 0.0) if cost_cell else 0.0

            item = _get_or_create_item(db, code)
            item.title = title
            item.unit = uom[:64]
            item.group_code = (row.get("Group number") or "")[:255] or None
            item.group_title = (row.get("Group name") or "")[:512] or None
            if avg > 0:
                item.avg_cost = avg

            item.mrp_data = merge_mrp_blob(item.mrp_data, articles=row)

            in_stock = _to_float(row.get("In stock"), 0.0)
            available = _to_float(row.get("Available"), in_stock)
            ac = float(item.avg_cost or 0.0)
            _replace_mrp_sync_lot(
                db,
                item.article_id,
                quantity=in_stock,
                available=available,
                unit_cost=ac if ac else None,
                item_avg_cost=ac,
            )
            count += 1
        return count
    finally:
        if fh is not None:
            fh.close()


def import_inventory_csv(db: Session, source: Path | str | bytes, *, encoding: str = "utf-8-sig") -> int:
    """
    Import the inventory export: merges rows into mrp_data['inventory'], updates costs,
    and replaces the MRP-SYNC lot from Quantity (on-hand).
    """
    reader, fh = _open_csv_reader(source, encoding)
    try:
        if reader.fieldnames is None:
            raise ValueError("CSV is missing a header row")
        count = 0
        for raw in reader:
            row = _row_dict(raw)
            code = row.get("Part No.") or ""
            if not code:
                continue
            title = row.get("Part description") or code
            uom = row.get("UoM") or "ea"

            item = _get_or_create_item(db, code)
            item.title = title
            item.unit = uom[:64]
            item.group_code = (row.get("Group number") or "")[:255] or None
            item.group_title = (row.get("Group name") or "")[:512] or None

            avg_cell = row.get("Average cost") or ""
            if avg_cell.strip():
                item.avg_cost = _to_float(avg_cell, float(item.avg_cost or 0.0))

            item.mrp_data = merge_mrp_blob(item.mrp_data, inventory=row)

            qty = _to_float(row.get("Quantity"), 0.0)
            avg_for_lot = float(item.avg_cost or 0.0)
            _replace_mrp_sync_lot(
                db,
                item.article_id,
                quantity=qty,
                available=qty,
                unit_cost=avg_for_lot if avg_for_lot else None,
                item_avg_cost=avg_for_lot,
            )
            count += 1
        return count
    finally:
        if fh is not None:
            fh.close()


def run_both(
    db: Session,
    articles_path: Path | str | None,
    inventory_path: Path | str | None,
    *,
    encoding: str = "utf-8-sig",
) -> tuple[int, int]:
    """Import articles first (if provided), then inventory (if provided)."""
    na = 0
    ni = 0
    if articles_path:
        na = import_articles_csv(db, articles_path, encoding=encoding)
    if inventory_path:
        ni = import_inventory_csv(db, inventory_path, encoding=encoding)
    db.commit()
    return na, ni
