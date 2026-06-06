from fastapi import APIRouter

from app.api.routes.mock import router as mock_router

api_router = APIRouter(prefix="/api")
api_router.include_router(mock_router)
