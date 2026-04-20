"""
Minimal browser UI for the mock SQLite DB (stock_items + inventory).

Run from the `mrpeasy-mock` directory:

    uvicorn server.web_ui:app --port 8080 --reload

API server can stay on port 8000; this app uses the same database file.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.database import StockItem, StockLot, get_db, init_db
from server.inventory_calc import get_inventory_item_dict, inventory_summary_dict, list_inventory_items

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="MRPeasy Mock Web UI", version="0.1.0")


@app.on_event("startup")
def on_startup() -> None:
    init_db()


def _next_article_id(db: Session) -> int:
    current_max = db.query(func.max(StockItem.article_id)).scalar()
    return int(current_max or 0) + 1


def _parse_avg_cost(raw: str) -> float:
    raw = (raw or "").strip()
    if not raw:
        return 0.0
    return max(float(raw), 0.0)


@app.get("/", response_class=HTMLResponse)
def stock_items_page(
    request: Request,
    db: Session = Depends(get_db),
    added: str | None = None,
) -> HTMLResponse:
    items = db.query(StockItem).order_by(StockItem.article_id.asc()).all()
    return templates.TemplateResponse(
        request,
        "stock_items.html",
        {
            "nav_active": "items",
            "items": items,
            "error": None,
            "success": added == "1",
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
        "success": False,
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
