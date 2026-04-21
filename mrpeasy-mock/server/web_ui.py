"""
Minimal browser UI for the mock SQLite DB (stock_items + inventory).

Run from the `mrpeasy-mock` directory:

    uvicorn server.web_ui:app --port 8080 --reload

API server can stay on port 8000; this app uses the same database file.
"""

from __future__ import annotations

import csv
import time
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.database import ManufacturingOrder, StockItem, StockLot, get_db, init_db
from server.inventory_calc import get_inventory_item_dict, inventory_summary_dict, list_inventory_items
from server.mrp_import import import_articles_csv, import_inventory_csv
from server.routers.manufacturing_orders import (
    _create_completion_lot,
    _generate_mo_code,
    delete_manufacturing_order_records,
)
from server.schemas import (
    LOT_STATUS_RECEIVED,
    STATUS_CANCELLED,
    STATUS_DONE,
    STATUS_IN_PROGRESS,
    STATUS_NEW,
    VALID_MANUFACTURING_ORDER_STATUSES,
)

MO_STATUS_LABELS: dict[int, str] = {
    STATUS_NEW: "New",
    STATUS_IN_PROGRESS: "In progress",
    STATUS_DONE: "Done",
    STATUS_CANCELLED: "Cancelled",
}

MO_STATUS_CHOICES: list[tuple[int, str]] = [
    (STATUS_NEW, MO_STATUS_LABELS[STATUS_NEW]),
    (STATUS_IN_PROGRESS, MO_STATUS_LABELS[STATUS_IN_PROGRESS]),
    (STATUS_DONE, MO_STATUS_LABELS[STATUS_DONE]),
    (STATUS_CANCELLED, MO_STATUS_LABELS[STATUS_CANCELLED]),
]

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="MRPeasy Mock Web UI", version="0.1.0")


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/import", response_class=HTMLResponse)
def mrp_import_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "mrp_import.html",
        {"nav_active": "import", "error": None, "result": None},
    )


@app.post("/import/mrp", response_model=None)
async def mrp_import_upload(
    request: Request,
    db: Session = Depends(get_db),
    articles_csv: UploadFile | None = File(None),
    inventory_csv: UploadFile | None = File(None),
) -> HTMLResponse:
    parts: list[str] = []
    try:
        if articles_csv and (articles_csv.filename or "").strip():
            data = await articles_csv.read()
            if data:
                na = import_articles_csv(db, data)
                parts.append(f"{na} article rows")
        if inventory_csv and (inventory_csv.filename or "").strip():
            data = await inventory_csv.read()
            if data:
                ni = import_inventory_csv(db, data)
                parts.append(f"{ni} inventory rows")
        if not parts:
            return templates.TemplateResponse(
                request,
                "mrp_import.html",
                {
                    "nav_active": "import",
                    "error": "Choose at least one non-empty CSV file.",
                    "result": None,
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        db.commit()
        result = "Imported " + " and ".join(parts) + "."
    except (UnicodeDecodeError, ValueError, csv.Error) as exc:
        db.rollback()
        return templates.TemplateResponse(
            request,
            "mrp_import.html",
            {
                "nav_active": "import",
                "error": f"Import failed: {exc}",
                "result": None,
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return templates.TemplateResponse(
        request,
        "mrp_import.html",
        {"nav_active": "import", "error": None, "result": result},
    )


def _next_article_id(db: Session) -> int:
    current_max = db.query(func.max(StockItem.article_id)).scalar()
    return int(current_max or 0) + 1


def _parse_avg_cost(raw: str) -> float:
    raw = (raw or "").strip()
    if not raw:
        return 0.0
    return max(float(raw), 0.0)


def _parse_optional_date(raw: str) -> date | None:
    s = (raw or "").strip()
    if not s:
        return None
    return date.fromisoformat(s)


def _parse_optional_bom_id(raw: str) -> int | None:
    s = (raw or "").strip()
    if not s:
        return None
    return int(s)


def _mo_list_context(
    db: Session,
    *,
    error: str | None = None,
    success_created: bool = False,
    success_removed: bool = False,
) -> dict:
    mos = db.query(ManufacturingOrder).order_by(ManufacturingOrder.man_ord_id.desc()).all()
    rows: list[dict] = []
    for mo in mos:
        item = db.query(StockItem).filter(StockItem.article_id == mo.article_id).first()
        rows.append({"mo": mo, "item": item})
    stock_items = db.query(StockItem).order_by(StockItem.article_id.asc()).all()
    return {
        "nav_active": "mos",
        "rows": rows,
        "stock_items": stock_items,
        "status_labels": MO_STATUS_LABELS,
        "error": error,
        "success_created": success_created,
        "success_removed": success_removed,
    }


@app.get("/", response_class=HTMLResponse)
def stock_items_page(
    request: Request,
    db: Session = Depends(get_db),
    added: str | None = None,
    removed: str | None = None,
) -> HTMLResponse:
    items = db.query(StockItem).order_by(StockItem.article_id.asc()).all()
    return templates.TemplateResponse(
        request,
        "stock_items.html",
        {
            "nav_active": "items",
            "items": items,
            "error": None,
            "success_added": added == "1",
            "success_removed": removed == "1",
            "form_code": "",
            "form_title": "",
            "form_unit": "",
            "form_article_id": "",
            "form_avg_cost": "",
        },
    )


@app.post("/add", response_model=None)
def add_stock_item(
    request: Request,
    db: Session = Depends(get_db),
    code: str = Form(...),
    title: str = Form(...),
    unit: str = Form(...),
    article_id: str = Form(""),
    avg_cost: str = Form(""),
) -> RedirectResponse | HTMLResponse:
    code = code.strip()
    title = title.strip()
    unit = unit.strip()
    article_id_raw = article_id.strip()
    avg_cost_val = _parse_avg_cost(avg_cost)

    form_ctx = {
        "nav_active": "items",
        "items": db.query(StockItem).order_by(StockItem.article_id.asc()).all(),
        "form_code": code,
        "form_title": title,
        "form_unit": unit,
        "form_article_id": article_id_raw,
        "form_avg_cost": (avg_cost or "").strip(),
        "success_added": False,
        "success_removed": False,
    }

    if not code or not title or not unit:
        return templates.TemplateResponse(
            request,
            "stock_items.html",
            {**form_ctx, "error": "Code, title, and unit are required."},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if article_id_raw:
        try:
            new_id = int(article_id_raw)
        except ValueError:
            return templates.TemplateResponse(
                request,
                "stock_items.html",
                {**form_ctx, "error": "Article ID must be a whole number."},
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        if new_id <= 0:
            return templates.TemplateResponse(
                request,
                "stock_items.html",
                {**form_ctx, "error": "Article ID must be positive."},
                status_code=status.HTTP_400_BAD_REQUEST,
            )
    else:
        new_id = _next_article_id(db)

    if db.query(StockItem).filter(StockItem.article_id == new_id).first() is not None:
        return templates.TemplateResponse(
            request,
            "stock_items.html",
            {**form_ctx, "error": f"Article ID {new_id} is already in use."},
            status_code=status.HTTP_409_CONFLICT,
        )

    item = StockItem(article_id=new_id, code=code, title=title, unit=unit, avg_cost=avg_cost_val)
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return templates.TemplateResponse(
            request,
            "stock_items.html",
            {**form_ctx, "error": "Could not save: duplicate code or invalid data."},
            status_code=status.HTTP_409_CONFLICT,
        )

    return RedirectResponse(url="/?added=1", status_code=status.HTTP_303_SEE_OTHER)


@app.post("/item/{article_id}/delete", response_model=None)
def delete_stock_item(article_id: int, db: Session = Depends(get_db)) -> RedirectResponse:
    item = db.query(StockItem).filter(StockItem.article_id == article_id).first()
    if item is None:
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

    db.query(StockLot).filter(StockLot.article_id == article_id).delete(synchronize_session=False)
    db.query(ManufacturingOrder).filter(ManufacturingOrder.article_id == article_id).delete(synchronize_session=False)
    db.query(StockItem).filter(StockItem.article_id == article_id).delete(synchronize_session=False)
    db.commit()
    return RedirectResponse(url="/?removed=1", status_code=status.HTTP_303_SEE_OTHER)


def _apply_total_received_qty(db: Session, item: StockItem, new_total: float) -> None:
    """Set total received (on-hand) quantity; scales existing received lots or creates one lot."""
    lots = (
        db.query(StockLot)
        .filter(StockLot.article_id == item.article_id, StockLot.status == LOT_STATUS_RECEIVED)
        .order_by(StockLot.lot_id.asc())
        .all()
    )

    if not lots:
        lot = StockLot(
            code="PENDING",
            article_id=item.article_id,
            man_ord_id=None,
            quantity=new_total,
            available=new_total,
            status=LOT_STATUS_RECEIVED,
            unit_cost=float(item.avg_cost or 0.0),
        )
        db.add(lot)
        db.flush()
        lot.code = f"WEB-LOT-{lot.lot_id:06d}"
        return None

    old_sum = sum(float(l.quantity) for l in lots)
    if old_sum <= 0:
        if new_total <= 0:
            for lot in lots:
                lot.quantity = 0.0
                lot.available = 0.0
            return None
        lots[0].quantity = new_total
        lots[0].available = new_total
        for lot in lots[1:]:
            lot.quantity = 0.0
            lot.available = 0.0
        return None

    factor = new_total / old_sum
    for lot in lots:
        lot.quantity = float(lot.quantity) * factor
        lot.available = float(lot.available) * factor
        if lot.available > lot.quantity:
            lot.available = lot.quantity
    return None


@app.post("/inventory/{article_id}/set-qty", response_model=None)
def set_inventory_total_qty(
    request: Request,
    article_id: int,
    db: Session = Depends(get_db),
    quantity: str = Form(...),
) -> RedirectResponse | HTMLResponse:
    item = db.query(StockItem).filter(StockItem.article_id == article_id).first()
    if item is None:
        return HTMLResponse("<p>Stock item not found.</p>", status_code=status.HTTP_404_NOT_FOUND)

    raw = (quantity or "").strip()
    try:
        new_total = float(raw)
    except ValueError:
        inv = get_inventory_item_dict(db, article_id)
        lots = db.query(StockLot).filter(StockLot.article_id == article_id).order_by(StockLot.lot_id.asc()).all()
        return templates.TemplateResponse(
            request,
            "inventory_detail.html",
            {
                "nav_active": "inventory",
                "item": item,
                "inv": inv,
                "lots": lots,
                "error": "On-hand quantity must be a number.",
                "success": False,
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if new_total < 0:
        inv = get_inventory_item_dict(db, article_id)
        lots = db.query(StockLot).filter(StockLot.article_id == article_id).order_by(StockLot.lot_id.asc()).all()
        return templates.TemplateResponse(
            request,
            "inventory_detail.html",
            {
                "nav_active": "inventory",
                "item": item,
                "inv": inv,
                "lots": lots,
                "error": "On-hand quantity cannot be negative.",
                "success": False,
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    _apply_total_received_qty(db, item, new_total)
    db.commit()
    return RedirectResponse(url=f"/inventory/{article_id}?saved=1", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/manufacturing-orders", response_class=HTMLResponse)
def manufacturing_orders_list_page(
    request: Request,
    db: Session = Depends(get_db),
    created: str | None = None,
    removed: str | None = None,
) -> HTMLResponse:
    ctx = _mo_list_context(
        db,
        success_created=created == "1",
        success_removed=removed == "1",
    )
    return templates.TemplateResponse(request, "manufacturing_orders_list.html", ctx)


@app.post("/manufacturing-orders/create", response_model=None)
def manufacturing_order_create(
    request: Request,
    db: Session = Depends(get_db),
    article_id: str = Form(...),
    quantity: str = Form(...),
    due_date: str = Form(""),
    start_date: str = Form(""),
    finish_date: str = Form(""),
    bom_id: str = Form(""),
) -> RedirectResponse | HTMLResponse:
    try:
        aid = int((article_id or "").strip())
    except ValueError:
        ctx = _mo_list_context(db, error="Article must be selected.")
        return templates.TemplateResponse(
            request, "manufacturing_orders_list.html", ctx, status_code=status.HTTP_400_BAD_REQUEST
        )

    item = db.query(StockItem).filter(StockItem.article_id == aid).first()
    if item is None:
        ctx = _mo_list_context(db, error="Unknown stock item.")
        return templates.TemplateResponse(
            request, "manufacturing_orders_list.html", ctx, status_code=status.HTTP_400_BAD_REQUEST
        )

    try:
        qty = float((quantity or "").strip())
    except ValueError:
        ctx = _mo_list_context(db, error="Quantity must be a number.")
        return templates.TemplateResponse(
            request, "manufacturing_orders_list.html", ctx, status_code=status.HTTP_400_BAD_REQUEST
        )

    if qty <= 0:
        ctx = _mo_list_context(db, error="Quantity must be positive.")
        return templates.TemplateResponse(
            request, "manufacturing_orders_list.html", ctx, status_code=status.HTTP_400_BAD_REQUEST
        )

    try:
        bom = _parse_optional_bom_id(bom_id)
    except ValueError:
        ctx = _mo_list_context(db, error="BOM ID must be a whole number or empty.")
        return templates.TemplateResponse(
            request, "manufacturing_orders_list.html", ctx, status_code=status.HTTP_400_BAD_REQUEST
        )

    mo = ManufacturingOrder(
        code=f"PENDING-{int(time.time() * 1000000)}",
        article_id=aid,
        quantity=qty,
        status=STATUS_NEW,
        due_date=_parse_optional_date(due_date),
        start_date=_parse_optional_date(start_date),
        finish_date=_parse_optional_date(finish_date),
        bom_id=bom,
    )
    db.add(mo)
    db.flush()
    mo.code = _generate_mo_code(mo.man_ord_id)
    db.commit()
    return RedirectResponse(url="/manufacturing-orders?created=1", status_code=status.HTTP_303_SEE_OTHER)


@app.post("/manufacturing-orders/{man_ord_id}/delete", response_model=None)
def manufacturing_order_delete_from_list(man_ord_id: int, db: Session = Depends(get_db)) -> RedirectResponse:
    if delete_manufacturing_order_records(db, man_ord_id):
        return RedirectResponse(url="/manufacturing-orders?removed=1", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse(url="/manufacturing-orders", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/manufacturing-orders/{man_ord_id}", response_class=HTMLResponse)
def manufacturing_order_detail_page(
    request: Request,
    man_ord_id: int,
    db: Session = Depends(get_db),
    saved: str | None = None,
) -> HTMLResponse:
    mo = db.query(ManufacturingOrder).filter(ManufacturingOrder.man_ord_id == man_ord_id).first()
    if mo is None:
        return HTMLResponse("<p>Manufacturing order not found.</p>", status_code=status.HTTP_404_NOT_FOUND)

    item = db.query(StockItem).filter(StockItem.article_id == mo.article_id).first()
    if item is None:
        return HTMLResponse("<p>Linked stock item is missing.</p>", status_code=status.HTTP_404_NOT_FOUND)

    lots = db.query(StockLot).filter(StockLot.man_ord_id == man_ord_id).order_by(StockLot.lot_id.asc()).all()

    return templates.TemplateResponse(
        request,
        "manufacturing_order_detail.html",
        {
            "nav_active": "mos",
            "mo": mo,
            "item": item,
            "lots": lots,
            "status_choices": MO_STATUS_CHOICES,
            "error": None,
            "success": saved == "1",
        },
    )


@app.post("/manufacturing-orders/{man_ord_id}/update", response_model=None)
def manufacturing_order_update(
    request: Request,
    man_ord_id: int,
    db: Session = Depends(get_db),
    quantity: str = Form(...),
    mo_status: str = Form(..., alias="status"),
    due_date: str = Form(""),
    start_date: str = Form(""),
    finish_date: str = Form(""),
    bom_id: str = Form(""),
) -> RedirectResponse | HTMLResponse:
    mo = db.query(ManufacturingOrder).filter(ManufacturingOrder.man_ord_id == man_ord_id).first()
    if mo is None:
        return HTMLResponse("<p>Manufacturing order not found.</p>", status_code=status.HTTP_404_NOT_FOUND)

    item = db.query(StockItem).filter(StockItem.article_id == mo.article_id).first()
    if item is None:
        return HTMLResponse("<p>Linked stock item is missing.</p>", status_code=status.HTTP_404_NOT_FOUND)

    lots = db.query(StockLot).filter(StockLot.man_ord_id == man_ord_id).order_by(StockLot.lot_id.asc()).all()

    def _error(msg: str) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "manufacturing_order_detail.html",
            {
                "nav_active": "mos",
                "mo": mo,
                "item": item,
                "lots": lots,
                "status_choices": MO_STATUS_CHOICES,
                "error": msg,
                "success": False,
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    try:
        qty = float((quantity or "").strip())
    except ValueError:
        return _error("Quantity must be a number.")

    if qty < 0:
        return _error("Quantity cannot be negative.")

    try:
        st = int((mo_status or "").strip())
    except ValueError:
        return _error("Invalid status.")

    if st not in VALID_MANUFACTURING_ORDER_STATUSES:
        return _error("Status is not allowed for manufacturing orders.")

    try:
        bom = _parse_optional_bom_id(bom_id)
    except ValueError:
        return _error("BOM ID must be a whole number or empty.")

    try:
        mo.quantity = qty
        mo.due_date = _parse_optional_date(due_date)
        mo.start_date = _parse_optional_date(start_date)
        mo.finish_date = _parse_optional_date(finish_date)
        mo.bom_id = bom

        previous_status = mo.status
        mo.status = st
        if st == STATUS_DONE and mo.finish_date is None:
            mo.finish_date = date.today()

        if previous_status != STATUS_DONE and mo.status == STATUS_DONE:
            _create_completion_lot(db, mo)

        db.commit()
    except ValueError:
        db.rollback()
        return _error("Invalid date value.")

    return RedirectResponse(url=f"/manufacturing-orders/{man_ord_id}?saved=1", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/inventory", response_class=HTMLResponse)
def inventory_list_page(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    rows = list_inventory_items(db)
    summary = inventory_summary_dict(db)
    return templates.TemplateResponse(
        request,
        "inventory_list.html",
        {"nav_active": "inventory", "rows": rows, "summary": summary, "error": None},
    )


@app.get("/inventory/{article_id}", response_class=HTMLResponse)
def inventory_detail_page(
    request: Request,
    article_id: int,
    db: Session = Depends(get_db),
    saved: str | None = None,
) -> HTMLResponse:
    item = db.query(StockItem).filter(StockItem.article_id == article_id).first()
    if item is None:
        return HTMLResponse("<p>Stock item not found.</p>", status_code=status.HTTP_404_NOT_FOUND)

    inv = get_inventory_item_dict(db, article_id)
    assert inv is not None
    lots = db.query(StockLot).filter(StockLot.article_id == article_id).order_by(StockLot.lot_id.asc()).all()

    return templates.TemplateResponse(
        request,
        "inventory_detail.html",
        {
            "nav_active": "inventory",
            "item": item,
            "inv": inv,
            "lots": lots,
            "error": None,
            "success": saved == "1",
        },
    )


@app.post("/inventory/{article_id}/item-cost", response_model=None)
def update_item_avg_cost(
    request: Request,
    article_id: int,
    db: Session = Depends(get_db),
    avg_cost: str = Form(...),
) -> RedirectResponse | HTMLResponse:
    item = db.query(StockItem).filter(StockItem.article_id == article_id).first()
    if item is None:
        return HTMLResponse("Not found", status_code=status.HTTP_404_NOT_FOUND)
    try:
        val = max(float((avg_cost or "").strip()), 0.0)
    except ValueError:
        inv = get_inventory_item_dict(db, article_id)
        lots = db.query(StockLot).filter(StockLot.article_id == article_id).order_by(StockLot.lot_id.asc()).all()
        return templates.TemplateResponse(
            request,
            "inventory_detail.html",
            {
                "nav_active": "inventory",
                "item": item,
                "inv": inv,
                "lots": lots,
                "error": "Invalid avg cost.",
                "success": False,
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    item.avg_cost = val
    db.commit()
    return RedirectResponse(url=f"/inventory/{article_id}?saved=1", status_code=status.HTTP_303_SEE_OTHER)


@app.post("/inventory/lot/{lot_id}/update", response_model=None)
def update_lot(
    request: Request,
    lot_id: int,
    db: Session = Depends(get_db),
    quantity: str = Form(...),
    available: str = Form(...),
    unit_cost: str = Form(""),
) -> RedirectResponse | HTMLResponse:
    lot = db.query(StockLot).filter(StockLot.lot_id == lot_id).first()
    if lot is None:
        return HTMLResponse("Lot not found", status_code=status.HTTP_404_NOT_FOUND)

    item = db.query(StockItem).filter(StockItem.article_id == lot.article_id).first()
    if item is None:
        return HTMLResponse("Item not found", status_code=status.HTTP_404_NOT_FOUND)

    try:
        q = float((quantity or "").strip())
        av = float((available or "").strip())
    except ValueError:
        return _lot_edit_error(request, db, item, "Quantity and available must be numbers.")

    if q < 0 or av < 0:
        return _lot_edit_error(request, db, item, "Quantities cannot be negative.")
    if av > q:
        return _lot_edit_error(request, db, item, "Available cannot exceed quantity.")

    uc_raw = (unit_cost or "").strip()
    if not uc_raw:
        lot.unit_cost = None
    else:
        try:
            lot.unit_cost = max(float(uc_raw), 0.0)
        except ValueError:
            return _lot_edit_error(request, db, item, "Unit cost must be a number or empty.")

    lot.quantity = q
    lot.available = av
    db.commit()
    return RedirectResponse(url=f"/inventory/{lot.article_id}?saved=1", status_code=status.HTTP_303_SEE_OTHER)


def _lot_edit_error(request: Request, db: Session, item: StockItem, message: str) -> HTMLResponse:
    inv = get_inventory_item_dict(db, item.article_id)
    lots = db.query(StockLot).filter(StockLot.article_id == item.article_id).order_by(StockLot.lot_id.asc()).all()
    return templates.TemplateResponse(
        request,
        "inventory_detail.html",
        {
            "nav_active": "inventory",
            "item": item,
            "inv": inv,
            "lots": lots,
            "error": message,
            "success": False,
        },
        status_code=status.HTTP_400_BAD_REQUEST,
    )
