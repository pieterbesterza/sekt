"""Plans for the pricing page. Buying is switched off (SEKT_BILLING=0) until a payment provider is connected."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..config import settings
from ..plans import PLANS, public_plans
from ..security import current_user

router = APIRouter(prefix="/api", tags=["billing"])


@router.get("/plans")
def plans() -> dict:
    return {"plans": public_plans(), "billing_enabled": settings.billing_enabled, "currency": "USD"}


class CheckoutIn(BaseModel):
    plan: str
    period: str = "month"


@router.post("/billing/checkout")
def checkout(body: CheckoutIn, u: dict = Depends(current_user)) -> dict:
    if body.plan not in PLANS or body.plan == "free" or body.period not in ("month", "year"):
        raise HTTPException(400, "Unknown plan")
    if not settings.billing_enabled:
        raise HTTPException(503, "Paid plans aren't available yet. They're coming soon.")
    raise HTTPException(501, "No payment provider is connected yet.")
