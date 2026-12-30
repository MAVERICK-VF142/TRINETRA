import uuid
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy import ColumnElement, Select, select, true
from sqlalchemy.orm import Session

from godseye.auth import service
from godseye.auth.models import AuthSession, User, user_sites
from godseye.auth.permissions import ORG_WIDE_ROLES, ROLE_PERMISSIONS, Permission, Role
from godseye.core.db import get_db
from godseye.core.errors import ApiError, not_found
from godseye.sites.models import Site

COOKIE = "godseye_session"
CSRF_HEADER = "x-godseye-csrf"


@dataclass(frozen=True)
class Principal:
    user: User
    session: AuthSession

    @property
    def is_super(self) -> bool:
        return self.user.role == Role.SUPER_ADMIN

    def can(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS[Role(self.user.role)]

    def site_scope(self) -> ColumnElement[bool]:
        """Condition on ``Site`` limiting a query to the sites this user may see."""
        if self.is_super:
            return true()
        in_org = Site.organization_id == self.user.organization_id
        if self.user.role in ORG_WIDE_ROLES:
            return in_org
        assigned: Select = select(user_sites.c.site_id).where(user_sites.c.user_id == self.user.id)
        return in_org & Site.id.in_(assigned)


def get_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        token = request.cookies.get(COOKIE, "")
        # A cross-site page cannot set a custom header without passing a CORS preflight,
        # and this API answers none.
        if (
            token
            and request.method not in ("GET", "HEAD", "OPTIONS")
            and CSRF_HEADER not in request.headers
        ):
            raise ApiError(
                403, "csrf", f"Cookie-authenticated writes need the {CSRF_HEADER} header"
            )
    session = service.resolve_session(db, token) if token else None
    if session is None:
        raise ApiError(401, "unauthenticated", "Sign in to continue")
    return Principal(session.user, session)


def require(permission: Permission) -> Callable[..., Principal]:
    def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.can(permission):
            raise ApiError(403, "forbidden", "Your role does not allow this")
        return principal

    return dependency


def get_site(db: Session, principal: Principal, site_id: uuid.UUID) -> Site:
    """Load a site in scope. Out-of-scope sites are 404, so their ids are not confirmed."""
    site = db.scalar(select(Site).where(Site.id == site_id, principal.site_scope()))
    if site is None:
        raise not_found("Site")
    return site


def principal_for_session(db: Session, session_id: uuid.UUID) -> Principal | None:
    """Rebuild a principal outside a request. None once the session has ended."""
    session = db.get(AuthSession, session_id)
    return Principal(session.user, session) if service.is_live(session) else None
