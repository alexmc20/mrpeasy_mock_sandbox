from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from server.config import cors_origins
from server.database import init_db
from server.routers.inventory import router as inventory_router
from server.routers.items import router as items_router
from server.routers.lots import router as lots_router
from server.routers.manufacturing_orders import router as manufacturing_orders_router


app = FastAPI(title="MRPeasy Mock API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()


app.include_router(manufacturing_orders_router)
app.include_router(inventory_router)
app.include_router(items_router)
app.include_router(lots_router)
