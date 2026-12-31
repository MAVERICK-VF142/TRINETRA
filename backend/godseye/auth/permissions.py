from enum import StrEnum


class Role(StrEnum):
    SUPER_ADMIN = "super_admin"
    ORG_ADMIN = "org_admin"
    SITE_ADMIN = "site_admin"
    OPERATOR = "operator"
    AUDITOR = "auditor"
    VIEWER = "viewer"


class Permission(StrEnum):
    ORG_MANAGE = "org:manage"
    USER_MANAGE = "user:manage"
    SITE_READ = "site:read"
    SITE_MANAGE = "site:manage"
    NETWORK_AUTHORIZE = "network:authorize"
    CAMERA_READ = "camera:read"
    CAMERA_MANAGE = "camera:manage"
    CAMERA_VIEW_LIVE = "camera:view_live"
    AUDIT_READ = "audit:read"
    # See the people followed between cameras, and correct wrong matches.
    PERSON_SEARCH = "person:search"
    # See vehicles, and search number plates.
    VEHICLE_SEARCH = "vehicle:search"
    # Decide where people are followed and number plates are read, and erase them.
    REID_MANAGE = "reid:manage"
    # See and handle alerts, and work on incidents.
    ALERT_HANDLE = "alert:handle"
    RULE_MANAGE = "rule:manage"
    FOOTAGE_VIEW = "footage:view"
    # Take footage out of the system as a file.
    FOOTAGE_EXPORT = "footage:export"


P = Permission
_VIEWER = {P.SITE_READ, P.CAMERA_READ, P.CAMERA_VIEW_LIVE}
_OPERATOR = _VIEWER | {P.PERSON_SEARCH, P.VEHICLE_SEARCH, P.ALERT_HANDLE, P.FOOTAGE_VIEW}
_SITE_ADMIN = _OPERATOR | {P.CAMERA_MANAGE, P.RULE_MANAGE, P.FOOTAGE_EXPORT}
_ORG_ADMIN = _SITE_ADMIN | {
    P.USER_MANAGE,
    P.SITE_MANAGE,
    P.NETWORK_AUTHORIZE,
    P.REID_MANAGE,
    P.AUDIT_READ,
}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.SUPER_ADMIN: frozenset(Permission),
    Role.ORG_ADMIN: frozenset(_ORG_ADMIN),
    Role.SITE_ADMIN: frozenset(_SITE_ADMIN),
    Role.OPERATOR: frozenset(_OPERATOR),
    # Auditors review who did what. They do not watch video.
    Role.AUDITOR: frozenset({P.SITE_READ, P.CAMERA_READ, P.AUDIT_READ}),
    Role.VIEWER: frozenset(_VIEWER),
}

# These roles see every site in their organization; the others only sites assigned to them.
ORG_WIDE_ROLES = frozenset({Role.ORG_ADMIN, Role.AUDITOR})
