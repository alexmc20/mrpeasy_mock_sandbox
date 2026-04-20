from __future__ import annotations

from datetime import date
import time

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from server.auth import require_basic_auth
from server.database import ManufacturingOrder, StockItem, StockLot, get_db
from server.schemas import (
    LOT_STATUS_RECEIVED,
    STATUS_DONE,
    STATUS_NEW,
    VALID_MANUFACTURING_ORDER_STATUSES,
    ManufacturingOrderCreate,
    ManufacturingOrderOut,
    ManufacturingOrderUpdate,
)


router = APIRouter(prefix="/manufacturing-orders", tags=["Manufacturing Orders"], dependencies=[Depends(require_basic_auth)])


def _ensure_stock_item_exists(db: Session, article_id: int) -> None:
    item = db.query(StockItem).filter(StockItem.article_id == article_id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown article_id")


def _generate_lot_code(lot_id: int) -> str:
    return f"LOT-{lot_id:06d}"


def _generate_mo_code(man_ord_id: int) -> str:
    return f"MO-{man_ord_id:06d}"


def _create_completion_lot(db: Session, mo: ManufacturingOrder) -> None:
    existing_lot = db.query(StockLot).filter(StockLot.man_ord_id == mo.man_ord_id).first()
    if existing_lot:
        return

    item = db.query(StockItem).filter(StockItem.article_id == mo.article_id).first()
    unit_cost = float(item.avg_cost) if item is not None else None

    lot = StockLot(
        code="PENDING",
        article_id=mo.article_id,
        man_ord_id=mo.man_ord_id,
        quantity=mo.quantity,
        available=mo.quantity,
        status=LOT_STATUS_RECEIVED,
        unit_cost=unit_cost,
    )
    db.add(lot)
    db.flush()
    lot.code = _generate_lot_code(lot.lot_id)


@router.post("", response_model=ManufacturingOrderOut, status_code=status.HTTP_201_CREATED)
def create_manufacturing_order(payload: ManufacturingOrderCreate, db: Session = Depends(get_db)) -> ManufacturingOrder:
    _ensure_stock_item_exists(db, payload.article_id)

    if payload.code is not None:
        existing_mo = db.query(ManufacturingOrder).filter(ManufacturingOrder.code == payload.code).first()
        if existing_mo is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Manufacturing order code already exists")

    mo = ManufacturingOrder(
        code=payload.code or f"PENDING-{int(time.time() * 1000000)}",
        article_id=payload.article_id,
        quantity=payload.quantity,
        status=STATUS_NEW,
        due_date=payload.due_date,
        start_date=payload.start_date,
        finish_date=payload.finish_date,
        bom_id=payload.bom_id,
    )
    db.add(mo)
    db.flush()
    if payload.code is None:
        mo.code = _generate_mo_code(mo.man_ord_id)
    db.commit()
    db.refresh(mo)
    return mo


@router.get("/{man_ord_id}", response_model=ManufacturingOrderOut)
def get_manufacturing_order(man_ord_id: int, db: Session = Depends(get_db)) -> ManufacturingOrder:
    mo = db.query(ManufacturingOrder).filter(ManufacturingOrder.man_ord_id == man_ord_id).first()
    if mo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Manufacturing order not found")
    return mo


@router.put("/{man_ord_id}", response_model=ManufacturingOrderOut)
def update_manufacturing_order(
    man_ord_id: int, payload: ManufacturingOrderUpdate, db: Session = Depends(get_db)
) -> ManufacturingOrder:
    mo = db.query(ManufacturingOrder).filter(ManufacturingOrder.man_ord_id == man_ord_id).first()
    if mo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Manufacturing order not found")

    if payload.quantity is not None:
        mo.quantity = payload.quantity
    if payload.due_date is not None:
        mo.due_date = payload.due_date
    if payload.start_date is not None:
        mo.start_date = payload.start_date
    if payload.finish_date is not None:
        mo.finish_date = payload.finish_date
    if payload.bom_id is not None:
        mo.bom_id = payload.bom_id

    previous_status = mo.status
    if payload.status is not None:
        if payload.status not in VALID_MANUFACTURING_ORDER_STATUSES:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid status")
        mo.status = payload.status
        if payload.status == STATUS_DONE and mo.finish_date is None:
            mo.finish_date = date.today()

    if previous_status != STATUS_DONE and mo.status == STATUS_DONE:
        _create_completion_lot(db, mo)

    db.commit()
    db.refresh(mo)
    return mo
