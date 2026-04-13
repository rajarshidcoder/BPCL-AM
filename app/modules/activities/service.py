from __future__ import annotations

import logging
import re
from datetime import date
from typing import Optional, Dict, Any, List
from sqlalchemy import cast
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from sqlalchemy import select, update, Float, func
from sqlalchemy.orm.attributes import flag_modified

from app.modules.common.base_service import BaseService
from app.modules.sites.models import Site
from app.modules.comments.service import service as comment_service
from app.modules.comments.schemas import CommentCreate
from app.modules.users.models import User
from app.core.enums import UserRole
from .models import MasterActivity, SiteActivity
from . import schemas
from .schemas import (
    TrenchingDetails, StringingDetails, WeldingDetails, NDTInspectionDetails,
    CoatingDetails, LoweringDetails, BackfillingDetails, PullingDetails,
    AsBuiltDetails, FlushingDetails, HydroTestingDetails, SwabbingDetails,
    NitrogenPurgingDetails, CommissioningDetails,
    ActivitySubmission, ActivityUpdate, ProfileSchema, ActivityOut, PipeBookUploadDetails, ActivityDisplayOut,
    ApprovedProfileOut
)
from ..common.base_schemas import UserInfo

logger = logging.getLogger(__name__)

# Statuses visible in the DPR (Daily Progress Report) view
# 23=Submitted in DPR, 5=Submitted to TPI, 6=Sent for rework, 7=Rework submitted, 9=Approved
DPR_VISIBLE_STATUS_IDS = {23, 5, 6, 7, 9}


def activity_slug(name: str) -> str:
    slug = name.lower()
    slug = re.sub(r"[&/]", "-", slug)
    slug = re.sub(r"[(),]", "", slug)
    slug = re.sub(r"\s+", "-", slug)
    slug = re.sub(r"-{2,}", "-", slug)
    return slug.strip("-")


class ActivityService(BaseService[SiteActivity, ActivitySubmission, ActivityUpdate]):
    """Master production-grade activity workflow service."""

    ACTIVITY_CONFIG = {        
        "trenching": {
            "schema": TrenchingDetails,
            "allowed_methods": ["open-trench"],
            "deps": []
        },
        "stringing": {
            "schema": StringingDetails,
            "allowed_methods": ["open-trench", "trenchless"],
            "deps": ["trenching"]
        },
        "welding": {
            "schema": WeldingDetails,
            "allowed_methods": ["open-trench", "trenchless"],
            "deps": ["stringing"]
        },
        "ndt-rt-inspection": {
            "schema": NDTInspectionDetails,
            "allowed_methods": ["open-trench", "trenchless"],
            "deps": ["welding"]
        },
        "coating": {
            "schema": CoatingDetails,
            "allowed_methods": ["open-trench", "trenchless"],
            "deps": ["ndt-rt-inspection"]
        },
        "lowering": {
            "schema": LoweringDetails,
            "allowed_methods": ["open-trench"],
            "deps": ["coating"]
        },
        "backfilling": {
            "schema": BackfillingDetails,
            "allowed_methods": ["open-trench"],
            "deps": ["lowering"]
        },
        "pulling": {
            "schema": PullingDetails,
            "allowed_methods": ["trenchless"],
            "deps": ["coating"]
        },
        "create-equipment": {
            "schema": tuple(), # special handled
            "allowed_methods": ["open-trench", "trenchless"],
            "deps": ["trenching"]
        },
        "as-built-diagram-pipe-book": {
            "schema": AsBuiltDetails,
            "allowed_methods": ["open-trench"],
            "deps": ["backfilling"]
        },
        "flushing": {
            "schema": FlushingDetails,
            "allowed_methods": ["open-trench"],
            "deps": ["as-built-diagram-pipe-book"]
        },
        "hydro-testing": {
            "schema": HydroTestingDetails,
            "allowed_methods": ["open-trench"],
            "deps": ["flushing"]
        },
        "swabbing": {
            "schema": SwabbingDetails,
            "allowed_methods": ["open-trench"],
            "deps": ["hydro-testing"]
        },
        "nitrogen-purging": {
            "schema": NitrogenPurgingDetails,
            "allowed_methods": ["open-trench"],
            "deps": ["swabbing"]
        },
        "commissioning": {
            "schema": CommissioningDetails,
            "allowed_methods": ["open-trench"],
            "deps": ["nitrogen-purging"]
        },
        "pipe-book-upload": {
            "schema": PipeBookUploadDetails,
            "allowed_methods": ["open-trench"],
            "deps": ["commissioning"]
        },
    }

    def _get_unique_id(self, user) -> Optional[str]:
        try:
            return UserInfo.model_validate(user).unique_id if user else None
        except Exception:
            return None

    def _build_feasibility_details(self, design: SiteActivity, is_feasibility_approved: bool) -> dict:
        try:
            details = design.__dict__.get("activity_details") or {}

            updated_date = design.__dict__.get("updated_date")
            created_date = design.__dict__.get("created_date")

            updater = design.__dict__.get("updater")
            creator = design.__dict__.get("creator")

            return {
                **details,  #  now always a dict
                "approved_date": updated_date.isoformat() if is_feasibility_approved and updated_date else None,
                "approver_name": getattr(updater, "full_name", None) if is_feasibility_approved else None,
                "approver_role": getattr(updater, "role", None) if is_feasibility_approved else None,
                "approver_unique_id": self._get_unique_id(updater) if is_feasibility_approved else None,

                "created_date": created_date.isoformat() if created_date else None,
                "updated_date": updated_date.isoformat() if updated_date else None,

                "created_by": getattr(creator, "full_name", None),
                "created_by_role": getattr(creator, "role", None),
                "created_by_unique_id": self._get_unique_id(creator),

                "updated_by": getattr(updater, "full_name", None),
                "updated_by_role": getattr(updater, "role", None),
                "updated_by_unique_id": self._get_unique_id(updater),
            }

        except Exception as e:
            design_id = design.__dict__.get("id")
            logger.warning(f"[BUILD_FEASIBILITY_DETAILS] Failed for design id={design_id} — {e}")
            return design.__dict__.get("activity_details") or {}
    # def _build_feasibility_details(self, design: SiteActivity, is_feasibility_approved: bool) -> dict:
    #     try:
    #         return {
    #             **design.activity_details,
    #             "approved_date": design.updated_date.isoformat() if is_feasibility_approved and design.updated_date else None,
    #             "approver_name": design.updater.full_name if is_feasibility_approved and design.updater else None,
    #             "approver_role": design.updater.role if is_feasibility_approved and design.updater else None,
    #             "approver_unique_id": self._get_unique_id(design.updater) if is_feasibility_approved else None,
    #             "created_date": design.created_date.isoformat() if design.created_date else None,
    #             "updated_date": design.updated_date.isoformat() if design.updated_date else None,
    #             "created_by": design.creator.full_name if design.creator else None,
    #             "created_by_role": design.creator.role if design.creator else None,
    #             "created_by_unique_id": self._get_unique_id(design.creator),
    #             "updated_by": design.updater.full_name if design.updater else None,
    #             "updated_by_role": design.updater.role if design.updater else None,
    #             "updated_by_unique_id": self._get_unique_id(design.updater),
    #         }
    #     except Exception as e:
    #         logger.warning(f"[BUILD_FEASIBILITY_DETAILS] Failed for design id={design.id} — {e}")
    #         return {**design.activity_details}

    async def _hydrate_response(self, db: AsyncSession, obj: SiteActivity) -> SiteActivity:
        try:
            obj.activity_details = obj.activity_details or {}
            obj.activity_name = obj.master_activity.name.lower() if obj.master_activity else "Unknown"
            obj.status_name = obj.status.status_name if obj.status else "Unknown"
            obj.activity_attachments = obj.activity_attachments or {}

            history = await comment_service.get_for_owner(db, owner_type="activity_log", owner_id=obj.id)
            obj.comments = history
            obj.last_remark = history[-1].text if history else ""
            obj.remarks = next(
                (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.CONTRACTOR),
                None
            )
            obj.tpi_remarks = next(
                (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.TPI_ENGINEER),
                None
            )

            obj.activity_details.update({
                "created_date": obj.created_date.isoformat() if obj.created_date else None,
                "updated_date": obj.updated_date.isoformat() if obj.updated_date else None,
                "created_by": obj.creator.full_name if obj.creator else None,
                "created_by_role": obj.creator.role if obj.creator else None,
                "created_by_unique_id": self._get_unique_id(obj.creator),
                "updated_by": obj.updater.full_name if obj.updater else None,
                "updated_by_role": obj.updater.role if obj.updater else None,
                "updated_by_unique_id": self._get_unique_id(obj.updater),
            })

            site = await db.scalar(
                select(Site).options(joinedload(Site.project)).where(Site.id == obj.site_id)
            )

            logger.info(
                f"[HYDRATE DEBUG] Activity {obj.id}: site_id={obj.site_id} site_found={bool(site)} "
                f"site_project_id={getattr(site, 'project_id', None) if site else None}"
            )

            obj.site_code = getattr(site, "site_id", None) if site else None
            obj.project_id = getattr(site, "project_id", None) if site else None
            obj.project_code = getattr(site.project, "project_id", None) if site and site.project else None

        except Exception as e:
            logger.exception(f"[HYDRATE_RESPONSE] Failed for record id={obj.id}: {e}")

        return obj
    async def get_by_id(self, db: AsyncSession, pk_id: int) -> SiteActivity:
        obj = await db.scalar(
            select(self.model)
            .options(
                joinedload(self.model.master_activity),
                joinedload(self.model.status),
                joinedload(self.model.creator),
                joinedload(self.model.updater)
            )
            .where(self.model.id == pk_id, self.model.is_deleted == 0)
        )
        if not obj:
            raise HTTPException(404, "Activity not found.")

        # Fetch project_id via site — lightweight scalar query
        site = await db.scalar(select(Site).where(Site.id == obj.site_id))
        obj.project_id = site.project_id if site else None

        await self._hydrate_response(db, obj)
        return obj
    async def get_by_phase_context(self, db: AsyncSession, site_id: int, mid: int, r_date: date,
                                   is_profile: bool) -> SiteActivity | None:
        """Finds an existing record for a specific site, task, date, and workflow phase."""
        query = select(self.model).where(
            self.model.site_id == site_id,
            self.model.master_activity_id == mid,
            self.model.record_date == r_date,
            self.model.is_deleted == 0
        )
        if is_profile:
            query = query.where(self.model.activity_details['is_feasibility_profile_submission'].astext == 'true')
        else:
            query = query.where(self.model.activity_details['is_feasibility_profile_submission'].astext == 'false')

        result = await db.execute(query)
        return result.scalars().first()

    async def get_activity_inventory_pool(
            self,
            db: AsyncSession,

            site_id: int,
            activity_names: Optional[List[str]] = None,
            status_ids: Optional[List[int]] = None,
            methodology: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """Returns activity inventory for validation."""
        q = (
            select(self.model)
            .options(joinedload(self.model.master_activity))
            .where(
                self.model.site_id == site_id,
                self.model.is_deleted == 0
            )
        )

        if activity_names:
            lowered = [n.lower() for n in activity_names]
            q = q.where(self.model.master_activity.has(func.lower(MasterActivity.name).in_(lowered)))

        if status_ids:
            q = q.where(self.model.status_id.in_(status_ids))

        if methodology:
            q = q.where(
                self.model.activity_details["laying_methodology"].astext.in_(methodology)
            )

        rows = (await db.execute(q)).scalars().all()

        return [{
            "id": r.id,
            "activity_name": r.master_activity.name,
            "status_id": r.status_id,
            "chainage_from": r.activity_details.get("chainage_from"),
            "chainage_to": r.activity_details.get("chainage_to"),
            "length_km": r.activity_details.get("length_km"),
            "technical_data": r.activity_details
        } for r in rows]

    # async def _handle_overlap_modal(
    #         self,
    #         db: AsyncSession,
    #         site_id: int,
    #         mid: int,
    #         start: float,
    #         end: float,
    #         eid: int,
    #         actor_id: int,
    #         confirm: bool,
    #         is_profile: bool,
    #         is_testing: bool  # New parameter
    # ):
    #     """
    #     Prevents chainage overlaps. For testing, allows superseding (27).
    #     For construction, blocks strictly.
    #     """
    #     query = select(self.model).where(
    #         self.model.site_id == site_id,
    #         self.model.master_activity_id == mid,
    #         self.model.is_deleted == 0,
    #         self.model.id != eid,
    #         self.model.status_id != 12,  # Ignore deleted
    #         self.model.status_id != 27  # Ignore already superseded
    #     )
    #
    #     flag = "true" if is_profile else "false"
    #     query = query.where(self.model.activity_details["is_feasibility_profile_submission"].astext == flag)
    #     existing = (await db.execute(query)).scalars().all()
    #
    #     overlaps = [
    #         r for r in existing
    #         if not (end <= float(r.activity_details.get("chainage_from", 0)) or
    #                 start >= float(r.activity_details.get("chainage_to", 0)))
    #     ]
    #
    #     if overlaps:
    #         # LOGIC: If it's a Construction Activity (Not Testing)
    #         if not is_testing:
    #             conflicting_dates = [str(r.record_date) for r in overlaps]
    #             raise HTTPException(
    #                 status_code=400,
    #                 detail=f"Overlap detected with construction on {', '.join(conflicting_dates)}. Construction cannot overlap."
    #             )
    #
    #         # LOGIC: If it's a Testing Activity, offer the Modal / Status 27 move
    #         if not confirm:
    #             raise HTTPException(
    #                 status_code=409,
    #                 detail={"message": "Overlap detected", "conflicting_ids": [r.id for r in overlaps]}
    #             )
    #
    #         await db.execute(
    #             update(self.model)
    #             .where(self.model.id.in_([r.id for r in overlaps]))
    #             .values(status_id=27, updated_by=actor_id)
    #         )
    async def _handle_overlap_modal(
            self,
            db: AsyncSession,
            site_id: int,
            mid: int,
            start: float,
            end: float,
            eid: int,
            actor_id: int,
            confirm: bool,
            is_profile: bool,
            is_testing: bool,
            methodology: str
    ):
        """
        Enforces spatial integrity by validating chainage ranges against finalized work.

        This validator prevents duplicate reporting by identifying overlaps with existing
        Approved or Submitted records. It provides a specialized workflow for testing
        activities, allowing them to supersede previous records (Status 27) upon
        confirmation. It explicitly ignores Draft (3) and Rework (6) statuses to
        ensure users can modify their current assignments without conflict.
        """
        logger.info(f"Overlap check: Site {site_id} | {start}-{end} KM | Method: {methodology}")

        feasibility_check = func.coalesce(
            self.model.activity_details["is_feasibility_profile_submission"].astext,
            "false"
        )

        methodology_check = func.coalesce(
            self.model.activity_details["laying_methodology"].astext,
            ""
        )

        chainage_from = cast(self.model.activity_details["chainage_from"].astext, Float)
        chainage_to = cast(self.model.activity_details["chainage_to"].astext, Float)

        query = (
            select(self.model)
            .where(
                self.model.site_id == site_id,
                self.model.master_activity_id == mid,
                self.model.is_deleted == 0,
                self.model.id != eid,
                self.model.status_id.notin_([3, 6, 30, 12, 33]),
                methodology_check == methodology,
                chainage_from < end,
                chainage_to > start
            )
        )

        if methodology == "trenchless":
            target_flag = "true" if is_profile else "false"
            query = query.where(feasibility_check == target_flag)

        result = await db.execute(query.limit(10))
        overlaps = result.scalars().all()

        if not overlaps:
            return

        if not is_testing:
            conflict = overlaps[0]

            c_from = float(conflict.activity_details.get("chainage_from", 0))
            c_to = float(conflict.activity_details.get("chainage_to", 0))
            c_date = conflict.record_date.strftime("%d %b %Y")

            logger.warning(
                "Chainage overlap | site=%s input_range=%s-%s conflict_range=%s-%s record_id=%s",
                site_id,
                start,
                end,
                c_from,
                c_to,
                conflict.id
            )

            raise HTTPException(
                status_code=400,
                detail=(
                    f"Chainage overlap detected.\n\n"
                    f"The range {start:.3f} – {end:.3f} KM is already reported on {c_date}.\n"
                    f"Please modify the chainage range or edit the existing record."
                )
            )
        if not confirm:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Overlap detected with previous technical records.",
                    "conflicting_ids": [r.id for r in overlaps]
                }
            )

        overlap_ids = [r.id for r in overlaps]
        await db.execute(
            update(self.model)
            .where(self.model.id.in_(overlap_ids))
            .values(status_id=27, updated_by=actor_id)
        )

        logger.info(f"Superseded {len(overlap_ids)} records for Site {site_id} after confirmed overlap.")
    # async def _validate_prerequisite_coverage(
    #     self,
    #     db: AsyncSession,
    #     site_id: int,
    #     start: float,
    #     end: float,
    #     deps: List[str]
    # ):
    #     """Ensures prerequisite activities fully cover chainage."""
    #     for dep in deps:
    #         dep_master = await db.scalar(
    #             select(MasterActivity).where(MasterActivity.name.ilike(dep.replace("-", " ")))
    #         )
    #         if not dep_master:
    #             continue
    #
    #         rows = (await db.execute(
    #             select(self.model.activity_details)
    #             .where(
    #                 self.model.site_id == site_id,
    #                 self.model.master_activity_id == dep_master.id,
    #                 self.model.status_id == 9,
    #                 self.model.is_deleted == 0
    #             )
    #         )).all()
    #
    #         intervals = sorted(
    #             (float(r.activity_details["chainage_from"]), float(r.activity_details["chainage_to"]))
    #             for r in rows if r.activity_details
    #         )
    #
    #         curr_start = curr_end = None
    #         for s, e in intervals:
    #             if curr_start is None:
    #                 curr_start, curr_end = s, e
    #             elif s <= curr_end:
    #                 curr_end = max(curr_end, e)
    #             else:
    #                 if curr_start <= start and curr_end >= end:
    #                     return
    #                 curr_start, curr_end = s, e
    #
    #         if curr_start is None or not (curr_start <= start and curr_end >= end):
    #             raise HTTPException(400, f"Prerequisite '{dep}' not approved for range {start:.3f}-{end:.3f}.")
    async def _validate_prerequisite_coverage(self, db: AsyncSession, site_id: int, start: float, end: float,
                                              deps: List[str], methodology: str):
        for dep in deps:
            # Skip dependency if the prerequisite does not support the current methodology
            dep_config = self.ACTIVITY_CONFIG.get(dep)
            if dep_config and methodology and methodology not in dep_config.get("allowed_methods", []):
                continue
                
            dep_master = await db.scalar(
                select(MasterActivity).where(func.lower(MasterActivity.name) == dep.replace("-", " ")))
            if not dep_master:
                continue
            method_check = func.coalesce(self.model.activity_details["laying_methodology"].astext, "")
            chainage_from = cast(self.model.activity_details["chainage_from"].astext, Float)
            chainage_to = cast(self.model.activity_details["chainage_to"].astext, Float)
            covering_record = await db.scalar(
                select(self.model)
                .where(
                    self.model.site_id == site_id,
                    self.model.master_activity_id == dep_master.id,
                    self.model.status_id == 9,
                    self.model.is_deleted == 0,
                    method_check == methodology,
                    chainage_from <= start,
                    chainage_to >= end
                )
                .limit(1)
            )
            if not covering_record:
                raise HTTPException(
                    400,
                    f"Prerequisite '{dep}' ({methodology}) not approved for range {start:.3f}-{end:.3f}. A single approved record must fully cover this range."
                )
    async def _validate_trenchless_profile(self, db: AsyncSession, site_id: int, start: float, end: float):
        """Validates trenchless execution against approved feasibility and returns its data."""
        # We look for Status 24 (Approved Profile)
        query = select(self.model).where(
            self.model.site_id == site_id,
            self.model.status_id == 24,
            self.model.is_deleted == 0,
            self.model.activity_details['is_feasibility_profile_submission'].astext == 'true'
        )

        results = (await db.execute(query)).scalars().all()

        for r in results:
            p_start = float(r.activity_details.get("chainage_from", 0))
            p_end = float(r.activity_details.get("chainage_to", 0))

            # Check if the requested work falls inside this approved profile
            if p_start <= start and p_end >= end:
                return r.activity_details

        raise HTTPException(400, "No approved feasibility profile covers this chainage range.")

    async def _validate_trenchless_gate(self, db: AsyncSession, site_id: int, start: float, end: float):
            profiles = await self.get_approved_trenchless_profiles(db, site_id)
            valid = any(float(p['chainage_from']) <= start and float(p['chainage_to']) >= end for p in profiles)
            if not valid:
                raise HTTPException(400, "Entered chainage is out of approved length. Select an approved profile.")
    # async def get_approved_trenchless_profiles(self, db: AsyncSession, site_id: int) -> List[Dict[str, Any]]:
    #     """Retrieves TPI-cleared designs for selection in the construction phase."""
    #     query = select(self.model).where(self.model.site_id == site_id, self.model.status_id == 24,
    #                                      self.model.activity_details[
    #                                          'is_feasibility_profile_submission'].astext == 'true')
    #     results = (await db.execute(query)).scalars().all()
    #     return [{"id": r.id, "chainage_from": r.activity_details.get('chainage_from'),
    #              "chainage_to": r.activity_details.get('chainage_to'),
    #              "type": r.activity_details.get("trenchless_type"), "terrain": r.activity_details.get("terrain_type"),
    #              "length": r.activity_details.get("length_km")} for r in results]
    async def get_approved_trenchless_profiles(self, db: AsyncSession, site_id: int) -> List[
        schemas.ApprovedProfileOut]:
        """Returns TPI-approved feasibility profiles (Status 24) with attachments."""
        logger.info(f"[APPROVED_PROFILES] Fetching for site_id={site_id}")

        try:
            result = await db.execute(
                select(self.model)
                .options(
                    joinedload(self.model.master_activity),
                    joinedload(self.model.status),
                    joinedload(self.model.updater)
                )
                .where(
                    self.model.site_id == site_id,
                    self.model.status_id == 24,
                    self.model.is_deleted == 0,
                    self.model.activity_details['is_feasibility_profile_submission'].astext == 'true'
                )
                .order_by(self.model.record_date.desc())
            )

            profiles = result.scalars().all()
            logger.info(f"[APPROVED_PROFILES] Found {len(profiles)} approved profiles")

            output = []
            for p in profiles:
                details = p.activity_details or {}
                output.append(schemas.ApprovedProfileOut(
                    id=p.id,
                    activity_name=p.master_activity.name if p.master_activity else "Unknown",
                    status=p.status.status_name if p.status else "Approved",
                    chainage_from=float(details.get('chainage_from', 0)),
                    chainage_to=float(details.get('chainage_to', 0)),
                    length_km=float(details.get('length_km', 0)),
                    diameter_inch=float(details.get('diameter_inch', 0)),
                    trenchless_type=details.get('trenchless_type', 'Unknown'),
                    terrain_type=details.get('terrain_type', 'Unknown'),
                    starting_point=details.get('starting_point_name', ''),
                    ending_point=details.get('ending_point_name', ''),
                    approved_date=p.updated_date.isoformat() if p.updated_date else '',
                    approver=p.updater.full_name if p.updater else 'TPI Engineer',
                    activity_attachments=p.activity_attachments or {}
                ))

            return output

        except Exception as e:
            logger.error(f"[APPROVED_PROFILES] Error for site_id={site_id}: {e}")
            return []

    # async def upsert_activity(
    #         self,
    #         db: AsyncSession,
    #         *,
    #         site_id: int,
    #         activity_name: str,
    #         payload: ActivitySubmission,
    #         actor_id: int,
    #         activity_id: Optional[int] = None
    # ):
    #     """
    #     Comprehensive production orchestrator for site activity lifecycles.
    #
    #     Features:
    #     - Natural Key Identity: Reuses existing drafts/reworks to prevent duplicate records (IDs 61-64).
    #     - Design Constraints: Enforces site-level diameter and chainage boundaries.
    #     - Hybrid Validation: Relaxed partial saves for drafts; strict verification for submissions.
    #     - JSONB Persistence: Ensures deep updates are saved via flag_modified.
    #     - Remark Continuity: Updates existing draft remarks instead of creating duplicates.
    #     """
    #     logger.info(
    #         f"Upsert Request: '{activity_name}' | Site {site_id} | Mode: {'FINAL' if payload.is_final_submit else 'DRAFT'}")
    #
    #     try:
    #         # 1. FETCH SITE SPECIFICATIONS (Engineering Design Limits)
    #         site = await db.scalar(select(Site).where(Site.id == site_id))
    #         if not site:
    #             logger.error(f"Site {site_id} not found.")
    #             raise HTTPException(404, "Site configuration missing.")
    #
    #         # Site technical limits from JSONB metadata
    #         s_meta = site.site_details or {}
    #         s_from = float(s_meta.get("chainage_from", 0))
    #         s_to = float(s_meta.get("chainage_to", 0))
    #         s_dia = float(s_meta.get("diameter_inch", 0))
    #
    #         # 2. RESOLVE ACTIVITY CONTEXT
    #         activities = (await db.execute(select(MasterActivity))).scalars().all()
    #         master = next((a for a in activities if activity_slug(a.name) == activity_slug(activity_name)), None)
    #         if not master:
    #             raise HTTPException(404, f"Activity type '{activity_name}' is not registered.")
    #
    #         key = activity_slug(master.name)
    #         config = self.ACTIVITY_CONFIG.get(key)
    #         incoming_details = payload.activity_details or {}
    #
    #         # Workflow flags
    #         is_profile = str(incoming_details.get("is_feasibility_profile_submission", "false")).lower() == "true"
    #         method_raw = incoming_details.get("laying_methodology", "")
    #         method_slug = activity_slug(str(method_raw))
    #         is_trenchless = method_slug == "trenchless"
    #         is_testing = key in ("flushing", "hydro-testing", "swabbing", "nitrogen-purging", "commissioning",
    #                              "pipe-book-upload")
    #
    #         # 3. ATOMIC IDENTITY LOOKUP (THE DUPLICATION BUG FIX)
    #         obj = None
    #         if activity_id:
    #             obj = await self.get(db, pk_id=activity_id)
    #         else:
    #             # Query all editable records for this specific Site/Activity/Date
    #             query = select(self.model).where(
    #                 self.model.site_id == site_id,
    #                 self.model.master_activity_id == master.id,
    #                 self.model.record_date == payload.record_date,
    #                 self.model.status_id.in_([3, 6]),
    #                 self.model.is_deleted == 0
    #             )
    #             candidates = (await db.execute(query)).scalars().all()
    #
    #             # Phase-Aware Filtering in Python (Safest for JSONB logic)
    #             # Trenching has no 'is_feasibility' key, so it defaults to 'false' (Construction Mode)
    #             valid_candidates = [
    #                 c for c in candidates
    #                 if str(c.activity_details.get("is_feasibility_profile_submission", "false")).lower() == (
    #                     "true" if is_profile else "false")
    #             ]
    #
    #             if valid_candidates:
    #                 # If multiple drafts exist, try to match by starting chainage
    #                 input_f = incoming_details.get("chainage_from")
    #                 if input_f is not None:
    #                     target_f = round(float(input_f), 3)
    #                     obj = next((c for c in valid_candidates if
    #                                 round(float(c.activity_details.get("chainage_from", -1)), 3) == target_f), None)
    #
    #                 # Fallback: If only one draft exists today, we reuse it (Prevents IDs 61, 62...)
    #                 # EXCEPT for create-equipment, where every chainage block needs its own distinct record
    #                 if not obj and len(valid_candidates) == 1 and key != "create-equipment":
    #                     obj = valid_candidates[0]
    #                     logger.info(f"Reusing daily draft record ID {obj.id}.")
    #
    #         # 4. MUTABILITY GUARD
    #         if obj and obj.status_id not in (3, 6):
    #             logger.warning(f"Illegal edit attempt on record {obj.id} with status {obj.status_id}.")
    #             raise HTTPException(403, "This record is finalized and locked for editing.")
    #
    #         # 5. INITIALIZE RECORD
    #         if not obj:
    #             logger.info(f"Creating new {activity_name} entry.")
    #             obj = SiteActivity(
    #                 site_id=site_id, master_activity_id=master.id, record_date=payload.record_date,
    #                 status_id=3, created_by=actor_id, is_deleted=0, activity_details={}
    #             )
    #             db.add(obj)
    #         if payload.record_date is None and is_profile:
    #             obj.record_date = date.today()
    #             logger.info(f"Auto-filled record_date={obj.record_date} for feasibility profile")
    #
    #         await db.flush()
    #
    #         # 6. DATA MERGING & ENGINEERING VALIDATION
    #         current_data = dict(obj.activity_details or {})
    #
    #         if key == "create-equipment":
    #             from app.modules.utils.equipment_logic import process_create_equipment_details, get_status_id_by_name
    #             processed_data = await process_create_equipment_details(db, obj.id, incoming_details, payload.record_date)
    #             current_data.update(processed_data)
    #
    #             # Re-derive methodology context after equipment processing
    #             method_raw = current_data.get("laying_methodology", "")
    #             method_slug = activity_slug(str(method_raw))
    #             is_trenchless = method_slug == "trenchless"
    #
    #             if not payload.is_final_submit:
    #                 has_equipment = bool(processed_data.get("equipments"))
    #                 if has_equipment:
    #                     draft_status_id = await get_status_id_by_name(db, "Saved as draft")
    #                     obj.status_id = draft_status_id
    #         else:
    #             current_data.update(incoming_details)
    #             if method_slug:
    #                 current_data["laying_methodology"] = method_slug
    #
    #         # Design Guard: Diameter must match Site Config (Strict even for drafts)
    #         input_dia = incoming_details.get("diameter_inch")
    #         if input_dia is not None and float(input_dia) != s_dia:
    #             raise HTTPException(400, f"Diameter Mismatch: This site design is {s_dia} inch.")
    #         current_data["diameter_inch"] = s_dia
    #
    #         # Auto-Inject Site point names if missing
    #         if not current_data.get("starting_point_name"):
    #             current_data["starting_point_name"] = s_meta.get("starting_point_name")
    #         if not current_data.get("ending_point_name"):
    #             current_data["ending_point_name"] = s_meta.get("ending_point_name")
    #
    #         # 7. BUSINESS WORKFLOW: SUBMIT VS DRAFT
    #         if payload.is_final_submit:
    #             is_profile = str(
    #                 incoming_details.get("is_feasibility_profile_submission", "false")).lower() == "true"
    #
    #             if not is_profile:
    #                 if payload.record_date is None:
    #                     raise HTTPException(400, "Record date is required for DPR submission.")
    #
    #             start_val, end_val = current_data.get("chainage_from"), current_data.get("chainage_to")
    #             if start_val is None or end_val is None:
    #                 raise HTTPException(400, "Chainage 'From' and 'To' are mandatory for final submission.")
    #
    #             f_start, f_end = float(start_val), float(end_val)
    #             if f_start >= f_end:
    #                 raise HTTPException(400, "Logic Error: Chainage To must be greater than From.")
    #
    #             # Boundary Guard
    #             if f_start < s_from or f_end > s_to:
    #                 raise HTTPException(400, f"Boundary Error: Record outside site limits ({s_from}-{s_to} KM).")
    #
    #             # Methodology Gate
    #             if method_slug not in config["allowed_methods"]:
    #                 raise HTTPException(400, f"Method '{method_raw}' is not allowed for {master.name}.")
    #
    #             # Trenchless Inheritance
    #             if is_trenchless and not is_profile:
    #                 profile_data = await self._validate_trenchless_profile(db, site_id, f_start, f_end)
    #                 current_data.update({
    #                     k: profile_data.get(k) for k in
    #                     ("trenchless_type", "terrain_type", "starting_point_name", "ending_point_name","diameter_inch")
    #                     if current_data.get(k) is None
    #                 })
    #             if activity_slug(master.name) == "lowering" and payload.is_final_submit:
    #                 if not current_data.get("is_holiday_test_completed", False):
    #                     raise HTTPException(400, "Please mark Holiday testing as completed before submitting.")
    #
    #             # Schema Validation (skip for create-equipment, which has custom processing)
    #             if key != "create-equipment":
    #                 try:
    #                     schema_cls = ProfileSchema if is_profile else config["schema"]
    #                     validated = schema_cls(**current_data)
    #                     current_data = validated.model_dump()
    #                 except ValidationError as ve:
    #                     logger.error(f"Pydantic Validation failed: {ve}")
    #                     raise HTTPException(422, str(ve))
    #
    #             current_data["length_km"] = round(abs(f_end - f_start), 3)
    #
    #             # Gate Checks (Prerequisites & Overlaps)
    #             # if not is_profile and is_testing and key != "create-equipment":
    #             #     dep_list = ["backfilling"]
    #             #     await self._validate_prerequisite_coverage(db, site_id, f_start, f_end, dep_list)
    #
    #             if not is_profile and config.get("deps") and key != "create-equipment":
    #                 await self._validate_prerequisite_coverage(
    #                     db, site_id, f_start, f_end, config["deps"], method_slug
    #                 )
    #             if key != "create-equipment":
    #                 await self._handle_overlap_modal(
    #                     db, site_id, master.id, f_start, f_end, obj.id, actor_id,
    #                     payload.confirm_overlap_edit, is_profile, is_testing,method_slug
    #                 )
    #                 # Route Status (6 -> 7, 3 -> 23/25/5)
    #                 # For create-equipment, status is driven by individual equipment lifecycle,
    #                 # not by is_final_submit. Keep it as "Saved as Draft" (3) on creation.
    #                 obj.status_id = 7 if obj.status_id == 6 else (25 if is_profile else (5 if is_testing else 23))
    #         else:
    #             # --- DRAFT GATE ---
    #             df, dt = current_data.get("chainage_from"), current_data.get("chainage_to")
    #             if df is not None and dt is not None and float(dt) > float(df):
    #                 current_data["length_km"] = round(abs(float(dt) - float(df)), 3)
    #             if obj.status_id != 6:
    #                 obj.status_id = 3
    #
    #         # Persistence: Update details and force SQLAlchemy sync
    #         obj.activity_details = current_data
    #         obj.updated_by = actor_id
    #         flag_modified(obj, "activity_details")
    #
    #         # 8. ATOMIC REMARKS (Draft Overwrite Logic)
    #         if payload.remarks:
    #             history = await comment_service.get_for_owner(db, owner_type="activity_log", owner_id=obj.id)
    #             persist_new_remark = True
    #
    #             if history:
    #                 last = history[-1]
    #                 # IF IN DRAFT: Update existing remark to keep history clean
    #                 if not payload.is_final_submit and last.created_by == actor_id:
    #                     last.text = payload.remarks
    #                     db.add(last)
    #                     persist_new_remark = False
    #                 # IF IDENTICAL: Don't duplicate entries
    #                 elif last.text == payload.remarks:
    #                     persist_new_remark = False
    #
    #             if persist_new_remark:
    #                 await comment_service.create(
    #                     db, actor_id=actor_id,
    #                     obj_in=CommentCreate(text=payload.remarks, owner_type="activity_log", owner_id=obj.id)
    #                 )
    #
    #
    #         await db.commit()
    #         logger.info(f"Upsert Success: Record {obj.id} committed with Status {obj.status_id}.")
    #         return await self.get_by_id(db, obj.id)
    #
    #     except Exception as e:
    #         await db.rollback()
    #         logger.exception(f"Critical failure during activity upsert for Site {site_id}")
    #         if isinstance(e, HTTPException): raise e
    #         raise HTTPException(500, "Internal Server Error")
    async def upsert_activity(
            self,
            db: AsyncSession,
            *,
            site_id: int,
            activity_name: str,
            payload: ActivitySubmission,
            actor_id: int,
            activity_id: Optional[int] = None
    ):
        logger.info(
            f"Upsert Request: '{activity_name}' | Site {site_id} | Mode: {'FINAL' if payload.is_final_submit else 'DRAFT'}"
        )

        try:
            # ── 1. SITE SPECS ────────────────────────────────────────────────────────
            site = await db.scalar(select(Site).where(Site.id == site_id))
            if not site:
                raise HTTPException(404, "Site configuration missing.")

            s_meta = site.site_details or {}
            s_from = float(s_meta.get("chainage_from", 0))
            s_to = float(s_meta.get("chainage_to", 0))
            s_dia = float(s_meta.get("diameter_inch", 0))

            # ── 2. RESOLVE MASTER ACTIVITY ───────────────────────────────────────────
            activities = (await db.execute(select(MasterActivity))).scalars().all()
            master = next(
                (a for a in activities if activity_slug(a.name) == activity_slug(activity_name)),
                None
            )
            if not master:
                raise HTTPException(404, f"Activity type '{activity_name}' is not registered.")

            key = activity_slug(master.name)
            config = self.ACTIVITY_CONFIG.get(key)
            incoming_details = payload.activity_details or {}

            # ── 3. WORKFLOW FLAGS ────────────────────────────────────────────────────
            is_profile = (
                    str(incoming_details.get("is_feasibility_profile_submission", "false")).lower() == "true"
            )
            method_raw = incoming_details.get("laying_methodology", "")
            method_slug = activity_slug(str(method_raw))
            is_trenchless = method_slug == "trenchless"
            is_testing = key in (
                "flushing", "hydro-testing", "swabbing",
                "nitrogen-purging", "commissioning", "pipe-book-upload"
            )

            # ── 4. ATOMIC IDENTITY LOOKUP ────────────────────────────────────────────
            obj = None
            if activity_id:
                obj = await self.get(db, pk_id=activity_id)
            else:
                candidates = (await db.execute(
                    select(self.model).where(
                        self.model.site_id == site_id,
                        self.model.master_activity_id == master.id,
                        self.model.record_date == payload.record_date,
                        self.model.status_id.in_([3, 6, 30]),
                        self.model.is_deleted == 0
                    )
                )).scalars().all()

                valid_candidates = [
                    c for c in candidates
                    if str(c.activity_details.get(
                        "is_feasibility_profile_submission", "false"
                    )).lower() == ("true" if is_profile else "false")
                ]

                if valid_candidates:
                    input_f = incoming_details.get("chainage_from")
                    if input_f is not None:
                        target_f = round(float(input_f), 3)
                        obj = next(
                            (c for c in valid_candidates
                             if round(float(c.activity_details.get("chainage_from", -1)), 3) == target_f),
                            None
                        )
                    if not obj and len(valid_candidates) == 1 and key != "create-equipment":
                        obj = valid_candidates[0]
                        logger.info(f"Reusing daily draft record ID {obj.id}.")

            # ── 5. MUTABILITY GUARD ──────────────────────────────────────────────────
            if obj and obj.status_id not in (3, 6, 30):
                raise HTTPException(403, "This record is finalized and locked for editing.")

            # ── 6. INITIALIZE NEW RECORD ─────────────────────────────────────────────
            if not obj:
                obj = SiteActivity(
                    site_id=site_id,
                    master_activity_id=master.id,
                    record_date=payload.record_date,
                    status_id=3,
                    created_by=actor_id,
                    is_deleted=0,
                    activity_details={}
                )
                db.add(obj)

            if payload.record_date is None and is_profile:
                obj.record_date = date.today()

            await db.flush()

            # ── 7. DATA MERGE ────────────────────────────────────────────────────────
            current_data = dict(obj.activity_details or {})

            if key == "create-equipment":
                from app.modules.utils.equipment_logic import (
                    process_create_equipment_details, get_status_id_by_name
                )
                processed_data = await process_create_equipment_details(
                    db, obj.id, incoming_details, payload.record_date
                )
                current_data.update(processed_data)
                method_raw = current_data.get("laying_methodology", "")
                method_slug = activity_slug(str(method_raw))
                is_trenchless = method_slug == "trenchless"

                if not payload.is_final_submit and bool(processed_data.get("equipments")):
                    draft_status_id = await get_status_id_by_name(db, "Saved as draft")
                    obj.status_id = draft_status_id
            else:
                current_data.update(incoming_details)
                if method_slug:
                    current_data["laying_methodology"] = method_slug

            # Diameter guard — strict even on draft
            input_dia = incoming_details.get("diameter_inch")
            if input_dia is not None and float(input_dia) != s_dia:
                raise HTTPException(400, f"Diameter Mismatch: This site design is {s_dia} inch.")
            current_data["diameter_inch"] = s_dia

            if not current_data.get("starting_point_name"):
                current_data["starting_point_name"] = s_meta.get("starting_point_name")
            if not current_data.get("ending_point_name"):
                current_data["ending_point_name"] = s_meta.get("ending_point_name")

            # ── 8. SUBMIT PATH ───────────────────────────────────────────────────────
            if payload.is_final_submit:
                is_work_rework = obj.status_id == 6
                is_drawing_rework = obj.status_id == 30

                is_profile = (
                        str(incoming_details.get("is_feasibility_profile_submission", "false")).lower() == "true"
                )

                if not is_profile and payload.record_date is None:
                    raise HTTPException(400, "Record date is required for DPR submission.")

                start_val = current_data.get("chainage_from")
                end_val = current_data.get("chainage_to")
                if start_val is None or end_val is None:
                    raise HTTPException(400, "Chainage From and To are mandatory for final submission.")

                f_start, f_end = float(start_val), float(end_val)
                if f_start >= f_end:
                    raise HTTPException(400, "Chainage To must be greater than Chainage From.")

                if f_start < s_from or f_end > s_to:
                    raise HTTPException(
                        400,
                        f"Boundary Error: Record outside site limits ({s_from}–{s_to} KM)."
                    )

                if method_slug not in config["allowed_methods"]:
                    raise HTTPException(400, f"Method '{method_raw}' is not allowed for {master.name}.")

                if is_work_rework or is_drawing_rework:
                    if not payload.remarks or not payload.remarks.strip():
                        raise HTTPException(400, "Remarks are required when resubmitting after rework.")
                    if is_work_rework:
                        attachments = obj.activity_attachments or {}
                        if sum(len(v) for v in attachments.values()) == 0:
                            raise HTTPException(400, "Please upload at least one document when resubmitting after rework.")

                if is_trenchless and not is_profile:
                    profile_data = await self._validate_trenchless_profile(db, site_id, f_start, f_end)
                    current_data.update({
                        k: profile_data.get(k)
                        for k in ("trenchless_type", "terrain_type",
                                  "starting_point_name", "ending_point_name", "diameter_inch")
                        if current_data.get(k) is None
                    })

                if key == "lowering" and not current_data.get("is_holiday_test_completed", False):
                    raise HTTPException(400, "Please mark Holiday testing as completed before submitting.")

                if key != "create-equipment":
                    try:
                        schema_cls = ProfileSchema if is_profile else config["schema"]
                        validated = schema_cls(**current_data)
                        current_data = validated.model_dump()
                    except ValidationError as ve:
                        raise HTTPException(422, str(ve))

                current_data["length_km"] = round(abs(f_end - f_start), 3)

                if not is_profile and config.get("deps") and key != "create-equipment":
                    await self._validate_prerequisite_coverage(
                        db, site_id, f_start, f_end, config["deps"], method_slug
                    )

                if key != "create-equipment":
                    await self._handle_overlap_modal(
                        db, site_id, master.id, f_start, f_end,
                        obj.id, actor_id,
                        payload.confirm_overlap_edit,
                        is_profile, is_testing, method_slug
                    )

                if is_work_rework:
                    obj.status_id = 7
                elif is_drawing_rework:
                    obj.status_id = 31
                elif is_profile:
                    obj.status_id = 29
                elif is_testing:
                    obj.status_id = 5
                else:
                    obj.status_id = 23

            # ── 9. DRAFT PATH ────────────────────────────────────────────────────────
            else:
                df, dt = current_data.get("chainage_from"), current_data.get("chainage_to")
                if df is not None and dt is not None and float(dt) > float(df):
                    current_data["length_km"] = round(abs(float(dt) - float(df)), 3)
                if obj.status_id != 6:  # preserve rework status on draft save
                    obj.status_id = 3

            # ── 10. PERSIST ──────────────────────────────────────────────────────────
            obj.activity_details = current_data
            obj.updated_by = actor_id
            flag_modified(obj, "activity_details")

            # ── 11. REMARKS ──────────────────────────────────────────────────────────
            if payload.remarks:
                history = await comment_service.get_for_owner(
                    db, owner_type="activity_log", owner_id=obj.id
                )
                persist_new_remark = True

                if history:
                    last = history[-1]
                    if not payload.is_final_submit and last.created_by == actor_id:
                        last.text = payload.remarks
                        db.add(last)
                        persist_new_remark = False
                    elif last.text == payload.remarks:
                        persist_new_remark = False

                if persist_new_remark:
                    await comment_service.create(
                        db,
                        actor_id=actor_id,
                        obj_in=CommentCreate(
                            text=payload.remarks,
                            owner_type="activity_log",
                            owner_id=obj.id
                        )
                    )

            await db.commit()
            logger.info(f"Upsert Success: Record {obj.id} committed with Status {obj.status_id}.")
            return await self.get_by_id(db, obj.id)

        except Exception as e:
            await db.rollback()
            logger.exception(f"Critical failure during activity upsert for Site {site_id}")
            if isinstance(e, HTTPException):
                raise e
            raise HTTPException(500, "Internal Server Error")
    async def submit_day_to_tpi(self, db: AsyncSession, site_ids: List[int], record_date: date, activity_ids: List[int], actor_id: int):
        """Submits eligible DPR logs to TPI with full validation."""
        try:
            # 5. Check if any activity exists for the selected date & sites
            existing = (await db.execute(
                select(self.model.id, self.model.status_id, self.model.master_activity_id)
                .where(
                    self.model.site_id.in_(site_ids),
                    self.model.record_date == record_date,
                    self.model.is_deleted == 0,
                    self.model.master_activity_id.in_(activity_ids)
                )
            )).all()

            if not existing:
                raise HTTPException(400, "No construction activity found for the selected date.")

            # 7. Check if ALL selected records are already submitted to TPI or approved
            #    Status 5 = Submitted to TPI, Status 9 = Approved → cannot resubmit
            #    Status 23 = Submitted in DPR → can be submitted to TPI
            #    Status 7 = Rework submitted → can be reprocessed
            non_submittable = {5, 9}  # Submitted to TPI, Approved
            all_blocked = all(r.status_id in non_submittable for r in existing)

            if all_blocked:
                raise HTTPException(400, "Selected record cannot be submitted.")

            # 1. Promote new submissions from DPR Bucket (23) -> Submitted to TPI (5)
            res_new = await db.execute(
                update(self.model)
                .where(
                    self.model.site_id.in_(site_ids),
                    self.model.record_date == record_date,
                    self.model.status_id == 23,
                    self.model.master_activity_id.in_(activity_ids)
                )
                .values(status_id=5, updated_by=actor_id)
            )

            # 2. Keep Rework Submitted (7) at Status 7 - but update updated_by stamp
            res_rework = await db.execute(
                update(self.model)
                .where(
                    self.model.site_id.in_(site_ids),
                    self.model.record_date == record_date,
                    self.model.status_id == 7,
                    self.model.master_activity_id.in_(activity_ids)
                )
                .values(updated_by=actor_id)
            )

            await db.commit()
            affected = res_new.rowcount + res_rework.rowcount
            
            return {
                "status": "success", 
                "count": affected, 
                "message": f"{res_new.rowcount} new activities submitted, {res_rework.rowcount} reworks processed."
            }

        except HTTPException:
            raise
        except Exception:
            await db.rollback()
            logger.exception("Failed to submit DPR")
            raise HTTPException(500, "Unable to submit DPR. Please try again later.")

    async def get_virtual_dpr(
            self,
            db: AsyncSession,
            user: Any,
            site_ids: Optional[List[int]],
            start_date: Optional[date],
            end_date: Optional[date],
            status_filter: Optional[List[str]] = None,
            project_id: Optional[int] = None,
            search_project: Optional[str] = None,
            search_site: Optional[str] = None,
            activity_name_filter: Optional[List[str]] = None,
            page: int = 1,
            size: int = 10,
            sort_order: str = "desc"
    ):
        """Returns grouped DPR for one or more sites within a date range."""
        try:
            allowed_statuses = set(DPR_VISIBLE_STATUS_IDS)
            user_role = getattr(user, "role", None)
            if user_role == UserRole.TPI_ENGINEER:
                allowed_statuses.discard(23)

            query = (
                select(self.model)
                .options(joinedload(self.model.master_activity), joinedload(self.model.status))
                .where(self.model.is_deleted == 0, self.model.status_id.in_(allowed_statuses))
            )

            # Date range filter (optional now)
            if start_date and end_date:
                query = query.where(self.model.record_date.between(start_date, end_date))
            elif start_date:
                query = query.where(self.model.record_date >= start_date)
            elif end_date:
                query = query.where(self.model.record_date <= end_date)

            if site_ids:
                query = query.where(self.model.site_id.in_(site_ids))

            # Project filters: resolve matching site_ids from projects/sites tables
            if project_id or search_project:
                from app.modules.sites.models import Site
                from app.modules.projects.models import Project

                project_query = select(Site.id).join(Project, Site.project_id == Project.id)

                if project_id:
                    project_query = project_query.where(Project.id == project_id)

                if search_project:
                    search_term = f"%{search_project}%"
                    project_query = project_query.where(
                        (Project.project_name.ilike(search_term)) | (Project.project_id.ilike(search_term))
                    )

                matching_site_ids = (await db.execute(project_query)).scalars().all()
                if not matching_site_ids:
                    raise HTTPException(400, "No sites found matching the provided project criteria.")
                query = query.where(self.model.site_id.in_(matching_site_ids))

            if search_site:
                from app.modules.sites.models import Site
                site_query = select(Site.id)
                search_term = f"%{search_site}%"
                site_query = site_query.where((Site.site_name.ilike(search_term)) | (Site.site_id.ilike(search_term)))
                matching_search_site_ids = (await db.execute(site_query)).scalars().all()
                if not matching_search_site_ids:
                    raise HTTPException(400, "No sites found matching the provided site criteria.")
                query = query.where(self.model.site_id.in_(matching_search_site_ids))

            # Resolve status array to IDs
            resolved_status_ids = []
            if status_filter:
                from app.modules.status.models import Status as StatusModel
                all_statuses = (await db.execute(select(StatusModel))).scalars().all()
                filter_slugs = {activity_slug(s) for s in status_filter}
                resolved_status_ids = [st.id for st in all_statuses if activity_slug(st.status_name) in filter_slugs]

            # Resolve activity array to IDs
            resolved_activity_ids = []
            from app.modules.activities.models import MasterActivity
            if activity_name_filter:
                all_activities = (await db.execute(select(MasterActivity))).scalars().all()
                filter_slugs = {activity_slug(a) for a in activity_name_filter}
                resolved_activity_ids = [act.id for act in all_activities if activity_slug(act.name) in filter_slugs]

            # 1. Activity Status Options (Include activity filter, NOT status filter)
            status_avail_query = query
            if resolved_activity_ids:
                status_avail_query = status_avail_query.where(self.model.master_activity_id.in_(resolved_activity_ids))
            
            from app.modules.common.base_service import get_available_statuses_with_counts
            status_rows = await get_available_statuses_with_counts(db, status_avail_query, self.model)
            from app.modules.common.base_schemas import StatusFilterOption, ActivityTypeFilterOption
            available_statuses = [StatusFilterOption(id=r[0], status_name=r[1], count=r[2]) for r in status_rows]

            # 2. Activity Name Options (Include status filter, NOT activity filter)
            act_avail_query = query
            if resolved_status_ids:
                act_avail_query = act_avail_query.where(self.model.status_id.in_(resolved_status_ids))

            subq = act_avail_query.with_only_columns(self.model.id, self.model.master_activity_id).subquery()
            act_q = (
                select(MasterActivity.name, func.count(subq.c.id))
                .join(subq, MasterActivity.id == subq.c.master_activity_id)
                .where(MasterActivity.is_deleted == 0)
                .group_by(MasterActivity.name)
                .order_by(MasterActivity.name)
            )
            act_rows = (await db.execute(act_q)).all()
            available_activities = [ActivityTypeFilterOption(value=r[0], count=r[1]) for r in act_rows]

            # 3. Final Query (Combine ALL filters)
            final_query = query
            if resolved_status_ids:
                final_query = final_query.where(self.model.status_id.in_(resolved_status_ids))
            if resolved_activity_ids:
                final_query = final_query.where(self.model.master_activity_id.in_(resolved_activity_ids))

            total_count = await db.scalar(select(func.count()).select_from(final_query.subquery()))
            
            from app.core.pagination import create_paginated_response
            base_pg = create_paginated_response([], total_count, page, size)

            if sort_order.lower() == "asc":
                final_query = final_query.order_by(self.model.record_date.asc())
            else:
                final_query = final_query.order_by(self.model.record_date.desc())
                
            final_query = final_query.offset((page - 1) * size).limit(size)
            logs = (await db.execute(final_query)).scalars().all()

            from app.modules.utils.dashboard_helpers import ASSET_LAYOUTS
            construction_names = {n.lower() for n in ASSET_LAYOUTS["STEEL PIPELINE"]["groups"]["Construction Activities"]}

            grouped: Dict[str, List[ActivityOut]] = {}
            for log in logs:
                act_name_lower = log.master_activity.name.lower()
                if act_name_lower in construction_names:
                    await self._hydrate_response(db, log)
                    grouped.setdefault(act_name_lower, []).append(ActivityOut.model_validate(log))

            from app.modules.common.base_schemas import StatusFilterCategory, ActivityTypeFilterCategory
            from app.modules.activities.schemas import DPRFilters
            
            return {
                "site_ids": site_ids,
                "start_date": start_date,
                "end_date": end_date,
                "activities": grouped,
                "pagination": base_pg.pagination.model_dump(),
                "filters": DPRFilters(
                    activity_status=StatusFilterCategory(
                        selected=resolved_status_ids,
                        options=available_statuses
                    ),
                    activity_name=ActivityTypeFilterCategory(
                        selected=activity_name_filter or [],
                        options=available_activities
                    )
                ).model_dump()
            }

        except HTTPException:
            raise
        except Exception:
            # 10. System error (load)
            logger.exception("Failed to load DPR data")
            raise HTTPException(500, "Unable to load activity data. Refresh and try again.")

    # async def list_site_activities(
    #         self,
    #         db: AsyncSession,
    #         site_id: int,
    #         activity_name: Optional[str] = None,
    #         laying_methodology: Optional[str] = None,
    #         activity_id: Optional[int] = None,
    #         page: int = 1,
    #         size: int = 50,
    #         sort_by: str = "record_date",
    #         order: Any = None,
    #         search_name: Optional[str] = None,
    #         start_date: Optional[date] = None,
    #         end_date: Optional[date] = None,
    #         status_id: Optional[List[int]] = None,
    #         created_by_ids: Optional[List[int]] = None
    # ) -> Any:
    #
    #     logger.info(
    #         f"[LIST_SITE_ACTIVITIES] START | site_id={site_id} activity_name={activity_name} "
    #         f"laying_methodology={laying_methodology} activity_id={activity_id}"
    #     )
    #
    #     if activity_id:
    #         activity_name = None
    #         laying_methodology = None
    #         logger.info(f"[LIST_SITE_ACTIVITIES] activity_id={activity_id} provided — filters cleared")
    #
    #     logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2: Building work_query for site_id={site_id}")
    #     work_query = (
    #         select(self.model)
    #         .options(
    #             joinedload(self.model.master_activity),
    #             joinedload(self.model.status),
    #             joinedload(self.model.creator),
    #             joinedload(self.model.updater)
    #         )
    #         .where(
    #             self.model.site_id == site_id,
    #             self.model.is_deleted == 0
    #             #  REMOVED both killer filters
    #         )
    #     )
    #
    #     if activity_id:
    #         logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2: Filtering by activity_id={activity_id}")
    #         work_query = work_query.where(self.model.id == activity_id)
    #     else:
    #         if search_name:
    #             search_val = f"%{search_name}%"
    #             from sqlalchemy import or_
    #             work_query = work_query.where(
    #                 or_(
    #                     self.model.activity_details['length_km'].astext.ilike(search_val),
    #                     self.model.activity_details['laying_methodology'].astext.ilike(search_val)
    #                 )
    #             )
    #         if start_date:
    #             work_query = work_query.where(self.model.record_date >= start_date)
    #         if end_date:
    #             work_query = work_query.where(self.model.record_date <= end_date)
    #         if status_id:
    #             work_query = work_query.where(self.model.status_id.in_(status_id))
    #         if created_by_ids:
    #             work_query = work_query.where(self.model.created_by.in_(created_by_ids))
    #
    #         if activity_name:
    #             logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2: Filtering by activity_name={activity_name}")
    #             work_query = work_query.join(MasterActivity).where(MasterActivity.name.ilike(activity_name))
    #         if laying_methodology:
    #             m_slug = activity_slug(laying_methodology)
    #             logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2: Filtering by laying_methodology slug={m_slug}")
    #             work_query = work_query.where(
    #                 func.replace(
    #                     func.lower(self.model.activity_details['laying_methodology'].astext),
    #                     " ", "-"
    #                 ).like(f"%{m_slug}%")
    #             )
    #
    #     work_logs = (await db.execute(work_query)).scalars().all()
    #     logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2: work_logs fetched count={len(work_logs)}")
    #
    #     # ─── STEP 2a (REARRANGED): Fetch feasibility design records ───
    #     design_records = []
    #     if not laying_methodology or activity_slug(laying_methodology) == "trenchless":
    #         logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2a: Fetching feasibility design records for site_id={site_id}")
    #         design_query = (
    #             select(self.model)
    #             .options(
    #                 joinedload(self.model.master_activity),
    #                 joinedload(self.model.status),
    #                 joinedload(self.model.creator),
    #                 joinedload(self.model.updater)
    #             )
    #             .where(
    #                 self.model.site_id == site_id,
    #                 self.model.status_id.in_([3, 20, 21, 23, 24, 25, 27]),
    #                 self.model.is_deleted == 0,
    #                 self.model.activity_details['is_feasibility_profile_submission'].astext == 'true'
    #             )
    #         )
    #
    #         # Optimization: If work_logs is empty, load design fallback with SQL date bounds
    #         if not work_logs:
    #             if start_date:
    #                 design_query = design_query.where(self.model.record_date >= start_date)
    #             if end_date:
    #                 design_query = design_query.where(self.model.record_date <= end_date)
    #
    #         design_records = (await db.execute(design_query)).scalars().all()
    #         logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2a: design_records fetched count={len(design_records)}")
    #     else:
    #         logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2a: SKIPPED — laying_methodology={laying_methodology} is not trenchless")
    #
    #     processed_designs = sorted(
    #         [
    #             {
    #                 "obj": d,
    #                 "from": float((d.activity_details or {}).get("chainage_from", 0)),
    #                 "to": float((d.activity_details or {}).get("chainage_to", 0))
    #             }
    #             for d in design_records if d.activity_details
    #         ],
    #         key=lambda d: (0 if d["obj"].status_id == 24 else 1)
    #     )
    #     logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2a: processed_designs count={len(processed_designs)}")
    #
    #     pool = [
    #         {
    #             "id": d.id,
    #             "chainage_from": float(d.activity_details.get("chainage_from", 0)),
    #             "chainage_to": float(d.activity_details.get("chainage_to", 0)),
    #             "type": d.activity_details.get("trenchless_type"),
    #             "terrain": d.activity_details.get("terrain_type"),
    #             "length": d.activity_details.get("length_km")
    #         }
    #         for d in design_records if d.status_id == 24
    #     ]
    #     logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2a: approved pool (status 24) count={len(pool)}")
    #
    #     unified_response: List[ActivityDisplayOut] = []
    #
    #     # ─── FALLBACK: No work logs — show feasibility rows only ───
    #     if not work_logs:
    #         logger.info(f"[LIST_SITE_ACTIVITIES] STEP 3: No work logs — entering design fallback")
    #
    #         for design in design_records:
    #
    #             if not design.activity_details:
    #                 logger.warning(
    #                     f"[LIST_SITE_ACTIVITIES] STEP 3: Skipping design id={design.id} — empty activity_details")
    #                 continue
    #
    #             if activity_name and activity_slug(design.master_activity.name) != activity_slug(activity_name):
    #                 logger.info(
    #                     f"[LIST_SITE_ACTIVITIES] STEP 3: Skipping design id={design.id} — activity_name mismatch")
    #                 continue
    #
    #             await self._hydrate_response(db, design)
    #
    #             method = activity_slug(design.activity_details.get("laying_methodology", "trenchless"))
    #             design.laying_methodology = method
    #
    #             is_feasibility_approved = design.status_id == 24
    #             design.is_feasibility_approved = is_feasibility_approved
    #
    #             #  Uses helper — includes role and unique_id
    #             design.feasibility_details = self._build_feasibility_details(design, is_feasibility_approved)
    #             design.activity_details = None
    #             design.approved_profiles = pool if is_feasibility_approved else []
    #
    #             if design.status_id == 25:
    #                 design.status_name = "Document Submitted"
    #             elif design.status_id == 24:
    #                 design.status_name = "Document Approved"
    #
    #             logger.info(
    #                 f"[LIST_SITE_ACTIVITIES] STEP 3: Design fallback — id={design.id} "
    #                 f"status_id={design.status_id} is_feasibility_approved={is_feasibility_approved} "
    #                 f"approved_profiles_count={len(design.approved_profiles)}"
    #             )
    #             unified_response.append(ActivityDisplayOut.model_validate(design))
    #
    #         unified_response.sort(key=lambda x: x.record_date or date.min, reverse=True)
    #         logger.info(f"[LIST_SITE_ACTIVITIES] END: Returning fallback response count={len(unified_response)}")
    #
    #     else:
    #         # ─── STEP 3: Process each work log ───
    #         logger.info(f"[LIST_SITE_ACTIVITIES] STEP 3: Processing {len(work_logs)} work log(s)")
    #
    #         for work in work_logs:
    #
    #             if not work.activity_details:
    #                 logger.warning(
    #                     f"[LIST_SITE_ACTIVITIES] STEP 3: Skipping work log id={work.id} — empty activity_details")
    #                 continue
    #
    #             await self._hydrate_response(db, work)
    #
    #             method = activity_slug(work.activity_details.get("laying_methodology", "open-trench"))
    #             work.laying_methodology = method
    #             work.feasibility_details = None
    #             work.approved_profiles = []
    #             matched_design = None
    #
    #             logger.info(
    #                 f"[LIST_SITE_ACTIVITIES] STEP 3: Processing work log id={work.id} "
    #                 f"activity={work.activity_name} method={method} status_id={work.status_id}"
    #             )
    #
    #             if method == "trenchless":
    #                 is_feasibility_approved = False
    #
    #                 w_f = float(work.activity_details.get("chainage_from", 0))
    #                 w_t = float(work.activity_details.get("chainage_to", 0))
    #                 logger.info(f"[LIST_SITE_ACTIVITIES] STEP 3: Trenchless work log id={work.id} chainage={w_f}-{w_t}")
    #
    #                 matched_design = next(
    #                     (d["obj"] for d in processed_designs if d["from"] <= w_f and d["to"] >= w_t),
    #                     None
    #                 )
    #
    #                 work.approved_profiles = pool  # always full pool for trenchless
    #
    #                 if matched_design:
    #                     is_feasibility_approved = matched_design.status_id == 24
    #                     logger.info(
    #                         f"[LIST_SITE_ACTIVITIES] STEP 3: Matched design id={matched_design.id} "
    #                         f"status_id={matched_design.status_id} is_feasibility_approved={is_feasibility_approved}"
    #                     )
    #                     #  Uses helper — includes role and unique_id
    #                     work.feasibility_details = self._build_feasibility_details(matched_design, is_feasibility_approved)
    #                 else:
    #                     is_feasibility_approved = True
    #                     work.feasibility_details = None
    #                     logger.info(
    #                         f"[LIST_SITE_ACTIVITIES] STEP 3: No matched design for work log id={work.id} "
    #                         f"chainage={w_f}-{w_t} — legacy record, pool count={len(pool)}"
    #                     )
    #
    #             else:
    #                 is_feasibility_approved = None
    #                 work.approved_profiles = []
    #                 logger.info(f"[LIST_SITE_ACTIVITIES] STEP 3: work log id={work.id} is open-trench — N/A")
    #
    #             work.is_feasibility_approved = is_feasibility_approved
    #
    #             if method == "trenchless" and matched_design and not is_feasibility_approved:
    #                 work.activity_details = None
    #                 logger.info(
    #                     f"[LIST_SITE_ACTIVITIES] STEP 3: work log id={work.id} — "
    #                     f"feasibility pending (design status_id={matched_design.status_id}), hiding activity_details"
    #                 )
    #             else:
    #                 if work.activity_details:
    #                     work.activity_details.update({
    #                         "created_date": work.created_date.isoformat() if work.created_date else None,
    #                         "updated_date": work.updated_date.isoformat() if work.updated_date else None,
    #                         "created_by": work.creator.full_name if work.creator else None,
    #                         "created_by_role": work.creator.role.value if (work.creator and work.creator.role) else None,
    #                         "created_by_unique_id": self._get_unique_id(work.creator),
    #                         "updated_by": work.updater.full_name if work.updater else None,
    #                         "updated_by_role": work.updater.role.value if (work.updater and work.updater.role) else None,
    #                         "updated_by_unique_id": self._get_unique_id(work.updater),
    #                     })
    #                 logger.info(
    #                     f"[LIST_SITE_ACTIVITIES] STEP 3: work log id={work.id} — "
    #                     f"activity_details populated, approved_profiles count={len(work.approved_profiles)}"
    #                 )
    #
    #             unified_response.append(ActivityDisplayOut.model_validate(work))
    #
    #     # Sort Logic
    #     is_desc = str(order).upper().endswith("DESC")
    #     from datetime import datetime
    #     f_sort = str(sort_by).lower().strip().replace(" ", "_").replace("%20", "_")
    #
    #     def _get_sort_key(x):
    #         if f_sort in ("updated_date", "last_updated_by", "updated_by", "last_updated"):
    #             val = x.updated_date
    #             if val:
    #                 return val.replace(tzinfo=None) if hasattr(val, "replace") else val
    #             return datetime.min
    #         else:
    #             val = x.record_date
    #             from datetime import date
    #             if val:
    #                 return val
    #             return date.min
    #
    #     unified_response.sort(key=_get_sort_key, reverse=is_desc)
    #
    #     logger.info(f"[LIST_SITE_ACTIVITIES] END: Returning unified_response count={len(unified_response)}")
    #
    #     if activity_id:
    #         return unified_response
    #
    #     # Ignore-Self Cascading Filters
    #     from app.modules.status.models import Status
    #     from sqlalchemy import or_
    #
    #     base_filter_query = select(self.model.id).where(self.model.site_id == site_id, self.model.is_deleted == 0)
    #     if search_name:
    #         search_val = f"%{search_name}%"
    #         base_filter_query = base_filter_query.where(
    #             or_(
    #                 self.model.activity_details['length_km'].astext.ilike(search_val),
    #                 self.model.activity_details['laying_methodology'].astext.ilike(search_val)
    #             )
    #         )
    #     if start_date: base_filter_query = base_filter_query.where(self.model.record_date >= start_date)
    #     if end_date: base_filter_query = base_filter_query.where(self.model.record_date <= end_date)
    #     if laying_methodology:
    #         m_slug = activity_slug(laying_methodology)
    #         base_filter_query = base_filter_query.where(func.replace(func.lower(self.model.activity_details['laying_methodology'].astext), " ", "-").like(f"%{m_slug}%"))
    #
    #     q_status = base_filter_query
    #     if activity_name: q_status = q_status.join(MasterActivity).where(MasterActivity.name.ilike(activity_name))
    #     if created_by_ids: q_status = q_status.where(self.model.created_by.in_(created_by_ids))
    #
    #     status_subq = q_status.subquery()
    #     status_counts = (await db.execute(
    #         select(Status.id, Status.status_name, func.count())
    #         .select_from(status_subq)
    #         .join(self.model, self.model.id == getattr(status_subq.c, "id"))
    #         .join(Status, Status.id == self.model.status_id)
    #         .group_by(Status.id, Status.status_name)
    #     )).all()
    #
    #     q_user = base_filter_query
    #     if activity_name: q_user = q_user.join(MasterActivity).where(MasterActivity.name.ilike(activity_name))
    #     if status_id: q_user = q_user.where(self.model.status_id.in_(status_id))
    #
    #     user_subq = q_user.subquery()
    #     user_counts = (await db.execute(
    #         select(User.id, User.email, User.full_name, User.role, func.count())
    #         .select_from(user_subq)
    #         .join(self.model, self.model.id == getattr(user_subq.c, "id"))
    #         .join(User, User.id == self.model.created_by)
    #         .group_by(User.id, User.email, User.full_name, User.role)
    #     )).all()
    #
    #     q_act = base_filter_query
    #     if status_id: q_act = q_act.where(self.model.status_id.in_(status_id))
    #     if created_by_ids: q_act = q_act.where(self.model.created_by.in_(created_by_ids))
    #
    #     act_subq = q_act.subquery()
    #     act_counts = (await db.execute(
    #         select(MasterActivity.name, func.count())
    #         .select_from(act_subq)
    #         .join(self.model, self.model.id == getattr(act_subq.c, "id"))
    #         .join(MasterActivity, MasterActivity.id == self.model.master_activity_id)
    #         .group_by(MasterActivity.name)
    #     )).all()
    #
    #     status_opts = [{"id": r[0], "status_name": r[1], "count": r[2]} for r in status_counts]
    #     user_opts = [{"id": r[0], "email": r[1], "full_name": r[2], "role": getattr(r[3], "value", str(r[3])), "count": r[4], "unique_id": None} for r in user_counts]
    #     act_opts = [{"value": r[0], "count": r[1]} for r in act_counts]
    #
    #     total_count = len(unified_response)
    #     paginated_items = unified_response[(page - 1) * size : page * size]
    #
    #     from app.core.pagination import create_paginated_response
    #     base_pg = create_paginated_response(paginated_items, total_count, page, size)
    #
    #     from .schemas import SiteActivityPaginatedResponse, SiteActivityFilters
    #     from app.modules.common.base_schemas import StatusFilterCategory, ActivityTypeFilterCategory, UserFilterCategory
    #
    #     return SiteActivityPaginatedResponse(
    #         items=base_pg.items,
    #         pagination=base_pg.pagination,
    #         filters=SiteActivityFilters(
    #             activity_status=StatusFilterCategory(selected=status_id or [], options=status_opts),
    #             activity=ActivityTypeFilterCategory(selected=[activity_name] if activity_name else [], options=act_opts),
    #             created_by=UserFilterCategory(selected=created_by_ids or [], options=user_opts)
    #         )
    #     )
    def _resolve_trenchless_flags(self, w_f: float, w_t: float, design_by_chainage: Dict[tuple, SiteActivity]):
        """
        For given trenchless work chainage, find best matching design:
        - is_feasibility_approved: True ONLY if design status == 24
        - feasibility_details: populated for ALL design states
        - show_activity_details: True ONLY if design approved
        """
        matched = None
        for (d_f, d_t), d_obj in design_by_chainage.items():
            if d_f <= w_f and d_t >= w_t:  # design COVERS the work chainage
                matched = d_obj
                break

        if matched is None:
            # Legacy record — no profile system existed for this chainage
            logger.warning(
                f"[LIST_SITE_ACTIVITIES] Orphan trenchless chainage={w_f}-{w_t} — legacy record"
            )
            return None, None, True  # (is_approved, feas_details, show_activity)

        is_approved = matched.status_id == 24
        feas_details = self._build_feasibility_details(matched, is_approved)
        show_activity = is_approved

        return is_approved, feas_details, show_activity, matched
    async def list_site_activities(
            self,
            db: AsyncSession,
            site_id: int,
            activity_name: Optional[str] = None,
            laying_methodology: Optional[str] = None,
            activity_id: Optional[int] = None,
            page: int = 1,
            size: int = 50,
            sort_by: str = "record_date",
            order: Any = None,
            search_name: Optional[str] = None,
            start_date: Optional[date] = None,
            end_date: Optional[date] = None,
            status_id: Optional[List[int]] = None,
            created_by_ids: Optional[List[int]] = None
    ) -> Any:

        logger.info(
            f"[LIST_SITE_ACTIVITIES] START | site_id={site_id} activity_name={activity_name} "
            f"laying_methodology={laying_methodology} activity_id={activity_id}"
        )

        if activity_id:
            activity_name = None
            laying_methodology = None
            logger.info(f"[LIST_SITE_ACTIVITIES] activity_id={activity_id} — filters cleared")

        # ─── STEP 1: Fetch ALL feasibility/profile records for this site ──────────
        # Covers every status a profile can be in:
        # 3=Draft, 6=Rework, 19=Drawing Sent for Rework, 20=Drawing Rework Submitted,
        # 21=Submitted to DPR (profile phase), 24=Document Approved, 25=Drawing Submitted to TPI, 27=superseded
        design_records = []
        design_by_chainage: Dict[tuple, SiteActivity] = {}  # best design per chainage key
        pool: List[dict] = []  # approved profiles only (status=24)

        if not laying_methodology or activity_slug(laying_methodology) == "trenchless":
            logger.info(f"[LIST_SITE_ACTIVITIES] STEP 1: Fetching all profile records site_id={site_id}")
            design_query = (
                select(self.model)
                .options(
                    joinedload(self.model.master_activity),
                    joinedload(self.model.status),
                    joinedload(self.model.creator),
                    joinedload(self.model.updater)
                )
                .where(
                    self.model.site_id == site_id,
                    self.model.is_deleted == 0,
                    # ALL statuses a profile can be in — do NOT restrict here
                    self.model.activity_details['is_feasibility_profile_submission'].astext == 'true'
                )
            )
            design_records = (await db.execute(design_query)).scalars().all()
            logger.info(f"[LIST_SITE_ACTIVITIES] STEP 1: design_records count={len(design_records)}")

            # Build chainage → best_design map
            # Priority: status=24 (approved) > status=25 (submitted) > status=19 (rework) > others
            STATUS_PRIORITY = {24: 0, 20: 1, 29: 2, 7: 3, 21: 4, 30: 5, 31: 6, 6: 7, 3: 8, 33: 9}
            for d in design_records:
                if not d.activity_details:
                    continue
                key = (
                    round(float(d.activity_details.get("chainage_from", 0)), 3),
                    round(float(d.activity_details.get("chainage_to", 0)), 3)
                )
                existing = design_by_chainage.get(key)
                if existing is None:
                    design_by_chainage[key] = d
                else:
                    # Lower priority number = higher priority
                    if STATUS_PRIORITY.get(d.status_id, 99) < STATUS_PRIORITY.get(existing.status_id, 99):
                        design_by_chainage[key] = d

            # Approved profiles pool
            pool = [
                {
                    "id": d.id,
                    "chainage_from": float(d.activity_details.get("chainage_from", 0)),
                    "chainage_to": float(d.activity_details.get("chainage_to", 0)),
                    "type": d.activity_details.get("trenchless_type"),
                    "terrain": d.activity_details.get("terrain_type"),
                    "length": d.activity_details.get("length_km")
                }
                for d in design_records if d.status_id == 24 and d.activity_details
            ]
            logger.info(
                f"[LIST_SITE_ACTIVITIES] STEP 1: design_by_chainage keys={len(design_by_chainage)} pool={len(pool)}"
            )

        # ─── STEP 2: Fetch work logs (is_feasibility_profile_submission = false OR null) ──
        logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2: Building work_query site_id={site_id}")
        work_query = (
            select(self.model)
            .options(
                joinedload(self.model.master_activity),
                joinedload(self.model.status),
                joinedload(self.model.creator),
                joinedload(self.model.updater)
            )
            .where(
                self.model.site_id == site_id,
                self.model.is_deleted == 0,
                #  CRITICAL: Exclude profile records from work logs
                func.coalesce(
                    self.model.activity_details['is_feasibility_profile_submission'].astext,
                    'false'
                ) != 'true'
            )
        )

        if activity_id:
            work_query = work_query.where(self.model.id == activity_id)
        else:
            if search_name:
                search_val = f"%{search_name}%"
                from sqlalchemy import or_
                work_query = work_query.where(
                    or_(
                        self.model.activity_details['laying_methodology'].astext.ilike(search_val),
                    )
                )
            if start_date:
                work_query = work_query.where(self.model.record_date >= start_date)
            if end_date:
                work_query = work_query.where(self.model.record_date <= end_date)
            if status_id:
                work_query = work_query.where(self.model.status_id.in_(status_id))
            if created_by_ids:
                work_query = work_query.where(self.model.created_by.in_(created_by_ids))
            if activity_name:
                work_query = work_query.join(MasterActivity).where(
                    MasterActivity.name.ilike(activity_name)
                )
            if laying_methodology:
                m_slug = activity_slug(laying_methodology)
                work_query = work_query.where(
                    func.replace(
                        func.lower(self.model.activity_details['laying_methodology'].astext),
                        " ", "-"
                    ).like(f"%{m_slug}%")
                )

        work_logs = (await db.execute(work_query)).scalars().all()
        logger.info(f"[LIST_SITE_ACTIVITIES] STEP 2: work_logs count={len(work_logs)}")

        unified_response: List[ActivityDisplayOut] = []

        # ─── HELPER: resolve is_feasibility_approved and feasibility_details ──────
        # Returns (is_feasibility_approved, feasibility_details, should_show_activity_details)
        def _resolve_trenchless_flags(
                w_f: float,
                w_t: float
        ):
            """
            For a given trenchless work chainage, find the best design and determine:
            - is_feasibility_approved: True ONLY if design status == 24
            - feasibility_details: populated for ALL design states (submitted, rework, approved)
            - show_activity_details: True ONLY if design is approved (status 24)
            """
            matched = None
            for (d_f, d_t), d_obj in design_by_chainage.items():
                if d_f <= w_f and d_t >= w_t:
                    matched = d_obj
                    break

            if matched is None:
                # No design at all — legacy/orphan record, show as-is but flag correctly
                logger.warning(
                    f"[LIST_SITE_ACTIVITIES] Orphan trenchless work chainage={w_f}-{w_t} — no design found"
                )
                return False, None, True  # show activity_details for legacy records

            is_approved = matched.status_id == 24
            #  feasibility_details always populated regardless of design status
            feas_details = self._build_feasibility_details(matched, is_approved)
            #  activity_details shown ONLY when design is approved
            show_activity = is_approved

            return is_approved, feas_details, show_activity, matched

        # ─── STEP 3a: FALLBACK — No work logs, show profile rows only ────────────
        if not work_logs:
            logger.info(f"[LIST_SITE_ACTIVITIES] STEP 3a: No work logs — profile-only fallback")

            for (d_f, d_t), design in design_by_chainage.items():
                if activity_id and design.id != activity_id:
                    continue
                if not design.activity_details:
                    continue
                if activity_name and activity_slug(
                        design.master_activity.name if design.master_activity else ""
                ) != activity_slug(activity_name):
                    continue
                # Apply date filter to design fallback
                if start_date and design.record_date and design.record_date < start_date:
                    continue
                if end_date and design.record_date and design.record_date > end_date:
                    continue
                # Apply status filter to design fallback
                if status_id and design.status_id not in status_id:
                    continue

                await self._hydrate_response(db, design)

                method = activity_slug(design.activity_details.get("laying_methodology", "trenchless"))
                design.laying_methodology = method

                is_approved = design.status_id == 24
                design.is_feasibility_approved = is_approved
                #  feasibility_details always populated — shows data regardless of status
                design.feasibility_details = self._build_feasibility_details(design, is_approved)
                #  activity_details always null here — no work filled yet
                design.activity_details = None
                #  approved_profiles only when design is approved
                design.approved_profiles = pool if is_approved else []

                logger.info(
                    f"[LIST_SITE_ACTIVITIES] STEP 3a: design id={design.id} "
                    f"status_id={design.status_id} is_approved={is_approved}"
                )
                unified_response.append(ActivityDisplayOut.model_validate(design))

        # ─── STEP 3b: Process work logs + deduplicate trenchless by chainage ──────
        else:
            # chainage_key -> row, for dedup (work wins over profile-only for same chainage)
            chainage_work_map: Dict[tuple, ActivityDisplayOut] = {}
            open_trench_rows: List[ActivityDisplayOut] = []

            for work in work_logs:
                if not work.activity_details:
                    logger.warning(f"[LIST_SITE_ACTIVITIES] Skipping work id={work.id} — empty activity_details")
                    continue

                await self._hydrate_response(db, work)

                method = activity_slug(work.activity_details.get("laying_methodology", "open-trench"))
                work.laying_methodology = method

                logger.info(
                    f"[LIST_SITE_ACTIVITIES] STEP 3b: work id={work.id} "
                    f"activity={work.activity_name} method={method} status_id={work.status_id}"
                )

                # ── Open trench: no feasibility logic, always show ─────────────
                if method != "trenchless":
                    work.is_feasibility_approved = None
                    work.feasibility_details = None
                    work.approved_profiles = []
                    open_trench_rows.append(ActivityDisplayOut.model_validate(work))
                    continue

                # ── Trenchless: resolve feasibility flags ──────────────────────
                w_f = round(float(work.activity_details.get("chainage_from", 0)), 3)
                w_t = round(float(work.activity_details.get("chainage_to", 0)), 3)
                chainage_key = (w_f, w_t)

                result = _resolve_trenchless_flags(w_f, w_t)
                # Handle both 3-tuple (orphan) and 4-tuple (matched) returns
                if len(result) == 4:
                    is_approved, feas_details, show_activity, matched = result
                else:
                    is_approved, feas_details, show_activity = result
                    matched = None

                work.is_feasibility_approved = is_approved
                work.feasibility_details = feas_details
                work.approved_profiles = pool

                if show_activity:
                    #  Design approved — show full activity_details
                    pass  # activity_details already populated by _hydrate_response
                else:
                    #  Design not approved — hide activity_details
                    work.activity_details = None
                    logger.info(
                        f"[LIST_SITE_ACTIVITIES] STEP 3b: work id={work.id} chainage={w_f}-{w_t} "
                        f"— design not approved (status={getattr(matched, 'status_id', 'N/A')}), hiding activity_details"
                    )

                #  DEDUP: work record wins over any profile-only row for same chainage
                chainage_work_map[chainage_key] = ActivityDisplayOut.model_validate(work)

            # ─── STEP 3c: Add profile-only rows for chainages with NO work yet ──
            for (d_f, d_t), design in design_by_chainage.items():
                if activity_id and design.id != activity_id:
                    continue
                chainage_key = (d_f, d_t)
                if chainage_key in chainage_work_map:
                    # Work exists for this chainage — skip profile row
                    continue
                if not design.activity_details:
                    continue
                if activity_name and activity_slug(
                        design.master_activity.name if design.master_activity else ""
                ) != activity_slug(activity_name):
                    continue
                if start_date and design.record_date and design.record_date < start_date:
                    continue
                if end_date and design.record_date and design.record_date > end_date:
                    continue
                if status_id and design.status_id not in status_id:
                    continue

                await self._hydrate_response(db, design)

                method = activity_slug(design.activity_details.get("laying_methodology", "trenchless"))
                design.laying_methodology = method

                is_approved = design.status_id == 24
                design.is_feasibility_approved = is_approved
                design.feasibility_details = self._build_feasibility_details(design, is_approved)
                design.activity_details = None
                design.approved_profiles = pool if is_approved else []

                logger.info(
                    f"[LIST_SITE_ACTIVITIES] STEP 3c: profile-only row id={design.id} "
                    f"chainage={d_f}-{d_t} status_id={design.status_id}"
                )
                chainage_work_map[chainage_key] = ActivityDisplayOut.model_validate(design)

            unified_response = open_trench_rows + list(chainage_work_map.values())

        # ─── STEP 4: Sort ─────────────────────────────────────────────────────────
        from datetime import datetime as dt
        is_desc = str(order).upper().endswith("DESC") if order else True
        f_sort = str(sort_by).lower().strip().replace(" ", "_").replace("%20", "_")

        def _sort_key(x):
            if f_sort in ("updated_date", "last_updated_by", "updated_by", "last_updated"):
                val = x.updated_date
                if val:
                    return val.replace(tzinfo=None) if hasattr(val, "replace") else val
                return dt.min
            val = x.record_date
            return val if val else date.min

        unified_response.sort(key=_sort_key, reverse=is_desc)
        logger.info(f"[LIST_SITE_ACTIVITIES] STEP 4: sorted count={len(unified_response)}")

        if activity_id:
            return unified_response

        # ─── STEP 5: Filter counts (ignore-self cascading) ───────────────────────
        from app.modules.status.models import Status
        from sqlalchemy import or_

        base_filter_query = (
            select(self.model.id)
            .where(self.model.site_id == site_id, self.model.is_deleted == 0)
        )
        if search_name:
            search_val = f"%{search_name}%"
            base_filter_query = base_filter_query.where(
                self.model.activity_details['laying_methodology'].astext.ilike(search_val)
            )
        if start_date:
            base_filter_query = base_filter_query.where(self.model.record_date >= start_date)
        if end_date:
            base_filter_query = base_filter_query.where(self.model.record_date <= end_date)
        if laying_methodology:
            m_slug = activity_slug(laying_methodology)
            base_filter_query = base_filter_query.where(
                func.replace(
                    func.lower(self.model.activity_details['laying_methodology'].astext),
                    " ", "-"
                ).like(f"%{m_slug}%")
            )

        # Status counts — ignore status_id filter, ignore created_by filter
        q_status = base_filter_query
        if activity_name:
            q_status = q_status.join(MasterActivity).where(MasterActivity.name.ilike(activity_name))
        if created_by_ids:
            q_status = q_status.where(self.model.created_by.in_(created_by_ids))
        status_subq = q_status.subquery()
        status_counts = (await db.execute(
            select(Status.id, Status.status_name, func.count())
            .select_from(status_subq)
            .join(self.model, self.model.id == getattr(status_subq.c, "id"))
            .join(Status, Status.id == self.model.status_id)
            .group_by(Status.id, Status.status_name)
        )).all()

        # User/creator counts — ignore created_by filter, ignore status filter
        q_user = base_filter_query
        if activity_name:
            q_user = q_user.join(MasterActivity).where(MasterActivity.name.ilike(activity_name))
        if status_id:
            q_user = q_user.where(self.model.status_id.in_(status_id))
        user_subq = q_user.subquery()
        user_counts = (await db.execute(
            select(User.id, User.email, User.full_name, User.role, func.count())
            .select_from(user_subq)
            .join(self.model, self.model.id == getattr(user_subq.c, "id"))
            .join(User, User.id == self.model.created_by)
            .group_by(User.id, User.email, User.full_name, User.role)
        )).all()

        # Activity name counts — ignore activity_name filter
        q_act = base_filter_query
        if status_id:
            q_act = q_act.where(self.model.status_id.in_(status_id))
        if created_by_ids:
            q_act = q_act.where(self.model.created_by.in_(created_by_ids))
        act_subq = q_act.subquery()
        act_counts = (await db.execute(
            select(MasterActivity.name, func.count())
            .select_from(act_subq)
            .join(self.model, self.model.id == getattr(act_subq.c, "id"))
            .join(MasterActivity, MasterActivity.id == self.model.master_activity_id)
            .group_by(MasterActivity.name)
        )).all()

        status_opts = [{"id": r[0], "status_name": r[1], "count": r[2]} for r in status_counts]
        user_opts = [
            {
                "id": r[0], "email": r[1], "full_name": r[2],
                "role": getattr(r[3], "value", str(r[3])),
                "count": r[4], "unique_id": None
            }
            for r in user_counts
        ]
        act_opts = [{"value": r[0], "count": r[1]} for r in act_counts]

        # ─── STEP 6: Paginate and return ─────────────────────────────────────────
        total_count = len(unified_response)
        paginated_items = unified_response[(page - 1) * size: page * size]

        from app.core.pagination import create_paginated_response
        from .schemas import SiteActivityPaginatedResponse, SiteActivityFilters
        from app.modules.common.base_schemas import StatusFilterCategory, ActivityTypeFilterCategory, UserFilterCategory

        logger.info(
            f"[LIST_SITE_ACTIVITIES] END: total={total_count} page={page} size={size} "
            f"returned={len(paginated_items)}"
        )

        return SiteActivityPaginatedResponse(
            items=paginated_items,
            pagination=create_paginated_response(paginated_items, total_count, page, size).pagination,
            filters=SiteActivityFilters(
                activity_status=StatusFilterCategory(
                    selected=status_id or [],
                    options=status_opts
                ),
                activity=ActivityTypeFilterCategory(
                    selected=[activity_name] if activity_name else [],
                    options=act_opts
                ),
                created_by=UserFilterCategory(
                    selected=created_by_ids or [],
                    options=user_opts
                )
            )
        )
    async def delete_activity_log(self, db: AsyncSession, pk_id: int, actor: User):
        """Soft deletes a draft activity."""
        obj = await self.get(db, pk_id=pk_id)
        if not obj:
            raise HTTPException(404, "Activity not found.")
        if obj.status_id != 3:
            raise HTTPException(403, "Only drafts can be deleted.")
        if obj.created_by != actor.id and actor.role not in (UserRole.CONTRACTOR,):
            raise HTTPException(403, "Not authorized.")
        obj.is_deleted = 1
        obj.updated_by = actor.id
        await db.commit()
        return True


    async def get_eligible_activities(self, db: AsyncSession, site_id: int) -> List[schemas.EligibleActivityOut]:
        """Fetches Trenching and Stringing activities with chainage details for equipment mapping."""
        from app.modules.status.models import Status
        
        query = select(SiteActivity).options(joinedload(SiteActivity.master_activity)).where(
            SiteActivity.site_id == site_id,
            SiteActivity.is_deleted == 0
        ).join(MasterActivity).where(
            func.lower(MasterActivity.name).in_(["trenching", "stringing"])
        ).join(Status).where(
            func.lower(Status.status_name).in_(["completed", "approved"])
        )
        
        result = await db.execute(query)
        logs = result.scalars().all()
        
        out = []
        for log in logs:
            details = log.activity_details or {}
            methodology = details.get("laying_methodology")
            activity_name = log.master_activity.name
            
            is_valid_trenching = activity_name.lower() == "trenching" and methodology == "open-trench"
            is_valid_stringing = activity_name.lower() == "stringing" and methodology == "trenchless"
            
            if (is_valid_trenching or is_valid_stringing) and "chainage_from" in details and "chainage_to" in details:
                out.append(schemas.EligibleActivityOut(
                    id=log.id,
                    activity_name=activity_name,
                    chainage_from=details.get("chainage_from"),
                    chainage_to=details.get("chainage_to"),
                    laying_methodology=methodology,
                    record_date=log.record_date,
                    diameter_inch=details.get("diameter_inch") or 0.0
                ))
        return out

    async def update_equipment_location_coordinates(
        self,
        db: AsyncSession,
        *,
        pk_id: int,
        equipment_id: str,
        payload: schemas.LocationCoordinatesUpdateRequest,
        actor_id: int
    ) -> SiteActivity:
        from app.modules.utils.equipment_logic import capture_equipment_coordinates
        
        try:
            activity = await self.get_by_id(db, pk_id)
            if not activity:
                raise HTTPException(404, "Activity not found")
                
            updated = await capture_equipment_coordinates(
                db, 
                activity, 
                equipment_id, 
                payload.location_coordinates.model_dump(),
                payload.remarks
            )
            
            if not updated:
                raise HTTPException(404, "Equipment not found")
                
            activity.updated_by = actor_id
            
            from sqlalchemy import update
            stmt = (
                update(SiteActivity)
                .where(SiteActivity.id == pk_id)
                .values(
                    activity_details=activity.activity_details,
                    updated_by=actor_id
                )
            )
            await db.execute(stmt)
            await db.commit()
            
            return await self.get_by_id(db, activity.id)
        except HTTPException:
            raise
        except Exception as e:
            logger.exception(f"Error updating equipment location coordinates: {str(e)}")
            await db.rollback()
            raise HTTPException(500, f"Failed to update equipment location coordinates: {str(e)}")

    async def supervisor_submit_equipment(self, db: AsyncSession, pk_id: int, 
                                            payload: schemas.EquipmentBatchStatusUpdate, actor_id: int) -> SiteActivity:
        """
        Unified supervisor equipment submission endpoint.
        Auto-determines target status based on current equipment status:
          - Captured → Submitted to TPI
          - Sent for rework → Rework submitted
        """
        from app.modules.utils.equipment_logic import get_status_id_by_name, are_all_equipment_captured
        
        activity = await self.get_by_id(db, pk_id)
        if not activity:
            raise HTTPException(404, "Activity not found")

        # Resolve status IDs
        captured_status_id = await get_status_id_by_name(db, "Captured")
        submitted_to_tpi_status_id = await get_status_id_by_name(db, "Submitted to TPI")
        sent_for_rework_status_id = await get_status_id_by_name(db, "Sent for rework")
        rework_submitted_status_id = await get_status_id_by_name(db, "Rework submitted")

        details = dict(activity.activity_details) if activity.activity_details else {}
        equipment_list = details.get("equipments", [])

        updated_any = False
        equipment_id_set = {str(x) for x in payload.equipment_ids}

        for equipment in equipment_list:
            eid = str(equipment.get("id"))
            if eid not in equipment_id_set:
                continue
            
            current_status = equipment.get("status_id")
            
            if current_status == captured_status_id:
                # Captured → Submitted to TPI
                equipment["status_id"] = submitted_to_tpi_status_id
                updated_any = True
            elif current_status == sent_for_rework_status_id:
                # Sent for rework → Rework submitted
                equipment["status_id"] = rework_submitted_status_id
                if "tpi_remarks" in equipment:
                    del equipment["tpi_remarks"]
                updated_any = True
        
        if not updated_any:
            raise HTTPException(
                400, 
                "No eligible equipment found. Equipment must be in 'Captured' or 'Sent for rework' status."
            )
        
        details["equipments"] = equipment_list

        # Server-side validation for mark_as_completed_by_supervisor
        if payload.mark_as_completed_by_supervisor:
            all_captured = are_all_equipment_captured(activity, captured_status_id)
            if not all_captured:
                raise HTTPException(
                    400, 
                    "Cannot mark as completed: Not all equipment has been captured with coordinates."
                )
            details["mark_as_completed_by_supervisor"] = True
            activity.status_id = submitted_to_tpi_status_id
        else:
            in_progress_status_id = await get_status_id_by_name(db, "In progress")
            activity.status_id = in_progress_status_id
        
        activity.activity_details = details
        
        stmt = (
            update(SiteActivity)
            .where(SiteActivity.id == pk_id)
            .values(
                status_id=activity.status_id,
                activity_details=activity.activity_details,
                updated_by=actor_id
            )
        )
        await db.execute(stmt)
        await db.commit()
        return await self.get_by_id(db, activity.id)

    async def tpi_equipment_status_update(self, db: AsyncSession, pk_id: int, 
                                      payload: schemas.TPIEquipmentStatusUpdate, actor_id: int) -> SiteActivity:
        """
        TPI approval/rework for individual equipment items.
        action='approve' → status = Approved
        action='rework' → status = Sent for rework
        """
        from app.modules.utils.equipment_logic import update_equipment_batch_status, get_status_id_by_name, are_all_equipment_approved
        
        activity = await self.get_by_id(db, pk_id)
        if not activity:
            raise HTTPException(404, "Activity not found")
            
        target_status = "Approved" if payload.action == "approve" else "Sent for rework"
        updated = await update_equipment_batch_status(
            db, activity, payload.equipment_ids, target_status, payload.remarks
        )
        
        if not updated:
            raise HTTPException(404, "No equipment found to update")
            
        approved_status_id = await get_status_id_by_name(db, "Approved")
        all_approved = are_all_equipment_approved(activity, approved_status_id)
        
        final_activity_status_id = activity.status_id
        details_dict = dict(activity.activity_details)
        
        # Server-side validation for mark_as_completed_by_tpi
        if payload.mark_as_completed_by_tpi:
            if not all_approved:
                raise HTTPException(
                    400, 
                    "Cannot mark as completed: Not all equipment has been approved by TPI."
                )
            completed_status_id = await get_status_id_by_name(db, "Completed")
            final_activity_status_id = completed_status_id
            details_dict["mark_as_completed_by_tpi"] = True
        else:
            in_progress_status_id = await get_status_id_by_name(db, "In progress")
            final_activity_status_id = in_progress_status_id
            
            # If TPI sends anything for rework, revoke the supervisor's completion flag
            # so the supervisor has to fix and re-submit it
            if payload.action == "rework":
                details_dict["mark_as_completed_by_supervisor"] = False
                
        activity.status_id = final_activity_status_id
        activity.activity_details = details_dict
        
        stmt = (
            update(SiteActivity)
            .where(SiteActivity.id == pk_id)
            .values(
                status_id=final_activity_status_id,
                activity_details=activity.activity_details,
                updated_by=actor_id
            )
        )
        await db.execute(stmt)
        await db.commit()
        return await self.get_by_id(db, activity.id)

service = ActivityService(SiteActivity)
