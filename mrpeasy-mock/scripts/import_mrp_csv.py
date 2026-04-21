#!/usr/bin/env python3
"""Import MRP articles and/or inventory CSV exports into the mock SQLite database."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.database import init_db  # noqa: E402
from server.database import SessionLocal  # noqa: E402
from server.mrp_import import run_both  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--articles", type=Path, help="Articles page CSV (e.g. mrp_import_articles_*.csv)")
    parser.add_argument("--inventory", type=Path, help="Inventory page CSV (e.g. mrp_import_inventory_*.csv)")
    args = parser.parse_args()
    if not args.articles and not args.inventory:
        parser.error("Provide at least one of --articles / --inventory")

    init_db()
    db = SessionLocal()
    try:
        na, ni = run_both(db, args.articles, args.inventory)
        print(f"Imported article rows: {na}, inventory rows: {ni}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
