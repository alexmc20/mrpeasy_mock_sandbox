from __future__ import annotations

import copy
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from server.auth import require_basic_auth

router = APIRouter(prefix="/parameters", tags=["Parameters"], dependencies=[Depends(require_basic_auth)])

_PARAMETERS: dict[int, dict[str, Any]] = {}
_NEXT_PARAMETER_ID = 1
_NEXT_VALUE_ID = 1


def _next_parameter_id() -> int:
    global _NEXT_PARAMETER_ID
    value = _NEXT_PARAMETER_ID
    _NEXT_PARAMETER_ID += 1
    return value


def _next_value_id() -> int:
    global _NEXT_VALUE_ID
    value = _NEXT_VALUE_ID
    _NEXT_VALUE_ID += 1
    return value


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


def _normalize_parameter_values(
    values_payload: list[Any],
    *,
    existing: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for idx, row in enumerate(values_payload, start=1):
        if not isinstance(row, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="values entries must be objects")

        value = str(row.get("value") or "").strip()
        code = str(row.get("code") or "").strip()
        if not value:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="each value requires `value`")
        if not code:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="each value requires `code`")

        value_id_in = row.get("value_id")
        if value_id_in is not None:
            try:
                value_id = int(value_id_in)
            except (TypeError, ValueError):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="value_id must be an integer")
            if existing is not None and value_id not in existing:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="value_id not found in parameter")
        else:
            value_id = _next_value_id()

        ord_raw = row.get("ord")
        if ord_raw is None:
            ord_value = idx
        else:
            try:
                ord_value = int(ord_raw)
            except (TypeError, ValueError):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ord must be an integer")

        selling_price_raw = row.get("selling_price")
        if selling_price_raw is None:
            selling_price = 0.0
        else:
            try:
                selling_price = float(selling_price_raw)
            except (TypeError, ValueError):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="selling_price must be numeric")

        price_operation_raw = row.get("price_operation")
        if price_operation_raw is None:
            price_operation = 0
        else:
            try:
                price_operation = int(price_operation_raw)
            except (TypeError, ValueError):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="price_operation must be an integer")

        values.append(
            {
                "value_id": value_id,
                "code": code,
                "value": value,
                "selling_price": selling_price,
                "price_operation": price_operation,
                "ord": ord_value,
            }
        )

    values.sort(key=lambda v: (int(v.get("ord", 0)), int(v.get("value_id", 0))))
    return values


def _parameter_payload(parameter: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(parameter)


@router.get("")
def list_parameters(
    parameter_id: int | None = Query(default=None),
    title: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for pid in sorted(_PARAMETERS.keys()):
        p = _PARAMETERS[pid]
        if parameter_id is not None and p["parameter_id"] != parameter_id:
            continue
        if title is not None and title.strip() and not _wildcard_match(p.get("title", ""), title):
            continue
        out.append(_parameter_payload(p))
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
def create_parameter(payload: dict[str, Any]) -> int:
    title = str(payload.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="title is required")

    values_payload = payload.get("values")
    if not isinstance(values_payload, list) or not values_payload:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="values must be a non-empty array")

    values = _normalize_parameter_values(values_payload)
    parameter_id = _next_parameter_id()
    _PARAMETERS[parameter_id] = {
        "parameter_id": parameter_id,
        "title": title,
        "changes_quantity": bool(payload.get("changes_quantity", False)),
        "values": values,
    }
    return parameter_id


@router.get("/{parameter_id}")
def get_parameter(parameter_id: int) -> dict[str, Any]:
    parameter = _PARAMETERS.get(parameter_id)
    if parameter is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Parameter not found")
    return _parameter_payload(parameter)


@router.put("/{parameter_id}", status_code=status.HTTP_202_ACCEPTED)
def update_parameter(parameter_id: int, payload: dict[str, Any]) -> Response:
    parameter = _PARAMETERS.get(parameter_id)
    if parameter is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Parameter not found")

    if "title" in payload:
        title = str(payload.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="title cannot be empty")
        parameter["title"] = title

    if "changes_quantity" in payload:
        parameter["changes_quantity"] = bool(payload.get("changes_quantity"))

    if "values" in payload:
        values_payload = payload.get("values")
        if not isinstance(values_payload, list):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="values must be an array")
        existing = {int(v["value_id"]): v for v in parameter.get("values", [])}
        parameter["values"] = _normalize_parameter_values(values_payload, existing=existing)

    _PARAMETERS[parameter_id] = parameter
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.delete("/{parameter_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_parameter(parameter_id: int) -> Response:
    if parameter_id not in _PARAMETERS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Parameter not found")
    del _PARAMETERS[parameter_id]
    return Response(status_code=status.HTTP_204_NO_CONTENT)
