from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from server.database import SessionLocal, StockItem, StockLot, init_db
from server.schemas import LOT_STATUS_RECEIVED


@dataclass
class ImportRow:
    article_id: int
    code: str
    title: str
    unit: str
    quantity: float
    available: float
    status: int
    man_ord_id: int | None
    lot_code: str | None
    unit_cost: float | None
    item_avg_cost: float | None


def parse_int(value: str, field_name: str, row_num: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Row {row_num}: invalid integer for '{field_name}' -> {value!r}") from exc


def parse_float(value: str, field_name: str, row_num: int) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Row {row_num}: invalid number for '{field_name}' -> {value!r}") from exc


def parse_optional_int(value: str | None, field_name: str, row_num: int) -> int | None:
    if value is None or value == "":
        return None
    return parse_int(value, field_name, row_num)


def parse_row(raw: dict[str, str], row_num: int) -> ImportRow:
    required_fields = ["article_id", "code", "title", "unit", "quantity"]
    for field in required_fields:
        if raw.get(field) in (None, ""):
            raise ValueError(f"Row {row_num}: missing required field '{field}'")

    quantity = parse_float(raw["quantity"], "quantity", row_num)
    available = parse_float(raw["available"], "available", row_num) if raw.get("available") else quantity
    status = parse_int(raw["status"], "status", row_num) if raw.get("status") else LOT_STATUS_RECEIVED

    unit_cost: float | None = None
    if raw.get("unit_cost") not in (None, ""):
        unit_cost = parse_float(raw["unit_cost"], "unit_cost", row_num)

    item_avg_cost: float | None = None
    if raw.get("item_avg_cost") not in (None, ""):
        item_avg_cost = parse_float(raw["item_avg_cost"], "item_avg_cost", row_num)

    return ImportRow(
        article_id=parse_int(raw["article_id"], "article_id", row_num),
        code=raw["code"].strip(),
        title=raw["title"].strip(),
        unit=raw["unit"].strip(),
        quantity=quantity,
        available=available,
        status=status,
        man_ord_id=parse_optional_int(raw.get("man_ord_id"), "man_ord_id", row_num),
        lot_code=(raw.get("lot_code") or "").strip() or None,
        unit_cost=unit_cost,
        item_avg_cost=item_avg_cost,
    )


def upsert_stock_item(db: Session, row: ImportRow) -> None:
    item = db.query(StockItem).filter(StockItem.article_id == row.article_id).first()
    if item is None:
        db.add(
            StockItem(
                article_id=row.article_id,
                code=row.code,
                title=row.title,
                unit=row.unit,
                avg_cost=float(row.item_avg_cost or 0.0),
            )
        )
        return

    item.code = row.code
    item.title = row.title
    item.unit = row.unit
    if row.item_avg_cost is not None:
        item.avg_cost = float(row.item_avg_cost)


def generate_import_lot_code(lot_id: int) -> str:
    return f"IMP-LOT-{lot_id:06d}"


def create_lot(db: Session, row: ImportRow) -> None:
    lot = StockLot(
        code=row.lot_code or "PENDING",
        article_id=row.article_id,
        man_ord_id=row.man_ord_id,
        quantity=row.quantity,
        available=row.available,
        status=row.status,
        unit_cost=row.unit_cost,
    )
    db.add(lot)
    db.flush()
    if row.lot_code is None:
        lot.code = generate_import_lot_code(lot.lot_id)


def import_csv(csv_path: Path) -> None:
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError("CSV file is missing a header row")

        rows = [parse_row(raw, idx) for idx, raw in enumerate(reader, start=2)]

    if not rows:
        print("No data rows found. Nothing imported.")
        return

    with SessionLocal() as db:
        for row in rows:
            upsert_stock_item(db, row)
            create_lot(db, row)
        db.commit()

    print(f"Imported {len(rows)} rows from {csv_path}")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Import inventory lots from CSV into mrpeasy mock SQLite DB.")
    parser.add_argument("csv_file", help="Path to CSV file with inventory rows.")
    args = parser.parse_args()

    init_db()
    import_csv(Path(args.csv_file).resolve())


if __name__ == "__main__":
    main()
