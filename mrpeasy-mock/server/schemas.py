from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict


STATUS_NEW = 10
STATUS_IN_PROGRESS = 30
STATUS_DONE = 40
STATUS_CANCELLED = 70

LOT_STATUS_PLANNED = 10
LOT_STATUS_RECEIVED = 20

VALID_MANUFACTURING_ORDER_STATUSES = {STATUS_NEW, STATUS_IN_PROGRESS, STATUS_DONE, STATUS_CANCELLED}


class ManufacturingOrderCreate(BaseModel):
    code: str | None = None
    article_id: int
    quantity: float
    due_date: date | None = None
    start_date: date | None = None
    finish_date: date | None = None
    bom_id: int | None = None


class ManufacturingOrderUpdate(BaseModel):
    quantity: float | None = None
    due_date: date | None = None
    start_date: date | None = None
    finish_date: date | None = None
    status: int | None = None
    bom_id: int | None = None


class ManufacturingOrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    man_ord_id: int
    code: str
    article_id: int
    quantity: float
    status: int
    due_date: date | None
    start_date: date | None
    finish_date: date | None
    bom_id: int | None
    created: int


class StockLotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    lot_id: int
    code: str
    article_id: int
    man_ord_id: int | None
    quantity: float
    available: float
    status: int
    created: int


class InventoryItemOut(BaseModel):
    """Matches MRPeasy OpenAPI `InventoryItem` (subset used by this mock)."""

    article_id: int
    product_id: int
    product_code: str
    product_title: str
    group_code: str = ""
    group_title: str = ""
    quantity: float
    total_cost: str
    avg_cost: str
    wip_quantity: float | None = None
    wip_cost: str | None = None


class InventorySummaryOut(BaseModel):
    """Matches MRPeasy OpenAPI `InventorySummary`."""

    quantity: float
    cost: str
    wip_quantity: float
    wip_cost: str
