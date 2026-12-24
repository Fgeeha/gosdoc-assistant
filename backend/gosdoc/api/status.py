"""Состояние системы, видимое всем пользователям."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from gosdoc.api.deps import current_user
from gosdoc.core.config import get_settings
from gosdoc.core.llm_status import is_available

router = APIRouter(prefix="/api/status", tags=["status"], dependencies=[Depends(current_user)])


class LlmStatus(BaseModel):
    available: bool | None  # None — ещё не проверяли


@router.get("/llm", response_model=LlmStatus)
def llm_status() -> LlmStatus:
    """Без причины сбоя: в ней могут быть внутренние адреса, она пишется в лог."""
    return LlmStatus(available=is_available(get_settings()))
