"""Public legal endpoints: copyright takedown notices (DMCA s512 / ECTA s77) and abuse reports."""
from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, EmailStr, Field

from ..config import PRIVACY_VERSION, TERMS_VERSION
from ..security import client_ip, limiter
from ..store import REPORTS, TAKEDOWNS, db, new_id, now_iso

router = APIRouter(prefix="/api/legal", tags=["legal"])


@router.get("/versions")
def versions() -> dict:
    return {"terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION,
            "operator": "Techlinx Business Solutions (Pty) Ltd", "brand": "SEKT",
            "contacts": {"support": "support@sektvideo.com", "privacy": "privacy@sektvideo.com",
                         "legal": "legal@sektvideo.com", "copyright": "copyright@sektvideo.com"}}


class TakedownIn(BaseModel):
    complainant_name: str = Field(min_length=2, max_length=120)
    complainant_email: EmailStr
    complainant_address: str = Field(min_length=5, max_length=400)  # ECTA s77(1)(a) requires an address
    capacity: str = Field(max_length=120, default="Rights holder")
    work_description: str = Field(min_length=10, max_length=2000)
    infringing_material: str = Field(min_length=5, max_length=2000)  # link, project/export id, description
    remedial_action: str = Field(min_length=5, max_length=500)
    good_faith: bool
    accurate_under_penalty: bool
    signature: str = Field(min_length=2, max_length=120)


@router.post("/takedown")
def takedown(body: TakedownIn, request: Request) -> dict:
    ip = client_ip(request)
    limiter.hit(f"takedown:{ip}", 5, 3600)
    if not (body.good_faith and body.accurate_under_penalty):
        return {"ok": False, "detail": "A valid notice must include both statements."}
    ref = new_id()[:10].upper()
    db().put(TAKEDOWNS, ref, {**body.model_dump(), "complainant_email": str(body.complainant_email),
                              "status": "received", "ip": ip, "created_at": now_iso(), "notes": []})
    return {"ok": True, "reference": ref,
            "message": f"Notice received (reference {ref}). We review notices promptly and will contact you by email."}


class ReportIn(BaseModel):
    reason: str = Field(pattern="^(csam|violence|harassment|privacy|impersonation|copyright|other)$")
    details: str = Field(min_length=5, max_length=2000)
    where: str = Field("", max_length=500)
    contact_email: EmailStr | None = None


@router.post("/report")
def report(body: ReportIn, request: Request) -> dict:
    ip = client_ip(request)
    limiter.hit(f"report:{ip}", 10, 3600)
    ref = new_id()[:10].upper()
    db().put(REPORTS, ref, {**body.model_dump(), "contact_email": str(body.contact_email or ""),
                            "priority": "urgent" if body.reason == "csam" else "normal", "status": "received",
                            "ip": ip, "created_at": now_iso()})
    return {"ok": True, "reference": ref}
