from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from server.auth import require_basic_auth
from server.database import get_db
from server.inventory_calc import get_inventory_item_dict, inventory_summary_dict, list_inventory_items
from server.schemas import InventoryItemOut, InventorySummaryOut

router = APIRouter(prefix="/stock/inventory", tags=["Inventory"], dependencies=[Depends(require_basic_auth)])


@router.get("", response_model=list[InventoryItemOut])
def list_inventory(
    db: Session = Depends(get_db),
    date: str | None = Query(default=None, description="YYYY-MM-DD (ignored in mock; always current snapshot)."),
    site_id: int | None = Query(default=None, description="Ignored in mock."),
    group_id: int | None = Query(default=None, description="Ignored in mock."),
    group_code: str | None = Query(default=None, description="Ignored in mock."),
    group_title: str | None = Query(default=None, description="Ignored in mock."),
) -> list[InventoryItemOut]:
    _ = (date, site_id, group_id, group_code, group_title)
    rows = list_inventory_items(db)
    return [InventoryItemOut.model_validate(r) for r in rows]


@router.get("/sum", response_model=InventorySummaryOut)
def get_inventory_summary(
    db: Session = Depends(get_db),
    date: str | None = Query(default=None, description="Ignored in mock."),
    site_id: int | None = Query(default=None, description="Ignored in mock."),
    group_id: int | None = Query(default=None, description="Ignored in mock."),
    group_code: str | None = Query(default=None, description="Ignored in mock."),
    group_title: str | None = Query(default=None, description="Ignored in mock."),
) -> InventorySummaryOut:
    _ = (date, site_id, group_id, group_code, group_title)
    return InventorySummaryOut.model_validate(inventory_summary_dict(db))


@router.get("/{article_id}", response_model=InventoryItemOut)
def get_inventory_item(
    article_id: int,
    db: Session = Depends(get_db),
    date: str | None = Query(default=None, description="Ignored in mock."),
    site_id: int | None = Query(default=None, description="Ignored in mock."),
) -> InventoryItemOut:
    _ = (date, site_id)
    row = get_inventory_item_dict(db, article_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stock item not found")
    return InventoryItemOut.model_validate(row)
