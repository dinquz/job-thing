"""Aggregate API v1 routes."""

from __future__ import annotations

from fastapi import APIRouter

from .health import router as health_router
from .jobs import router as jobs_router
from .matches import router as matches_router
from .milestone_1 import router as milestone_1_router
from .profile import router as profile_router
from .applications import router as applications_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(milestone_1_router)
api_router.include_router(jobs_router)
api_router.include_router(matches_router)
api_router.include_router(profile_router)
api_router.include_router(applications_router)
