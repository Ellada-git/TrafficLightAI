from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.server.application.pg_listener import PgListener
from src.server.application.routers import (
    auth,
    control,
    network,
    reference,
    signals,
    users,
    ws,
)
from src.server.application.ws_hub import CLOSE_GOING_AWAY, hub
from src.shared.db import dispose_async_engine

API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    listener = PgListener(hub)
    listener.start()
    try:
        yield
    finally:
        await listener.stop()
        hub.close_all(CLOSE_GOING_AWAY)
        await dispose_async_engine()

app = FastAPI(
    title="TrafficLightAI API",
    description="API системы интеллектуального управления светофорами",
    version="0.6.0",
    lifespan=lifespan,
)

app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(users.router, prefix=API_PREFIX)
app.include_router(reference.router, prefix=API_PREFIX)
app.include_router(network.router, prefix=API_PREFIX)
app.include_router(signals.router, prefix=API_PREFIX)
app.include_router(control.router, prefix=API_PREFIX)
app.include_router(ws.router, prefix=API_PREFIX)

@app.get("/")
async def root():
    return {
        "message": "TrafficLightAI server is running",
        "status": "ok",
    }

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
    }