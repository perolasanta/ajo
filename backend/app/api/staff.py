"""Admin-only staff directory, staff accounts and role-change proposals."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.api.auth import client_ip, current_session, require_csrf
from app.domains.auth import reads, service
from app.domains.auth.reads import ProposalStatus
from app.domains.auth.service import CurrentSession

router = APIRouter(tags=["staff"])


class StaffCreateBody(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    requested_role: Literal["officer", "committee", "treasurer", "admin", "auditor", ""] | None = (
        None
    )


class StaffCreatedResponse(BaseModel):
    user_id: str
    email: str
    full_name: str
    temporary_password: str
    requested_role: Literal["officer", "committee", "treasurer", "admin", "auditor"] | None
    role_proposal: Literal["created", "not_requested", "not_possible"]
    role_proposal_reason: str | None


class StaffPasswordResetResponse(BaseModel):
    user_id: str
    temporary_password: str


class StaffStatusResponse(BaseModel):
    user_id: str
    status: Literal["active", "disabled"]


class StaffResponse(BaseModel):
    user_id: str
    email: str
    full_name: str | None
    status: Literal["active", "disabled"]
    roles: list[Literal["officer", "committee", "treasurer", "admin", "auditor"]]
    created_at: datetime


class StaffPageResponse(BaseModel):
    items: list[StaffResponse]
    page: int
    page_size: int
    total: int


class StaffNameBody(BaseModel):
    full_name: str | None = Field(..., max_length=200)


class StaffNameResponse(BaseModel):
    user_id: str
    full_name: str | None


class RoleChangeProposalResponse(BaseModel):
    proposal_id: str
    target_user_id: str
    target_email: str | None
    proposer_user_id: str
    proposer_email: str | None
    proposer_display_name: str
    decided_by_display_name: str | None
    role: Literal["officer", "committee", "treasurer", "admin", "auditor"]
    action: Literal["add", "remove"]
    reason: str
    status: Literal["pending", "approved", "rejected", "cancelled", "expired"]
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    decided_by: str | None


class RoleChangeProposalPageResponse(BaseModel):
    items: list[RoleChangeProposalResponse]
    page: int
    page_size: int
    total: int


@router.get("/staff", response_model=StaffPageResponse)
async def list_staff(
    current: Annotated[CurrentSession, Depends(current_session)],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> dict[str, object]:
    return await reads.list_staff(current, page=page, page_size=page_size)


@router.patch(
    "/staff/{user_id}", response_model=StaffNameResponse, dependencies=[Depends(require_csrf)]
)
async def update_staff_full_name(
    user_id: uuid.UUID,
    body: StaffNameBody,
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, object]:
    return await reads.update_staff_full_name(current, user_id, body.full_name)


@router.get("/role-change-proposals", response_model=RoleChangeProposalPageResponse)
async def list_role_change_proposals(
    current: Annotated[CurrentSession, Depends(current_session)],
    status: Annotated[ProposalStatus, Query()] = "pending",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    action: str | None = Query(default=None, pattern="^needed$"),
) -> dict[str, object]:
    return await reads.list_role_change_proposals(
        current, status=status, page=page, page_size=page_size, action=action
    )


@router.post(
    "/staff",
    response_model=StaffCreatedResponse,
    status_code=201,
    dependencies=[Depends(require_csrf)],
)
async def create_staff(
    body: StaffCreateBody,
    request: Request,
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, object]:
    return await service.create_staff(
        current, body.full_name, body.email, client_ip(request), body.requested_role
    )


@router.post(
    "/staff/{user_id}/reset-password",
    response_model=StaffPasswordResetResponse,
    dependencies=[Depends(require_csrf)],
)
async def reset_staff_password(
    user_id: uuid.UUID,
    request: Request,
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, object]:
    return await service.reset_staff_password(current, user_id, client_ip(request))


@router.post(
    "/staff/{user_id}/deactivate",
    response_model=StaffStatusResponse,
    dependencies=[Depends(require_csrf)],
)
async def deactivate_staff(
    user_id: uuid.UUID,
    request: Request,
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, object]:
    return await service.deactivate_staff(current, user_id, client_ip(request))


@router.post(
    "/staff/{user_id}/reactivate",
    response_model=StaffStatusResponse,
    dependencies=[Depends(require_csrf)],
)
async def reactivate_staff(
    user_id: uuid.UUID,
    request: Request,
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, object]:
    return await service.reactivate_staff(current, user_id, client_ip(request))
