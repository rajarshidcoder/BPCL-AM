"""
Shared IDOR authorization helper for activity services.

Every create_or_update_* endpoint must verify that the requesting user
actually belongs to the project linked to the target site before any
write is performed.  This helper encapsulates that check so that the
logic lives in exactly one place.

Role rules:
  - ADMIN / TM / BPCL_ENGINEER: bypass all site-level checks.
  - CONTRACTOR: must match project.contractor_id → Contractor.user_id.
  - SUPERVISOR: must match project.supervisor_id → Supervisor.user_id.
  - TPI_ENGINEER / others: must have a SitePersonnelAssociation row.

DRS note: assign_personnel blocks direct site-level records for
contractors/supervisors on DRS projects, so we look up via the
project's FK, not SitePersonnelAssociation, for those two roles.
"""
from __future__ import annotations

import logging
from datetime import date
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select
from fastapi import HTTPException

from app.core.enums import UserRole
from app.modules.users.models import User
from app.modules.contractors.models import Contractor
from app.modules.supervisor.models import Supervisor as SupervisorProfile
from app.modules.tpi_engineers.models import TpiEngineer
from app.modules.sites.models import SitePersonnelAssociation

logger = logging.getLogger(__name__)

_PRIVILEGED_ROLES = frozenset({UserRole.ADMIN, UserRole.TM, UserRole.BPCL_ENGINEER})


def _get_effective_project_end_date(project) -> date | None:
    """Prefer provisional extended target date; fallback to target_date."""
    details = getattr(project, "project_details", None) or {}

    # Primary source: project_details.provisional_extended_target_date
    provisional_raw = details.get("provisional_extended_target_date")

    # Secondary fallback: flat attribute when available on loaded object
    if provisional_raw is None:
        provisional_raw = getattr(project, "provisional_extended_target_date", None)

    if isinstance(provisional_raw, date):
        return provisional_raw
    if isinstance(provisional_raw, str) and provisional_raw:
        try:
            return date.fromisoformat(provisional_raw)
        except ValueError:
            pass

    return getattr(project, "target_date", None)


def assert_project_activity_write_allowed(
    *,
    project,
    is_final_submit: bool,
    activity_date: date,
) -> None:
    """Raise HTTP 400 when project workflow/timeline blocks activity updates."""
    if project.status_id == 11:
        raise HTTPException(400, "Supervisor Assignment Pending")
    if project.status_id == 14:
        raise HTTPException(400, "TM Approval is Pending")
    if project.status_id == 15:
        raise HTTPException(400, "Sent for Rework by EO - Cannot modify until rework is submitted")
    if project.status_id == 12:
        raise HTTPException(400, "Rejected - Cannot modify activities for a rejected project")
    if project.status_id == 9:
        raise HTTPException(400, "Cannot modify activities for a closed project")
    if project.status_id in [4, 5, 7] and is_final_submit:
        raise HTTPException(400, "Project is already submitted and cannot be modified")
    if project.status_id in [6, 10] and is_final_submit:
        raise HTTPException(400, "Project is under rework or completed and cannot be modified")
    if project.status_id == 3 and is_final_submit:
        raise HTTPException(400, "Project is still in draft and cannot be submitted")

    if project.start_date and activity_date < project.start_date:
        raise HTTPException(400, f"Activity date cannot be before project start ({project.start_date})")

    effective_end_date = _get_effective_project_end_date(project)
    if effective_end_date and activity_date > effective_end_date:
        raise HTTPException(400, f"Activity date cannot be after project target ({effective_end_date})")


async def assert_site_access(
    db: AsyncSession,
    *,
    actor_id: int,
    site_id: int,
    project,  # ORM Project row (already loaded by the caller)
) -> None:
    """
    Raise HTTP 403 if *actor_id* is not authorised to write to *site_id*.

    The caller must supply the already-loaded ORM *project* row so that we
    avoid an extra DB round-trip in the common case.
    """
    actor = await db.get(User, actor_id)
    if not actor:
        raise HTTPException(403, "Actor not found.")

    if actor.role in _PRIVILEGED_ROLES:
        return  # fast path — no further checks needed

    is_authorized = False

    if actor.role == UserRole.CONTRACTOR:
        if project.contractor_id:
            count = await db.scalar(
                select(func.count(Contractor.id)).where(
                    Contractor.id == project.contractor_id,
                    Contractor.user_id == actor_id,
                )
            )
            is_authorized = bool(count)

    elif actor.role == UserRole.SUPERVISOR:
        if project.supervisor_id:
            count = await db.scalar(
                select(func.count(SupervisorProfile.id)).where(
                    SupervisorProfile.id == project.supervisor_id,
                    SupervisorProfile.user_id == actor_id,
                )
            )
            is_authorized = bool(count)

    elif actor.role == UserRole.TPI_ENGINEER:
        # Prefer project-level assignment; fallback to site-level personnel mapping.
        if project.tpi_engineer_id:
            count = await db.scalar(
                select(func.count(TpiEngineer.id)).where(
                    TpiEngineer.id == project.tpi_engineer_id,
                    TpiEngineer.user_id == actor_id,
                )
            )
            is_authorized = bool(count)

        if not is_authorized:
            count = await db.scalar(
                select(func.count(SitePersonnelAssociation.id)).where(
                    SitePersonnelAssociation.site_id == site_id,
                    SitePersonnelAssociation.user_id == actor_id,
                )
            )
            is_authorized = bool(count)

    else:
        # Other roles: check site-level assignment table.
        count = await db.scalar(
            select(func.count(SitePersonnelAssociation.id)).where(
                SitePersonnelAssociation.site_id == site_id,
                SitePersonnelAssociation.user_id == actor_id,
            )
        )
        is_authorized = bool(count)

    if not is_authorized:
        logger.warning(
            f"SECURITY: User {actor_id} (role={actor.role}) attempted "
            f"unauthorized access for site {site_id}."
        )
        raise HTTPException(
            status_code=403,
            detail={
                "error": "unauthorized",
                "message": "You are not authorized to access records for this site",
                "site_id": site_id,
                "user_id": actor_id
            }
        )
