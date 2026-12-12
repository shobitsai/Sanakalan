"""
API routers — one module per resource.

`rest_router` is mounted under `app.api_prefix`, `ws_router` under
`app.ws_prefix` (both from config.py).
"""

from fastapi import APIRouter

from app.api.routers import (
    agent_ws, documents, formatting, journals, latex, requirements, reviews, sessions, system, validation, versions,
    workflow,
)

rest_router = APIRouter()
for _module in (system, journals, sessions, formatting, versions, documents, latex, validation, workflow, requirements,
                reviews):
    rest_router.include_router(_module.router)

ws_router = agent_ws.router

__all__ = ["rest_router", "ws_router"]
