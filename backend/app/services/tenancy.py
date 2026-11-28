"""Tenant isolation helpers. Every lookup is scoped by company_id."""
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import AuditLog, AuthSession, User


def hash_password(pw: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)
    return f"pbkdf2${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    _, salt, dk = stored.split("$")
    return secrets.compare_digest(hash_password(pw, bytes.fromhex(salt)), stored)


def create_session(db: Session, user: User) -> str:
    token = secrets.token_hex(32)
    db.add(AuthSession(token=token, user_id=user.id,
                       expires_at=datetime.now(timezone.utc) + timedelta(hours=config.SESSION_HOURS)))
    db.flush()
    return token


def user_for_token(db: Session, token: str) -> User | None:
    s = db.get(AuthSession, token)
    if not s or s.expires_at < datetime.now(timezone.utc):
        return None
    u = db.get(User, s.user_id)
    return u if u is not None and u.active else None


def get_owned(db: Session, model, id_: str, user_or_company) -> object:
    company_id = getattr(user_or_company, "company_id", user_or_company)
    obj = db.execute(select(model).where(model.id == id_, model.company_id == company_id)).scalar_one_or_none()
    if obj is None:
        # 404 rather than 403 so ids belonging to other tenants are not confirmed to exist.
        raise HTTPException(404, f"{model.__name__} not found")
    return obj


def audit(db: Session, company_id, entity, entity_id, action, *, user_id=None, project_id=None,
          before=None, after=None, reason=""):
    db.add(AuditLog(company_id=company_id, project_id=project_id, user_id=user_id, entity=entity,
                    entity_id=entity_id, action=action, before=before, after=after, reason=reason))
