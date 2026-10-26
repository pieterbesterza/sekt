from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import User, get_session
from ..security import (check_csrf, client_ip, csrf_token, current_user, dummy_verify, hash_password, limiter,
                        login_session, verify_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")


class SignupIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(min_length=8, max_length=200)
    name: str = Field("", max_length=120)


class LoginIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=200)


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name or u.email.split("@")[0]}


@router.get("/me")
def me(request: Request, s: Session = Depends(get_session)) -> dict:
    uid = request.session.get("uid")
    user = s.get(User, uid) if uid else None
    return {"user": user_out(user) if user else None, "csrf": csrf_token(request)}


@router.post("/signup")
def signup(body: SignupIn, request: Request, s: Session = Depends(get_session)) -> dict:
    check_csrf(request)
    limiter.hit(f"signup:{client_ip(request)}", 10, 3600)
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "That doesn't look like an email address")
    if body.password.lower() in {"password", "password1", "12345678", "qwertyui"} or len(set(body.password)) < 4:
        raise HTTPException(400, "Please choose a less guessable password")
    if s.scalar(select(func.count()).select_from(User).where(User.email == email)):
        raise HTTPException(409, "An account with that email already exists. Try logging in.")
    user = User(email=email, name=body.name.strip()[:120], password_hash=hash_password(body.password))
    s.add(user)
    s.flush()
    login_session(request, user)
    return {"user": user_out(user), "csrf": request.session["csrf"]}


@router.post("/login")
def login(body: LoginIn, request: Request, s: Session = Depends(get_session)) -> dict:
    check_csrf(request)
    email = body.email.strip().lower()
    limiter.hit(f"login-ip:{client_ip(request)}", 20, 900)
    limiter.hit(f"login-email:{email}", 8, 900)
    user = s.scalars(select(User).where(User.email == email)).first()
    if not user:
        dummy_verify()
        raise HTTPException(401, "Wrong email or password")
    if not verify_password(user.password_hash, body.password):
        raise HTTPException(401, "Wrong email or password")
    login_session(request, user)
    return {"user": user_out(user), "csrf": request.session["csrf"]}


@router.post("/logout")
def logout(request: Request, user: User = Depends(current_user)) -> dict:
    request.session.clear()
    return {"ok": True, "csrf": csrf_token(request)}
