import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from godseye.auth.deps import Principal
from godseye.cameras.models import Camera
from godseye.core.errors import not_found
from godseye.sites.models import Site


def get_camera(db: Session, principal: Principal, camera_id: uuid.UUID) -> Camera:
    query = select(Camera).join(Site).where(Camera.id == camera_id, principal.site_scope())
    camera = db.scalar(query)
    if camera is None:
        raise not_found("Camera")
    return camera
