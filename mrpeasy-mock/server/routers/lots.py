from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from server.auth import require_basic_auth
from server.database import StockLot, get_db
from server.schemas import StockLotOut


router = APIRouter(prefix="/lots", tags=["Stock lots"], dependencies=[Depends(require_basic_auth)])


@router.get("", response_model=list[StockLotOut])
def list_lots(db: Session = Depends(get_db)) -> list[StockLot]:
    return db.query(StockLot).order_by(StockLot.lot_id.asc()).all()


@router.get("/{lot_id}", response_model=StockLotOut)
def get_lot(lot_id: int, db: Session = Depends(get_db)) -> StockLot:
    lot = db.query(StockLot).filter(StockLot.lot_id == lot_id).first()
    if lot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot not found")
    return lot
