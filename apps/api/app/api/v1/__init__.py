from fastapi import APIRouter

from app.api.v1.applications import router as applications_router
from app.api.v1.auth import router as auth_router
from app.api.v1.automation import router as automation_router
from app.api.v1.jobs import router as jobs_router
from app.api.v1.profile import router as profile_router
from app.api.v1.subscriptions import router as subscriptions_router
from app.api.v1.templates import router as templates_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth_router)
api_router.include_router(profile_router)
api_router.include_router(jobs_router)
api_router.include_router(applications_router)
api_router.include_router(automation_router)
api_router.include_router(templates_router)
api_router.include_router(subscriptions_router)
