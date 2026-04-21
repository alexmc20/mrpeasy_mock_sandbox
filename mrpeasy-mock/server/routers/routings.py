from __future__ import annotations

import copy
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from server.auth import require_basic_auth
from server.database import StockItem, get_db

router = APIRouter(prefix="/routings", tags=["Routings"], dependencies=[Depends(require_basic_auth)])

_ROUTINGS: dict[int, dict[str, Any]] = {}
_NEXT_ROUTING_ID = 1
_NEXT_OPERATION_ID = 1
_NEXT_SUBTASK_ID = 1


def _next_routing_id() -> int:
    global _NEXT_ROUTING_ID
    value = _NEXT_ROUTING_ID
    _NEXT_ROUTING_ID += 1
    return value


def _next_operation_id() -> int:
    global _NEXT_OPERATION_ID
    value = _NEXT_OPERATION_ID
    _NEXT_OPERATION_ID += 1
    return value


def _next_subtask_id() -> int:
    global _NEXT_SUBTASK_ID
    value = _NEXT_SUBTASK_ID
    _NEXT_SUBTASK_ID += 1
    return value


def _generate_routing_code(routing_id: int) -> str:
    return f"RTG-{routing_id:06d}"


def _wildcard_match(haystack: str, needle: str) -> bool:
    needle = needle.strip()
    if not needle:
        return True
    if "*" not in needle:
        return needle.lower() in haystack.lower()
    compact = needle.replace("*", "").strip().lower()
    if not compact:
        return True
    return compact in haystack.lower()


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _routing_duration(operations: list[dict[str, Any]]) -> float:
    total = 0.0
    for operation in operations:
        total += float(_as_float(operation.get("fixed_time")) or 0.0)
        total += float(_as_float(operation.get("variable_time")) or 0.0)
    return total


def _routing_cost(operations: list[dict[str, Any]]) -> float:
    total = 0.0
    for operation in operations:
        total += float(_as_float(operation.get("fixed_cost")) or 0.0)
        total += float(_as_float(operation.get("variable_cost")) or 0.0)
    return total


def _normalize_subtasks(
    subtasks_payload: list[Any],
    *,
    existing: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    subtasks: list[dict[str, Any]] = []
    for row in subtasks_payload:
        if not isinstance(row, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="subtasks entries must be objects")
        description = str(row.get("description") or "").strip()
        if not description:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="subtasks require description")

        position_raw = row.get("position")
        try:
            position = int(position_raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="subtask position must be an integer")

        subtask_id_in = row.get("subtask_id")
        if subtask_id_in is not None:
            try:
                subtask_id = int(subtask_id_in)
            except (TypeError, ValueError):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="subtask_id must be an integer")
            if existing is not None and subtask_id not in existing:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="subtask_id not found")
        else:
            subtask_id = _next_subtask_id()

        subtasks.append({"subtask_id": subtask_id, "description": description, "position": position})

    subtasks.sort(key=lambda s: (int(s.get("position", 0)), int(s.get("subtask_id", 0))))
    return subtasks


def _normalize_operations(
    operations_payload: list[Any],
    *,
    existing: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = []
    for row in operations_payload:
        if not isinstance(row, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="operations entries must be objects")

        try:
            type_id = int(row.get("type_id"))
            ord_value = int(row.get("ord"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="operations require integer type_id and ord")

        operation_id_in = row.get("operation_id")
        existing_op: dict[str, Any] | None = None
        if operation_id_in is not None:
            try:
                operation_id = int(operation_id_in)
            except (TypeError, ValueError):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="operation_id must be an integer")
            if existing is not None and operation_id not in existing:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="operation_id not found")
            if existing is not None:
                existing_op = existing.get(operation_id)
        else:
            operation_id = _next_operation_id()

        existing_subtasks = None
        if existing_op is not None:
            existing_subtasks = {int(s["subtask_id"]): s for s in existing_op.get("subtasks", [])}

        if "subtasks" in row:
            subtasks_raw = row.get("subtasks")
            if subtasks_raw is None:
                subtasks = []
            elif isinstance(subtasks_raw, list):
                subtasks = _normalize_subtasks(subtasks_raw, existing=existing_subtasks)
            else:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="subtasks must be an array")
        elif existing_op is not None:
            subtasks = copy.deepcopy(existing_op.get("subtasks", []))
        else:
            subtasks = []

        operations.append(
            {
                "operation_id": operation_id,
                "type_id": type_id,
                "ord": ord_value,
                "description": row.get("description"),
                "fixed_time": _as_float(row.get("fixed_time")),
                "variable_time": _as_float(row.get("variable_time")),
                "fixed_cost": _as_float(row.get("fixed_cost")),
                "variable_cost": _as_float(row.get("variable_cost")),
                "variable_quantity": _as_float(row.get("variable_quantity")),
                "time_payment": bool(row.get("time_payment", True)),
                "piece_payment": _as_float(row.get("piece_payment")),
                "sequence": row.get("sequence") if isinstance(row.get("sequence"), list) else [0],
                "overlap": _as_float(row.get("overlap")),
                "subtasks": subtasks,
            }
        )

    operations.sort(key=lambda o: (int(o.get("ord", 0)), int(o.get("operation_id", 0))))
    return operations


def _routing_payload(routing: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(routing)


def _ensure_product_exists(db: Session, product_id: int) -> None:
    exists = db.query(StockItem.article_id).filter(StockItem.article_id == product_id).first()
    if exists is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="product_id not found")


@router.get("")
def list_routings(
    db: Session = Depends(get_db),
    routing_id: int | None = Query(default=None),
    code: str | None = Query(default=None),
    title: str | None = Query(default=None),
    product_id: int | None = Query(default=None),
    item_code: str | None = Query(default=None),
    item_title: str | None = Query(default=None),
    article_group_code: str | None = Query(default=None),
    article_group_title: str | None = Query(default=None),
    duration_min: float | None = Query(default=None),
    duration_max: float | None = Query(default=None),
    cost_min: float | None = Query(default=None),
    cost_max: float | None = Query(default=None),
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rid in sorted(_ROUTINGS.keys()):
        routing = _ROUTINGS[rid]
        if routing_id is not None and routing["routing_id"] != routing_id:
            continue
        if product_id is not None and routing["product_id"] != product_id:
            continue
        if code is not None and code.strip() and not _wildcard_match(routing.get("code", ""), code):
            continue
        if title is not None and title.strip() and not _wildcard_match(routing.get("title", ""), title):
            continue

        product = db.query(StockItem).filter(StockItem.article_id == routing["product_id"]).first()
        if item_code is not None and item_code.strip():
            if product is None or not _wildcard_match(product.code, item_code):
                continue
        if item_title is not None and item_title.strip():
            if product is None or not _wildcard_match(product.title, item_title):
                continue
        if article_group_code is not None and article_group_code.strip():
            p_gc = product.group_code if product is not None and product.group_code else ""
            if not _wildcard_match(p_gc, article_group_code):
                continue
        if article_group_title is not None and article_group_title.strip():
            p_gt = product.group_title if product is not None and product.group_title else ""
            if not _wildcard_match(p_gt, article_group_title):
                continue

        duration = _routing_duration(routing.get("operations", []))
        if duration_min is not None and duration < duration_min:
            continue
        if duration_max is not None and duration > duration_max:
            continue

        cost = _routing_cost(routing.get("operations", []))
        if cost_min is not None and cost < cost_min:
            continue
        if cost_max is not None and cost > cost_max:
            continue

        out.append(_routing_payload(routing))
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
def create_routing(payload: dict[str, Any], db: Session = Depends(get_db)) -> int:
    try:
        product_id = int(payload.get("product_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="product_id is required and must be an integer")
    _ensure_product_exists(db, product_id)

    title = str(payload.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="title is required")

    operations_payload = payload.get("operations")
    if not isinstance(operations_payload, list) or not operations_payload:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="operations must be a non-empty array")

    routing_id = _next_routing_id()
    code_raw = str(payload.get("code") or "").strip()
    code = code_raw if code_raw else _generate_routing_code(routing_id)
    operations = _normalize_operations(operations_payload)

    _ROUTINGS[routing_id] = {
        "routing_id": routing_id,
        "product_id": product_id,
        "code": code,
        "title": title,
        "boms": payload.get("boms") if isinstance(payload.get("boms"), list) else [],
        "operations": operations,
    }
    return routing_id


@router.get("/{routing_id}")
def get_routing(routing_id: int) -> dict[str, Any]:
    routing = _ROUTINGS.get(routing_id)
    if routing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Routing not found")
    return _routing_payload(routing)


@router.put("/{routing_id}", status_code=status.HTTP_202_ACCEPTED)
def update_routing(routing_id: int, payload: dict[str, Any]) -> Response:
    routing = _ROUTINGS.get(routing_id)
    if routing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Routing not found")

    if "code" in payload:
        code = str(payload.get("code") or "").strip()
        if not code:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="code cannot be empty")
        routing["code"] = code
    if "title" in payload:
        title = str(payload.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="title cannot be empty")
        routing["title"] = title
    if "boms" in payload:
        if payload.get("boms") is None:
            routing["boms"] = []
        elif isinstance(payload.get("boms"), list):
            routing["boms"] = payload.get("boms")
        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="boms must be an array")
    if "operations" in payload:
        operations_payload = payload.get("operations")
        if not isinstance(operations_payload, list):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="operations must be an array")
        existing_ops = {int(o["operation_id"]): o for o in routing.get("operations", [])}
        routing["operations"] = _normalize_operations(operations_payload, existing=existing_ops)

    _ROUTINGS[routing_id] = routing
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.delete("/{routing_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_routing(routing_id: int) -> Response:
    if routing_id not in _ROUTINGS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Routing not found")
    del _ROUTINGS[routing_id]
    return Response(status_code=status.HTTP_204_NO_CONTENT)
