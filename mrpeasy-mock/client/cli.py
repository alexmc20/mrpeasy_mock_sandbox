from __future__ import annotations

import json
import os

import click
import httpx


DEFAULT_BASE_URL = os.getenv("MRPEASY_BASE_URL", "http://127.0.0.1:8000")
DEFAULT_API_KEY = os.getenv("MRPEASY_API_KEY", "test-api-key")
DEFAULT_API_SECRET = os.getenv("MRPEASY_API_SECRET", "test-api-secret")


def build_client(base_url: str, api_key: str, api_secret: str) -> httpx.Client:
    return httpx.Client(base_url=base_url, auth=(api_key, api_secret), timeout=10.0)


def print_json(data: dict | list) -> None:
    click.echo(json.dumps(data, indent=2, sort_keys=True))


@click.group()
@click.option("--base-url", default=DEFAULT_BASE_URL, show_default=True, help="Mock API base URL.")
@click.option("--api-key", default=DEFAULT_API_KEY, show_default=True, help="Basic auth API key.")
@click.option("--api-secret", default=DEFAULT_API_SECRET, show_default=True, help="Basic auth API secret.")
@click.pass_context
def cli(ctx: click.Context, base_url: str, api_key: str, api_secret: str) -> None:
    ctx.ensure_object(dict)
    ctx.obj["base_url"] = base_url.rstrip("/")
    ctx.obj["api_key"] = api_key
    ctx.obj["api_secret"] = api_secret


@cli.command("create-mo")
@click.option("--code", required=False, help="Optional unique MO code, e.g. MO-0001.")
@click.option("--article-id", type=int, required=True)
@click.option("--quantity", type=float, required=True)
@click.option("--due-date", required=False, help="YYYY-MM-DD")
@click.pass_context
def create_mo(ctx: click.Context, code: str | None, article_id: int, quantity: float, due_date: str | None) -> None:
    payload: dict[str, str | int | float] = {
        "article_id": article_id,
        "quantity": quantity,
    }
    if code:
        payload["code"] = code
    if due_date:
        payload["due_date"] = due_date

    with build_client(ctx.obj["base_url"], ctx.obj["api_key"], ctx.obj["api_secret"]) as client:
        response = client.post("/manufacturing-orders", json=payload)
        response.raise_for_status()
        print_json(response.json())


@cli.command("complete-mo")
@click.option("--id", "man_ord_id", type=int, required=True, help="Manufacturing order ID.")
@click.pass_context
def complete_mo(ctx: click.Context, man_ord_id: int) -> None:
    with build_client(ctx.obj["base_url"], ctx.obj["api_key"], ctx.obj["api_secret"]) as client:
        response = client.put(f"/manufacturing-orders/{man_ord_id}", json={"status": 40})
        response.raise_for_status()
        print_json(response.json())


@cli.command("check-inventory")
@click.option("--article-id", type=int, required=False, help="Optional item ID.")
@click.pass_context
def check_inventory(ctx: click.Context, article_id: int | None) -> None:
    path = f"/stock/inventory/{article_id}" if article_id is not None else "/stock/inventory"
    with build_client(ctx.obj["base_url"], ctx.obj["api_key"], ctx.obj["api_secret"]) as client:
        response = client.get(path)
        response.raise_for_status()
        print_json(response.json())


@cli.command("list-lots")
@click.pass_context
def list_lots(ctx: click.Context) -> None:
    with build_client(ctx.obj["base_url"], ctx.obj["api_key"], ctx.obj["api_secret"]) as client:
        response = client.get("/lots")
        response.raise_for_status()
        print_json(response.json())


if __name__ == "__main__":
    cli(obj={})
