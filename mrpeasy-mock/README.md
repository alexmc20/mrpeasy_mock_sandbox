# MRPEasy Mock API + CLI

Local mock for a subset of MRPEasy workflows using FastAPI and SQLite.

## What is included

- Mock API server with optional Basic Auth (off by default for local/browser dev).
- CORS enabled for common Vite origins (`http://localhost:5173`, `http://127.0.0.1:5173`) unless overridden.
- SQLite data store in `data/mrpeasy_mock.db`.
- Seeded `stock_items`.
- Manufacturing order flow where setting status to `40` auto-creates a received stock lot.
- CLI client for quick workflow testing.
- Small **web UI** on port **8080** to list and add `stock_items` (same SQLite file as the API).

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run the server

From the `mrpeasy-mock` directory:

```bash
uvicorn server.main:app --reload
```

## Web UI (stock items)

From the `mrpeasy-mock` directory, in a **second** terminal (API can keep running on 8000):

```bash
uvicorn server.web_ui:app --host 127.0.0.1 --port 8080 --reload
```

Open **http://127.0.0.1:8080/** — manage **stock items** (master data). Use **Inventory** in the top nav to view on-hand qty/cost (same logic as `GET /stock/inventory`) and edit per-item default cost plus per-lot quantity, available, and unit cost.

From the repo root you can also run:

```bash
chmod +x mock_web_ui_start.sh   # once
./mock_web_ui_start.sh
```

Default credentials (used when auth is required):

- API key: `test-api-key`
- API secret: `test-api-secret`

### CORS and authentication (browser / SPA)

By default the mock **does not require** Basic Auth (`MRPEASY_MOCK_REQUIRE_AUTH` unset or `0`), so a frontend on another port can call the API without sending keys yet.

Allowed browser origins default to the Vite dev server. Override with a comma-separated list:

```bash
export MRPEASY_MOCK_CORS_ORIGINS="http://localhost:5173,http://127.0.0.1:3000"
```

To require credentials on every route (production-like):

```bash
export MRPEASY_MOCK_REQUIRE_AUTH=1
```

The repo `mock_server_start.sh` sets permissive CORS and `MRPEASY_MOCK_REQUIRE_AUTH=0` for you.

## API endpoints

### Manufacturing Orders

- `POST /manufacturing-orders`
- `GET /manufacturing-orders/{id}`
- `PUT /manufacturing-orders/{id}`

When a manufacturing order changes to status `40` (`Done`), a stock lot is automatically created with:

- `status=20` (`Received`)
- matching `article_id`
- `quantity` and `available` set to MO quantity
- `man_ord_id` linked to the source MO

### Inventory (OpenAPI `InventoryItem` / `InventorySummary`)

Aligned with `mrpeasyapi.json` for:

- `GET /stock/inventory` — array of `InventoryItem` (`article_id`, `product_id`, `product_code`, `product_title`, `group_code`, `group_title`, `quantity`, `total_cost`, `avg_cost`, `wip_quantity`, `wip_cost`).  
  - `quantity` / costs are derived from **received** stock lots (`status=20`): on-hand quantity is the sum of lot `quantity`; `total_cost` / `avg_cost` use per-lot `unit_cost` when set, otherwise the stock item’s `avg_cost`.  
  - `wip_*` comes from manufacturing orders in status **30** (In progress).  
  - Query params `date`, `site_id`, `group_*` are accepted for compatibility but ignored in the mock.
- `GET /stock/inventory/sum` — `InventorySummary` totals (`quantity`, `cost`, `wip_quantity`, `wip_cost`).
- `GET /stock/inventory/{article_id}` — one `InventoryItem`.

### Lots

- `GET /lots`
- `GET /lots/{id}`

### Stock items (OpenAPI-aligned)

These match paths in `mrpeasyapi.json` (subset of query filters and fields):

- `GET /items` — list items; supports `title`, `code`, `article_id`, `product_id` (in this mock, `product_id` is treated like `article_id`).
- `GET /items/{id}` — single item by `article_id`.

`title` / `code` use case-insensitive matching; use `*` in the value as a wildcard (same idea as MRPEasy), for example `title=Finished*` or `title=*Good*`.

## CLI usage

Run from `mrpeasy-mock`:

```bash
python3 client/cli.py create-mo --article-id 1 --quantity 50 --due-date 2026-05-01
python3 client/cli.py complete-mo --id 1
python3 client/cli.py check-inventory
python3 client/cli.py list-lots
```

Optional global auth/base URL options:

```bash
python3 client/cli.py --base-url http://127.0.0.1:8000 --api-key test-api-key --api-secret test-api-secret check-inventory
```

You can also set:

- `MRPEASY_BASE_URL`
- `MRPEASY_API_KEY`
- `MRPEASY_API_SECRET`

## Import inventory from CSV

Use the helper script to load inventory lots directly into the SQLite DB:

```bash
python3 scripts/import_inventory.py ./inventory.csv
```

CSV header (required columns):

- `article_id`
- `code`
- `title`
- `unit`
- `quantity`

Optional columns:

- `available` (defaults to `quantity`)
- `status` (defaults to `20` / Received)
- `man_ord_id` (nullable link to manufacturing order)
- `lot_code` (auto-generated when omitted)
- `unit_cost` (per-lot unit cost; optional)
- `item_avg_cost` (sets `stock_items.avg_cost` when creating/updating the item; optional)

Example CSV:

```csv
article_id,code,title,unit,quantity,available,status,man_ord_id,lot_code
1,FG-001,Finished Good A,pcs,50,50,20,,
2,FG-002,Finished Good B,pcs,20,20,20,,
```

## Quick verification flow

1. Start server with `uvicorn server.main:app --reload`.
2. Create a manufacturing order with `create-mo`.
3. Complete it using `complete-mo --id <man_ord_id>`.
4. Confirm lot creation with `list-lots`.
5. Confirm inventory update with `check-inventory`.
