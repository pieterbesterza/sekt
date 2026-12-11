"""SEKT Advent: the holiday calendar (see app/advent.py)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from .. import advent
from ..security import current_user, limiter
from ..store import USERS, db

router = APIRouter(prefix="/api/advent", tags=["advent"])


@router.get("")
def calendar(tz: int = 0, u: dict = Depends(current_user)) -> dict:
    """tz: the browser's UTC offset in minutes (east positive), so each door opens on the user's own date."""
    return advent.view(u, tz)


@router.post("/{day}/open")
def open_door(day: int, tz: int = 0, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"advent:{u['id']}", 40, 3600)
    try:
        out = advent.open_door(u, day, tz)
    except advent.DoorError as e:
        raise HTTPException(400, str(e)) from e
    return {**out, "calendar": advent.view(db().get(USERS, u["id"]) or u, tz)}
