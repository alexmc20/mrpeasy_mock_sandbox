from __future__ import annotations

import time
from datetime import date
from pathlib import Path

from sqlalchemy import Date, Float, ForeignKey, Integer, String, Text, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker


ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"
DB_PATH = DATA_DIR / "mrpeasy_mock.db"
DATABASE_URL = f"sqlite:///{DB_PATH}"


class Base(DeclarativeBase):
    pass


class StockItem(Base):
    __tablename__ = "stock_items"

    article_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(512), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    avg_cost: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    group_code: Mapped[str | None] = mapped_column(String(255), nullable=True)
    group_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    mrp_data: Mapped[str | None] = mapped_column(Text, nullable=True)

    manufacturing_orders: Mapped[list["ManufacturingOrder"]] = relationship(back_populates="stock_item")
    stock_lots: Mapped[list["StockLot"]] = relationship(back_populates="stock_item")


class ManufacturingOrder(Base):
    __tablename__ = "manufacturing_orders"

    man_ord_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("stock_items.article_id"), nullable=False, index=True)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    finish_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    bom_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created: Mapped[int] = mapped_column(Integer, nullable=False, default=lambda: int(time.time()))

    stock_item: Mapped["StockItem"] = relationship(back_populates="manufacturing_orders")
    lots: Mapped[list["StockLot"]] = relationship(back_populates="manufacturing_order")


class StockLot(Base):
    __tablename__ = "stock_lots"

    lot_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("stock_items.article_id"), nullable=False, index=True)
    man_ord_id: Mapped[int | None] = mapped_column(ForeignKey("manufacturing_orders.man_ord_id"), nullable=True, index=True)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    available: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    unit_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    created: Mapped[int] = mapped_column(Integer, nullable=False, default=lambda: int(time.time()))

    stock_item: Mapped["StockItem"] = relationship(back_populates="stock_lots")
    manufacturing_order: Mapped["ManufacturingOrder | None"] = relationship(back_populates="lots")


engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def seed_stock_items(db: Session) -> None:
    if db.query(StockItem).count() > 0:
        return

    db.add_all(
        [
            StockItem(article_id=1, code="FG-001", title="Finished Good A", unit="pcs", avg_cost=12.5),
            StockItem(article_id=2, code="FG-002", title="Finished Good B", unit="pcs", avg_cost=8.0),
            StockItem(article_id=3, code="RM-001", title="Raw Material A", unit="kg", avg_cost=3.25),
            StockItem(article_id=4, code="SUB-001", title="Subassembly A", unit="pcs", avg_cost=15.0),
        ]
    )
    db.commit()


def _sqlite_table_columns(conn, table: str) -> set[str]:
    rows = conn.execute(text(f'PRAGMA table_info("{table}")')).fetchall()
    return {r[1] for r in rows}


def migrate_sqlite_schema() -> None:
    """Add columns introduced after first DB create (SQLite has no ALTER in ORM)."""
    with engine.begin() as conn:
        cols = _sqlite_table_columns(conn, "stock_items")
        if "avg_cost" not in cols:
            conn.execute(text("ALTER TABLE stock_items ADD COLUMN avg_cost REAL NOT NULL DEFAULT 0"))
        if "group_code" not in cols:
            conn.execute(text("ALTER TABLE stock_items ADD COLUMN group_code VARCHAR(255)"))
        if "group_title" not in cols:
            conn.execute(text("ALTER TABLE stock_items ADD COLUMN group_title VARCHAR(512)"))
        if "mrp_data" not in cols:
            conn.execute(text("ALTER TABLE stock_items ADD COLUMN mrp_data TEXT"))
        lot_cols = _sqlite_table_columns(conn, "stock_lots")
        if "unit_cost" not in lot_cols:
            conn.execute(text("ALTER TABLE stock_lots ADD COLUMN unit_cost REAL"))


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    migrate_sqlite_schema()
    with SessionLocal() as db:
        seed_stock_items(db)
