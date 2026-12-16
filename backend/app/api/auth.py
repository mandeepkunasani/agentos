from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..infra import client_key, rate_limit
from ..models import Membership, RefreshToken, User, Workspace
from ..security import (Ctx, audit, get_ctx, create_access_token, create_refresh_token, decode_token, get_current_user, hash_password, owner_ctx,
                        verify_password)

router = APIRouter(tags=["auth & workspaces"])
settings = get_settings()
EMAIL = r"^[^@\s]+@[^@\s]+\.[A-Za-z0-9-]+$"


class LoginIn(BaseModel):
    email: str = Field(pattern=EMAIL, max_length=255)
    password: str


class RegisterIn(BaseModel):
    email: str = Field(pattern=EMAIL, max_length=255)
    full_name: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=10, max_length=128)
    workspace_name: str = Field("My Workspace", min_length=2, max_length=128)


class RefreshIn(BaseModel):
    refresh_token: str | None = None


class PasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=128)


def _tokens(db, u):
    return {"access_token": create_access_token(u), "refresh_token": create_refresh_token(db, u), "token_type": "bearer"}


@router.post("/auth/register", status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    if not settings.allow_registration:
        raise HTTPException(403, "Registration is disabled")
    rate_limit(f"register:{client_key(request)}", settings.auth_rate_limit_per_minute)
    if db.scalar(select(User).where(User.email == body.email.lower())):
        raise HTTPException(409, "Email already registered")
    if not any(c.isdigit() for c in body.password) or not any(c.isalpha() for c in body.password):
        raise HTTPException(422, "Password must contain letters and numbers")
    u = User(email=body.email.lower(), full_name=body.full_name, hashed_password=hash_password(body.password))
    db.add(u)
    db.flush()
    ws = Workspace(name=body.workspace_name, created_by=u.id, settings={})
    db.add(ws)
    db.flush()
    db.add(Membership(user_id=u.id, workspace_id=ws.id, role="owner"))
    db.commit()
    audit(db, u, "auth.register", f"user:{u.id}", {"workspace_id": ws.id})
    return _tokens(db, u)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    rate_limit(f"login:{client_key(request)}", settings.auth_rate_limit_per_minute)
    u = db.scalar(select(User).where(User.email == body.email.lower()))
    if not u or not u.is_active or not verify_password(body.password, u.hashed_password):
        audit(db, None, "auth.login_failed", None, {"email": body.email})
        raise HTTPException(401, "Invalid email or password")
    audit(db, u, "auth.login", f"user:{u.id}")
    return _tokens(db, u)


@router.post("/auth/refresh")
def refresh(body: RefreshIn, db: Session = Depends(get_db)):
    if not body.refresh_token:
        raise HTTPException(401, "Missing refresh token")
    data = decode_token(body.refresh_token, "refresh")
    rt = db.scalar(select(RefreshToken).where(RefreshToken.jti == data["jti"]))
    if not rt or rt.revoked or rt.expires_at < datetime.now(timezone.utc).replace(tzinfo=None):
        raise HTTPException(401, "Refresh token revoked or expired")
    rt.revoked = True
    db.commit()
    u = db.get(User, rt.user_id)
    if not u or not u.is_active:
        raise HTTPException(401, "User inactive")
    return _tokens(db, u)


@router.post("/auth/logout")
def logout(body: RefreshIn, db: Session = Depends(get_db)):
    try:
        if body.refresh_token:
            rt = db.scalar(select(RefreshToken).where(RefreshToken.jti == decode_token(body.refresh_token, "refresh")["jti"]))
            if rt:
                rt.revoked = True
                db.commit()
    except HTTPException:
        pass
    return {"ok": True}


@router.get("/auth/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(Membership, Workspace).join(Workspace, Workspace.id == Membership.workspace_id).where(Membership.user_id == user.id).order_by(Workspace.id)).all()
    wss = [{"id": w.id, "name": w.name, "role": m.role} for m, w in rows]
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "platform_role": user.role, "role": wss[0]["role"] if wss else "member", "workspaces": wss}


@router.post("/auth/password")
def change_password(body: PasswordIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, user.hashed_password):
        raise HTTPException(400, "Current password is incorrect")
    user.hashed_password = hash_password(body.new_password)
    for rt in db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked.is_(False))):
        rt.revoked = True
    db.commit()
    audit(db, user, "auth.password_changed", f"user:{user.id}")
    return {"ok": True}


# ---------------- workspace settings & members ----------------
class WsSettingsIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=128)
    enabled_tools: list[str] | None = None


@router.get("/workspace")
def get_ws(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    from ..tools.registry import TOOLS, workspace_enabled

    members = db.execute(select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.workspace_id == ctx.ws_id)).all()
    return {"id": ctx.ws_id, "name": ctx.workspace.name, "your_role": ctx.role, "enabled_tools": workspace_enabled(db, ctx.ws_id),
            "available_tools": [{"name": k, "description": v["description"]} for k, v in TOOLS.items()],
            "members": [{"user_id": u.id, "email": u.email, "full_name": u.full_name, "role": m.role} for m, u in members]}


@router.patch("/workspace")
def patch_ws(body: WsSettingsIn, ctx: Ctx = Depends(owner_ctx), db: Session = Depends(get_db)):
    from ..tools.registry import TOOLS

    ws = db.get(Workspace, ctx.ws_id)
    if body.name:
        ws.name = body.name
    if body.enabled_tools is not None:
        bad = [t for t in body.enabled_tools if t not in TOOLS]
        if bad:
            raise HTTPException(422, f"Unknown tools {bad}")
        ws.settings = {**(ws.settings or {}), "enabled_tools": body.enabled_tools}
    db.commit()
    audit(db, ctx, "workspace.update", f"workspace:{ws.id}", body.model_dump(exclude_none=True))
    return {"ok": True}


class MemberIn(BaseModel):
    email: str = Field(pattern=EMAIL)
    role: str = Field(pattern="^(owner|member)$")


@router.post("/workspace/members", status_code=201)
def add_member(body: MemberIn, ctx: Ctx = Depends(owner_ctx), db: Session = Depends(get_db)):
    u = db.scalar(select(User).where(User.email == body.email.lower()))
    if not u:
        raise HTTPException(404, "No user with that email — ask them to register first")
    m = db.scalar(select(Membership).where(Membership.user_id == u.id, Membership.workspace_id == ctx.ws_id))
    if m:
        m.role = body.role
    else:
        db.add(Membership(user_id=u.id, workspace_id=ctx.ws_id, role=body.role))
    db.commit()
    audit(db, ctx, "member.upsert", f"user:{u.id}", {"role": body.role})
    return {"user_id": u.id, "role": body.role}


@router.delete("/workspace/members/{user_id}", status_code=204)
def remove_member(user_id: int, ctx: Ctx = Depends(owner_ctx), db: Session = Depends(get_db)):
    if user_id == ctx.user.id:
        raise HTTPException(400, "You cannot remove yourself")
    m = db.scalar(select(Membership).where(Membership.user_id == user_id, Membership.workspace_id == ctx.ws_id))
    if m:
        db.delete(m)
        db.commit()
        audit(db, ctx, "member.remove", f"user:{user_id}")
