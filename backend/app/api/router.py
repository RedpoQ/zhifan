from fastapi import APIRouter

from app.api.desktop_config import router as desktop_router
from app.api.documents import router as documents_router
from app.api.routes.mock import router as mock_router

api_router = APIRouter(prefix="/api")
api_router.include_router(mock_router)
api_router.include_router(documents_router)
api_router.include_router(desktop_router)
