import ipaddress
import uuid
from typing import Annotated
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, Request
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from godseye.audit import service as audit
from godseye.auth.deps import Principal, get_site, require
from godseye.auth.permissions import Permission
from godseye.core.db import get_db
from godseye.core.errors import ApiError, not_found
from godseye.sites.models import Location, LocationKind, Organization, Site

router = APIRouter(prefix="/api/v1", tags=["sites"])


def _timezone(value: str) -> str:
    if value not in available_timezones():
        raise ValueError("unknown timezone")
    return value


def _network(value: str) -> str:
    network = ipaddress.ip_network(value.strip())  # rejects host bits, such as 10.0.0.5/24
    if network.prefixlen < (16 if network.version == 4 else 64):
        raise ValueError("network is too large; use /16 or smaller (/64 for IPv6)")
    if (
        network.is_loopback
        or network.is_link_local
        or network.is_multicast
        or network.network_address.is_unspecified
    ):
        raise ValueError("loopback, link-local, multicast and unspecified ranges are not allowed")
    if getattr(network.network_address, "ipv4_mapped", None):
        raise ValueError("write IPv4 networks in IPv4 form")
    return str(network)


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Timezone = Annotated[str, AfterValidator(_timezone)]
Network = Annotated[str, AfterValidator(_network)]


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


class OrganizationIn(BaseModel):
    name: Name


class OrganizationOut(_Out):
    name: str


class SiteFields(BaseModel):
    name: Name
    timezone: Timezone = "Asia/Kolkata"
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)

    @model_validator(mode="after")
    def _both_coordinates(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("give both latitude and longitude, or neither")
        return self


class SiteIn(SiteFields):
    organization_id: uuid.UUID | None = None


class SiteOut(_Out):
    organization_id: uuid.UUID
    name: str
    timezone: str
    latitude: float | None
    longitude: float | None
    authorized_networks: list[str]
    reid_enabled: bool
    reid_keep_hours: int
    plates_enabled: bool
    plates_keep_hours: int
    alert_keep_days: int
    footage_keep_days: int


class NetworksIn(BaseModel):
    networks: list[Network] = Field(max_length=32)
    justification: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)
    ]


class LocationIn(BaseModel):
    kind: LocationKind
    name: Name
    parent_id: uuid.UUID | None = None


class LocationOut(_Out):
    site_id: uuid.UUID
    parent_id: uuid.UUID | None
    kind: LocationKind
    name: str


@router.get("/organizations", response_model=list[OrganizationOut])
def list_organizations(
    principal: Principal = Depends(require(Permission.ORG_MANAGE)), db: Session = Depends(get_db)
):
    return db.scalars(select(Organization).order_by(Organization.name)).all()


@router.post("/organizations", response_model=OrganizationOut, status_code=201)
def create_organization(
    body: OrganizationIn,
    request: Request,
    principal: Principal = Depends(require(Permission.ORG_MANAGE)),
    db: Session = Depends(get_db),
):
    org = Organization(name=body.name)
    db.add(org)
    db.flush()
    audit.record(
        db,
        "organization.created",
        request=request,
        actor=principal.user,
        target_type="organization",
        target_id=org.id,
        organization_id=org.id,
        details={"name": org.name},
    )
    db.commit()
    return org


@router.get("/sites", response_model=list[SiteOut])
def list_sites(
    principal: Principal = Depends(require(Permission.SITE_READ)), db: Session = Depends(get_db)
):
    return db.scalars(select(Site).where(principal.site_scope()).order_by(Site.name)).all()


@router.post("/sites", response_model=SiteOut, status_code=201)
def create_site(
    body: SiteIn,
    request: Request,
    principal: Principal = Depends(require(Permission.SITE_MANAGE)),
    db: Session = Depends(get_db),
):
    org_id = body.organization_id if principal.is_super else principal.user.organization_id
    if org_id is None:
        raise ApiError(422, "invalid_organization", "organization_id is required")
    if db.get(Organization, org_id) is None:
        raise not_found("Organization")
    fields = body.model_dump(exclude={"organization_id"})
    site = Site(organization_id=org_id, authorized_networks=[], **fields)
    db.add(site)
    db.flush()
    _audit_site(db, "site.created", request, principal, site, fields)
    db.commit()
    return site


@router.get("/sites/{site_id}", response_model=SiteOut)
def read_site(
    site_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.SITE_READ)),
    db: Session = Depends(get_db),
):
    return get_site(db, principal, site_id)


@router.put("/sites/{site_id}", response_model=SiteOut)
def update_site(
    site_id: uuid.UUID,
    body: SiteFields,
    request: Request,
    principal: Principal = Depends(require(Permission.SITE_MANAGE)),
    db: Session = Depends(get_db),
):
    site = get_site(db, principal, site_id)
    fields = body.model_dump()
    for key, value in fields.items():
        setattr(site, key, value)
    _audit_site(db, "site.updated", request, principal, site, fields)
    db.commit()
    return site


@router.put("/sites/{site_id}/authorized-networks", response_model=SiteOut)
def set_networks(
    site_id: uuid.UUID,
    body: NetworksIn,
    request: Request,
    principal: Principal = Depends(require(Permission.NETWORK_AUTHORIZE)),
    db: Session = Depends(get_db),
):
    """Replace the networks in which this site's cameras may be found and registered."""
    site = get_site(db, principal, site_id)
    before, site.authorized_networks = site.authorized_networks, sorted(set(body.networks))
    details = {
        "before": before,
        "after": site.authorized_networks,
        "justification": body.justification,
    }
    _audit_site(db, "site.networks_authorized", request, principal, site, details)
    db.commit()
    return site


def _audit_site(
    db: Session, action: str, request: Request, principal: Principal, site: Site, details: dict
) -> None:
    audit.record(
        db,
        action,
        request=request,
        actor=principal.user,
        target_type="site",
        target_id=site.id,
        organization_id=site.organization_id,
        details=details,
    )


# --- Buildings, floors and zones ---------------------------------------------------------

ALLOWED_PARENTS: dict[LocationKind, set[LocationKind | None]] = {
    LocationKind.BUILDING: {None},
    LocationKind.FLOOR: {LocationKind.BUILDING},
    # A zone can also be outdoors, directly under the site.
    LocationKind.ZONE: {None, LocationKind.BUILDING, LocationKind.FLOOR},
}


@router.get("/sites/{site_id}/locations", response_model=list[LocationOut])
def list_locations(
    site_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.SITE_READ)),
    db: Session = Depends(get_db),
):
    site = get_site(db, principal, site_id)
    return db.scalars(
        select(Location).where(Location.site_id == site.id).order_by(Location.name)
    ).all()


@router.post("/sites/{site_id}/locations", response_model=LocationOut, status_code=201)
def create_location(
    site_id: uuid.UUID,
    body: LocationIn,
    request: Request,
    principal: Principal = Depends(require(Permission.SITE_MANAGE)),
    db: Session = Depends(get_db),
):
    site = get_site(db, principal, site_id)
    parent = db.get(Location, body.parent_id) if body.parent_id else None
    if body.parent_id and (parent is None or parent.site_id != site.id):
        raise not_found("Parent location")
    if (parent.kind if parent else None) not in ALLOWED_PARENTS[body.kind]:
        raise ApiError(422, "invalid_parent", f"A {body.kind} cannot be placed there")
    location = Location(site_id=site.id, **body.model_dump())
    db.add(location)
    db.flush()
    _audit_site(
        db,
        "location.created",
        request,
        principal,
        site,
        {"location_id": str(location.id), "kind": body.kind, "name": body.name},
    )
    db.commit()
    return location


@router.delete("/sites/{site_id}/locations/{location_id}", status_code=204)
def delete_location(
    site_id: uuid.UUID,
    location_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require(Permission.SITE_MANAGE)),
    db: Session = Depends(get_db),
):
    """Delete an empty location. One that still contains others is refused (409)."""
    site = get_site(db, principal, site_id)
    location = db.get(Location, location_id)
    if location is None or location.site_id != site.id:
        raise not_found("Location")
    details = {"location_id": str(location.id), "kind": location.kind, "name": location.name}
    db.delete(location)
    _audit_site(db, "location.deleted", request, principal, site, details)
    db.commit()
