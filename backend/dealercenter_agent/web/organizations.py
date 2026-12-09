"""Organization (Tenant) CRUD — superadmin only. No service layer:
the only rule is "superadmin only," already enforced by
require_superadmin, so there's no org-scoping/invariant logic to share."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth.backend import require_superadmin
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import Tenant, User

router = APIRouter()

_SESSION_FACTORY = get_session_factory(DBConfig())


class OrganizationCreateRequest(BaseModel):
    name: str


class OrganizationUpdateRequest(BaseModel):
    name: str | None = None


class OrganizationResponse(BaseModel):
    id: int
    name: str


def _to_response(tenant: Tenant) -> OrganizationResponse:
    return OrganizationResponse(id=tenant.id, name=tenant.name)


@router.get("/organizations", response_model=list[OrganizationResponse])
def list_organizations(actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        return [_to_response(t) for t in session.query(Tenant).all()]


@router.post("/organizations", status_code=201, response_model=OrganizationResponse)
def post_organization(body: OrganizationCreateRequest, actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        tenant = Tenant(name=body.name)
        session.add(tenant)
        session.commit()
        return _to_response(tenant)


@router.patch("/organizations/{org_id}", response_model=OrganizationResponse)
def patch_organization(
    org_id: int, body: OrganizationUpdateRequest, actor: User = Depends(require_superadmin)
):
    with _SESSION_FACTORY() as session:
        tenant = session.get(Tenant, org_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail=f"no organization with id {org_id}")
        if body.name is not None:
            tenant.name = body.name
        session.commit()
        return _to_response(tenant)


@router.delete("/organizations/{org_id}", status_code=204)
def delete_organization(org_id: int, actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        tenant = session.get(Tenant, org_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail=f"no organization with id {org_id}")
        session.delete(tenant)
        session.commit()
