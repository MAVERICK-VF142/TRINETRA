import uuid
from datetime import datetime
from typing import Annotated

import pyotp
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from godseye.audit import service as audit
from godseye.auth import service
from godseye.auth.deps import COOKIE, Principal, get_principal, require
from godseye.auth.models import User
from godseye.auth.permissions import ORG_WIDE_ROLES, ROLE_PERMISSIONS, Permission, Role
from godseye.core.config import get_settings
from godseye.core.db import get_db
from godseye.core.errors import ApiError, not_found
from godseye.sites.models import Organization, Site

router = APIRouter(prefix="/api/v1", tags=["auth"])

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$"
    ),
]
NewPassword = Annotated[SecretStr, Field(min_length=12, max_length=128)]
Password = Annotated[SecretStr, Field(max_length=128)]
Code = Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class LoginIn(BaseModel):
    email: Email
    password: Password
    code: Code | None = None


class LoginOut(BaseModel):
    token: str
    expires_at: datetime


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    organization_id: uuid.UUID | None
    email: str
    display_name: str
    role: Role
    is_active: bool
    mfa_enabled: bool
    site_ids: list[uuid.UUID]

    @classmethod
    def of(cls, user: User) -> "UserOut":
        fields = {k: getattr(user, k) for k in cls.model_fields if k != "site_ids"}
        return cls(**fields, site_ids=[s.id for s in user.sites])


class MeOut(BaseModel):
    user: UserOut
    permissions: list[Permission]


class PasswordChangeIn(BaseModel):
    current_password: Password
    new_password: NewPassword


class MfaStartIn(BaseModel):
    password: Password


class MfaStartOut(BaseModel):
    secret: str
    otpauth_uri: str


class MfaConfirmIn(BaseModel):
    code: Code


class UserIn(BaseModel):
    organization_id: uuid.UUID | None = None
    email: Email
    display_name: Name
    password: NewPassword
    role: Role
    site_ids: list[uuid.UUID] = []


class UserPatch(BaseModel):
    display_name: Name | None = None
    role: Role | None = None
    is_active: bool | None = None
    site_ids: list[uuid.UUID] | None = None
    reset_mfa: bool = False
    new_password: NewPassword | None = None


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/auth/login", response_model=LoginOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = _ip(request)
    try:
        user = service.authenticate(db, body.email, body.password.get_secret_value(), body.code, ip)
    except ApiError as exc:
        if exc.code != "mfa_required":
            known = db.scalar(select(User).where(func.lower(User.email) == body.email))
            audit.record(
                db,
                "auth.login_failed",
                request=request,
                organization_id=known.organization_id if known else None,
                details={"email": body.email, "reason": exc.code},
            )
            db.commit()
        raise
    token, session = service.create_session(db, user, ip)
    audit.record(db, "auth.login", request=request, actor=user)
    db.commit()
    settings = get_settings()
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.session_absolute_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )
    return LoginOut(token=token, expires_at=session.expires_at)


@router.post("/auth/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    db.delete(principal.session)
    audit.record(db, "auth.logout", request=request, actor=principal.user)
    db.commit()
    response.delete_cookie(COOKIE, path="/")


@router.get("/auth/me", response_model=MeOut)
def me(principal: Principal = Depends(get_principal)):
    permissions = sorted(ROLE_PERMISSIONS[Role(principal.user.role)])
    return MeOut(user=UserOut.of(principal.user), permissions=permissions)


def _confirm_password(
    db: Session, principal: Principal, password: SecretStr, request: Request
) -> None:
    """Re-check the password, so a borrowed session cannot take over the account."""
    user = principal.user
    # Same throttle as sign-in: a stolen session must not allow unlimited guessing.
    service.check_throttle(db, user.email.lower(), _ip(request))
    if not service.verify_password(user.password_hash, password.get_secret_value()):
        service.note_failure(db, user.email.lower(), _ip(request))
        db.commit()
        raise ApiError(403, "invalid_credentials", "Incorrect password")


@router.post("/auth/password", status_code=204)
def change_password(
    body: PasswordChangeIn,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    _confirm_password(db, principal, body.current_password, request)
    principal.user.password_hash = service.hash_password(body.new_password.get_secret_value())
    service.revoke_sessions(db, principal.user.id, keep=principal.session.id)
    audit.record(db, "auth.password_changed", request=request, actor=principal.user)
    db.commit()


@router.post("/auth/mfa/start", response_model=MfaStartOut)
def mfa_start(
    body: MfaStartIn,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    _confirm_password(db, principal, body.password, request)
    if principal.user.mfa_enabled:
        raise ApiError(409, "mfa_already_enabled", "Ask an administrator to reset MFA first")
    secret = service.start_totp(principal.user)
    db.commit()
    uri = pyotp.TOTP(secret).provisioning_uri(principal.user.email, issuer_name="GOD'S EYE")
    return MfaStartOut(secret=secret, otpauth_uri=uri)


@router.post("/auth/mfa/confirm", status_code=204)
def mfa_confirm(
    body: MfaConfirmIn,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    if principal.user.mfa_enabled:
        raise ApiError(409, "mfa_already_enabled", "MFA is already enabled")
    if not service.consume_totp(db, principal.user, body.code):
        raise ApiError(400, "invalid_mfa_code", "Incorrect code")
    principal.user.mfa_enabled = True
    service.revoke_sessions(db, principal.user.id, keep=principal.session.id)
    audit.record(db, "auth.mfa_enabled", request=request, actor=principal.user)
    db.commit()


# --- User administration ---------------------------------------------------------------


def _check_role_ceiling(principal: Principal, role: Role) -> None:
    if not principal.is_super and role in (Role.SUPER_ADMIN, Role.ORG_ADMIN):
        raise ApiError(403, "forbidden", "Only a super administrator can manage this role")


def _load_sites(db: Session, organization_id: uuid.UUID | None, role: Role, ids: list[uuid.UUID]):
    if not ids:
        return []
    if role in ORG_WIDE_ROLES or role == Role.SUPER_ADMIN:
        raise ApiError(422, "invalid_sites", "This role is not assigned to individual sites")
    sites = db.scalars(
        select(Site).where(Site.id.in_(ids), Site.organization_id == organization_id)
    ).all()
    if len(sites) != len(set(ids)):
        raise not_found("Site")
    return list(sites)


def _get_user(db: Session, principal: Principal, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None or not (
        principal.is_super or user.organization_id == principal.user.organization_id
    ):
        raise not_found("User")
    return user


@router.get("/users", response_model=list[UserOut], tags=["users"])
def list_users(
    principal: Principal = Depends(require(Permission.USER_MANAGE)),
    db: Session = Depends(get_db),
):
    query = select(User).order_by(User.email)
    if not principal.is_super:
        query = query.where(User.organization_id == principal.user.organization_id)
    return [UserOut.of(u) for u in db.scalars(query)]


@router.post("/users", response_model=UserOut, status_code=201, tags=["users"])
def create_user(
    body: UserIn,
    request: Request,
    principal: Principal = Depends(require(Permission.USER_MANAGE)),
    db: Session = Depends(get_db),
):
    _check_role_ceiling(principal, body.role)
    org_id = body.organization_id if principal.is_super else principal.user.organization_id
    if (body.role == Role.SUPER_ADMIN) != (org_id is None):
        raise ApiError(
            422, "invalid_organization", "Every role except super_admin needs an organization"
        )
    if org_id and db.get(Organization, org_id) is None:
        raise not_found("Organization")
    user = User(
        organization_id=org_id,
        email=body.email,
        display_name=body.display_name,
        password_hash=service.hash_password(body.password.get_secret_value()),
        role=body.role,
        sites=_load_sites(db, org_id, body.role, body.site_ids),
    )
    db.add(user)
    db.flush()
    audit.record(
        db,
        "user.created",
        request=request,
        actor=principal.user,
        target_type="user",
        target_id=user.id,
        organization_id=org_id,
        details={"email": user.email, "role": user.role},
    )
    db.commit()
    return UserOut.of(user)


@router.patch("/users/{user_id}", response_model=UserOut, tags=["users"])
def update_user(
    user_id: uuid.UUID,
    body: UserPatch,
    request: Request,
    principal: Principal = Depends(require(Permission.USER_MANAGE)),
    db: Session = Depends(get_db),
):
    user = _get_user(db, principal, user_id)
    if user.id == principal.user.id:
        raise ApiError(409, "self_modification", "Another administrator must change your account")
    _check_role_ceiling(principal, Role(user.role))
    changes = body.model_dump(exclude_unset=True, exclude={"new_password"})
    role = body.role or Role(user.role)
    if body.role:
        _check_role_ceiling(principal, body.role)
        if (body.role == Role.SUPER_ADMIN) != (user.organization_id is None):
            raise ApiError(422, "invalid_role", "Cannot change a user to or from super_admin")
        user.role = body.role
        if body.site_ids is None and body.role in ORG_WIDE_ROLES:
            user.sites = []
    if body.site_ids is not None:
        user.sites = _load_sites(db, user.organization_id, role, body.site_ids)
    if body.display_name:
        user.display_name = body.display_name
    if body.is_active is not None:
        user.is_active = body.is_active
    if body.reset_mfa:
        user.mfa_enabled, user.totp_secret_encrypted, user.totp_last_step = False, None, None
    if body.new_password:
        user.password_hash = service.hash_password(body.new_password.get_secret_value())
        changes["password_reset"] = True
    if body.is_active is False or body.reset_mfa or body.new_password or body.role:
        service.revoke_sessions(db, user.id)
    audit.record(
        db,
        "user.updated",
        request=request,
        actor=principal.user,
        target_type="user",
        target_id=user.id,
        organization_id=user.organization_id,
        details={
            k: [str(i) for i in v] if k == "site_ids" and v else v for k, v in changes.items()
        },
    )
    db.commit()
    return UserOut.of(user)
