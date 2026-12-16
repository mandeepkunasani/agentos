"""JWT auth with rotating refresh tokens, platform + workspace RBAC, audit logging."""
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import AuditLog, Membership, RefreshToken, User, Workspace

settings = get_settings()
bearer = HTTPBearer(auto_error=False)


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


def _now():
    return datetime.now(timezone.utc)


def create_access_token(user: User) -> str:
    return jwt.encode({"sub": str(user.id), "type": "access", "exp": _now() + timedelta(minutes=settings.access_token_minutes)}, settings.jwt_secret, settings.jwt_algorithm)


def create_refresh_token(db: Session, user: User) -> str:
    jti = uuid.uuid4().hex
    exp = _now() + timedelta(days=settings.refresh_token_days)
    db.add(RefreshToken(user_id=user.id, jti=jti, expires_at=exp.replace(tzinfo=None)))
    db.commit()
    return jwt.encode({"sub": str(user.id), "jti": jti, "type": "refresh", "exp": exp}, settings.jwt_secret, settings.jwt_algorithm)


def decode_token(token: str, kind: str) -> dict:
    try:
        data = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError:
        raise HTTPException(401, "Invalid or expired token")
    if data.get("type") != kind:
        raise HTTPException(401, "Wrong token type")
    return data


def user_from_token(db: Session, token: str) -> User:
    u = db.get(User, int(decode_token(token, "access")["sub"]))
    if not u or not u.is_active:
        raise HTTPException(401, "User inactive")
    return u


def get_current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    if not creds:
        raise HTTPException(401, "Not authenticated")
    return user_from_token(db, creds.credentials)


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Platform admin only")
    return user


@dataclass
class Ctx:
    user: User
    workspace: Workspace
    role: str  # owner | member

    @property
    def ws_id(self) -> int:
        return self.workspace.id

    @property
    def is_owner(self) -> bool:
        return self.role == "owner" or self.user.role == "admin"

    def require_owner(self):
        if not self.is_owner:
            raise HTTPException(403, "Workspace owner role required")


def get_ctx(x_workspace_id: int | None = Header(default=None), user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Ctx:
    q = select(Membership).where(Membership.user_id == user.id)
    if x_workspace_id:
        q = q.where(Membership.workspace_id == x_workspace_id)
    m = db.scalars(q.order_by(Membership.workspace_id)).first()
    if m:
        return Ctx(user, db.get(Workspace, m.workspace_id), m.role)
    if user.role == "admin" and x_workspace_id and (ws := db.get(Workspace, x_workspace_id)):
        return Ctx(user, ws, "owner")
    raise HTTPException(403, "You are not a member of this workspace")


def owner_ctx(ctx: Ctx = Depends(get_ctx)) -> Ctx:
    ctx.require_owner()
    return ctx


def audit(db: Session, who, action: str, entity: str | None = None, details: dict | None = None):
    user = who.user if isinstance(who, Ctx) else who
    ws = who.ws_id if isinstance(who, Ctx) else None
    db.add(AuditLog(workspace_id=ws, user_id=user.id if user else None, action=action, entity=entity, details=details))
    db.commit()
