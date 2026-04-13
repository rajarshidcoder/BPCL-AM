from __future__ import annotations

import logging
from copy import deepcopy
import re
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any, List, Optional

from fastapi import HTTPException
from sqlalchemy import select, func, delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.core.enums import UserRole, SubEquipmentType
from app.modules.activities.models import SiteActivity, MasterActivity
from app.modules.comments.schemas import CommentCreate
from app.modules.comments.service import service as comment_service
from app.modules.common.comment_helper import populate_comment_fields
from app.modules.common.base_service import BaseService
from app.modules.common.site_auth import (
    assert_site_access,
    assert_project_activity_write_allowed,
)
from app.modules.documents.models import Document
from app.modules.documents.schemas import DocumentOut
from app.modules.documents.service import service as document_service
from app.modules.documents.file_handler import (
    get_file_type,
    extract_document_ids_from_urls,
    load_documents_batch,
    build_attachment_documents,
    ensure_documents_exist,
)
from app.modules.equipments.image_documents import (
    populate_equipment_documents,
    popul_multiple_equipment_documents,
)
from app.modules.notifications.orchestrator import (
    NotificationOrchestrator,
    normalize_mobile_for_sms,
)
from app.modules.projects.models import Project
from app.modules.reviews.validators import assert_rework_resubmission_valid
from app.modules.sites.models import Site
from app.modules.status.service import status_service

from .models import Equipment, SubEquipment
from .schemas import (
    EquipmentUpdate,
    EquipmentActivityCreate,
    EquipmentActivityUpdate,
    EquipmentActivityOut,
    GeoLocation,
    StreamEquipment,
    ConstSubEquipment,
)
from .validators import (
    validate_site_exists,
    validate_project_exists,
    validate_record_date,
    validate_drs_capacity,
    validate_geo_location,
    validate_common_equipment_attachments,
    validate_activity_attachment_file_rules,
    validate_equipment_activity_payload,
    validate_sub_equipment_id_for_edit,
    validate_sub_equipment_number_format,
)

logger = logging.getLogger(__name__)

REWORK_STATUS_ID = 6
REWORK_SUBMITTED_STATUS_ID = 7
LOCKED_STATUSES = {9, 10}
UNDER_REVIEW_STATUSES = {5, 7}
_TYPE_ORDER = {
    "Meter": 1,
    "Regulator": 2,
    "Gauge": 3,
}

_PROTECTED_UPDATE = frozenset({
    "id",
    "sub_equipment_number",
    "media_keys",
    "calibration_report_keys",
    "calibration_refiling_report_keys",
    "hydrotesting_report_keys",
})

_PROTECTED_INSERT = frozenset({"id", "sub_equipment_number", "media_keys"})


class EquipmentService(BaseService[Equipment, Any, EquipmentUpdate]):
    """Equipment lifecycle management with sub-equipment tracking."""

    def _apply_eager_loading(self, query):
        """Eagerly load relationships to prevent N+1 queries."""
        return query.options(
            joinedload(self.model.status),
            joinedload(self.model.site).options(
                joinedload(Site.geo_area), joinedload(Site.project)
            ),
            selectinload(self.model.sub_equipments),
        )

    @staticmethod
    def _assert_project_in_progress(project: Project) -> None:
        """Ensure project is editable for rework flows."""
        status_name = (
            project.status.status_name.lower().strip()
            if project and project.status and project.status.status_name
            else ""
        )
        if status_name != "in progress":
            raise HTTPException(
                400,
                "Project must be in 'In Progress' status to edit or submit rework.",
            )

    async def _get_equipment_activity_history(
        self, db: AsyncSession, *, site_activity_id: int
    ) -> list:
        """Load unified remark history for equipment SiteActivity records."""
        # holder = SimpleNamespace(comments=None, last_remark=None, remarks=None, tm_remark=None)
        # await populate_comment_fields(
        #     db,
        #     holder,
        #     owner_type="equipment_activity",
        #     owner_id=site_activity_id,
        # )
        # history = holder.comments or []
        # if history:
        #     return history
        # Backward-compatibility fallback for old owner_type usage.
        holder = SimpleNamespace(comments=None, last_remark=None, remarks=None, tm_remark=None)
        await populate_comment_fields(
            db,
            holder,
            owner_type="activity_log",
            owner_id=site_activity_id,
        )
        return holder.comments or []
    
    @staticmethod
    def _extract_media_keys(media_keys) -> list[str]:
        """Extract file keys from various storage formats."""
        if not media_keys:
            return []
        if isinstance(media_keys, list):
            return [k for k in media_keys if k]
        if isinstance(media_keys, dict):
            keys = []
            for v in media_keys.values():
                if isinstance(v, list):
                    keys.extend(k for k in v if k)
                elif v:
                    keys.append(v)
            return keys
        if isinstance(media_keys, str):
            return [media_keys]
        return []

    _SUB_EQ_DOC_COLUMNS: list[tuple[str, str]] = [
        ("calibration_report_keys", "calibration_report_documents"),
        ("calibration_refiling_report_keys", "calibration_refiling_report_documents"),
        ("hydrotesting_report_keys", "hydrotesting_report_documents"),
    ]

    async def _load_documents_for_sub_equipments(
        self, db: AsyncSession, equipment: Equipment
    ) -> None:
        """Hydrate document objects for all file-key columns on every sub-equipment."""
        try:
            # Gather every file-key referenced by any column across all subs
            all_keys: set[str] = set()
            for sub in equipment.sub_equipments:
                all_keys.update(self._extract_media_keys(sub.media_keys))
                for col, _ in self._SUB_EQ_DOC_COLUMNS:
                    val = getattr(sub, col, None)
                    if isinstance(val, list):
                        all_keys.update(k for k in val if k)
                    elif isinstance(val, str) and val:
                        all_keys.add(val)

            doc_map: dict = {}
            if all_keys:
                doc_res = await db.execute(
                    select(Document).where(
                        Document.file_key.in_(all_keys),
                        Document.is_deleted == 0,
                    )
                )
                doc_map = {
                    d.file_key: DocumentOut.model_validate(d)
                    for d in doc_res.scalars().all()
                }

            # Sort sub-equipments by type
            equipment.sub_equipments[:] = sorted(
                equipment.sub_equipments,
                key=lambda x: _TYPE_ORDER.get(x.sub_equipment_type, 99),
            )

            for sub in equipment.sub_equipments:
                mk = sub.media_keys
                if isinstance(mk, dict):
                    sub.media_documents = {
                        cat: [
                            doc_map[k]
                            for k in (
                                keys if isinstance(keys, list) else [keys]
                            )
                            if k in doc_map
                        ]
                        for cat, keys in mk.items()
                    }
                elif isinstance(mk, (list, str)):
                    flat = self._extract_media_keys(mk)
                    sub.media_documents = {
                        "files": [doc_map[k] for k in flat if k in doc_map]
                    }
                else:
                    sub.media_documents = {}

                for col, attr in self._SUB_EQ_DOC_COLUMNS:
                    raw = getattr(sub, col, None) or []
                    if isinstance(raw, str):
                        raw = [raw]
                    setattr(sub, attr, [doc_map[k] for k in raw if k in doc_map])

        except Exception as e:
            logger.error(
                f"Failed to load sub-equipment documents: {str(e)}", exc_info=True
            )
            for sub in equipment.sub_equipments:
                sub.media_documents = {}
                for _, attr in self._SUB_EQ_DOC_COLUMNS:
                    setattr(sub, attr, [])

    # LEGACY TABLE-BASED FLOW (Equipment/SubEquipment tables). Kept for reference.
    async def get_by_site_id(
        self, db: AsyncSession, *, site_id: int
    ) -> Optional[Equipment]:
        """Get unique active (non-deleted) equipment record for a site."""
        try:
            query = self._apply_eager_loading(select(self.model)).where(
                self.model.site_id == site_id,
                self.model.is_deleted == 0,
            )
            result = await db.execute(query)
            obj = result.unique().scalars().first()
            if obj:
                obj.sub_equipments[:] = [
                    s for s in obj.sub_equipments if s.is_deleted == 0
                ]
            return obj
        except Exception as e:
            logger.exception(f"FATAL GET BY SITE ID ERROR | site_id={site_id}")
            raise HTTPException(
                500, "Something went wrong while fetching the equipment. Please try again."
            )

    # LEGACY TABLE-BASED FLOW (Equipment/SubEquipment tables). Kept for reference.
    async def get_by_site_and_date(
        self, db: AsyncSession, *, site_id: int, activity_date: date
    ) -> Optional[Equipment]:
        """Get equipment record for a site and date."""
        try:
            query = self._apply_eager_loading(select(self.model)).where(
                self.model.site_id == site_id,
                self.model.activity_date == activity_date,
                self.model.is_deleted == 0,
            )
            result = await db.execute(query)
            obj = result.unique().scalars().first()
            if obj:
                obj.sub_equipments[:] = [
                    s for s in obj.sub_equipments if s.is_deleted == 0
                ]
            return obj
        except Exception as e:
            logger.exception(
                f"FATAL GET BY SITE AND DATE ERROR |"
                f" site_id={site_id} | activity_date={activity_date}"
            )
            raise HTTPException(
                500, "Something went wrong while fetching the equipment. Please try again."
            )

    # LEGACY TABLE-BASED FLOW (Equipment/SubEquipment tables). Kept for reference.
    async def get_with_history(
        self, db: AsyncSession, pk_id: int
    ) -> Optional[Equipment]:
        """Fetch record with comment history and contractor remarks."""
        try:
            query = self._apply_eager_loading(select(self.model)).where(
                self.model.id == pk_id,
                self.model.is_deleted == 0,
            )
            result = await db.execute(query)
            obj = result.unique().scalar_one_or_none()

            if obj:
                obj.sub_equipments[:] = [
                    s for s in obj.sub_equipments if s.is_deleted == 0
                ]
                await populate_comment_fields(
                    db,
                    obj,
                    owner_type="equipment",
                    owner_id=obj.id,
                )
                history = obj.comments or []
                obj.remarks = next(
                    (
                        c.text
                        for c in reversed(history)
                        if c.creator and c.creator.role == UserRole.SUPERVISOR
                    ),
                    None,
                )
                await self._load_documents_for_sub_equipments(db, obj)
            return obj
        except Exception as e:
            logger.exception(f"FATAL GET WITH HISTORY ERROR | pk_id={pk_id}")
            raise HTTPException(
                500, "Something went wrong while fetching the equipment. Please try again."
            )

    # LEGACY TABLE-BASED FLOW (Equipment/SubEquipment tables). Kept for reference.
    async def create_or_update_equipment(
        self, db: AsyncSession, *, site_id: int, obj_in: EquipmentUpdate, actor_id: int
    ) -> Equipment:
        """Create or update equipment record with sub-equipment management."""
        logger.info(f"--- ATOMIC EQUIPMENT: Site {site_id} | actor={actor_id} ---")

        try:
            # Step 1 — Fetch site + project
            site_query = select(Site).options(
                joinedload(Site.project), joinedload(Site.geo_area)
            ).where(Site.id == site_id)
            site_res = await db.execute(site_query)
            site_obj = site_res.scalar_one_or_none()
            if not site_obj:
                raise HTTPException(404, "Site not found.")

            project = site_obj.project
            if not project:
                raise HTTPException(404, "Project not found for this site.")

            # Step 1b — Authorization check
            await assert_site_access(
                db, actor_id=actor_id, site_id=site_id, project=project
            )

            # Step 2 — Workflow and timeline validation
            if not obj_in.activity_date:
                raise HTTPException(400, "Activity date is required.")

            assert_project_activity_write_allowed(
                project=project,
                is_final_submit=obj_in.is_final_submit,
                activity_date=obj_in.activity_date,
            )

            # Step 3 — Lookup existing equipment record
            db_obj = await self.get_by_site_and_date(
                db, site_id=site_id, activity_date=obj_in.activity_date
            )
            parent_seq = ""

            if not db_obj:
                logger.info(
                    f"Step 3: Creating new equipment for site {site_id} "
                    f"on {obj_in.activity_date}."
                )
                ga_code = site_obj.geo_area.ga_area_code
                count_query = select(func.count(Equipment.id)).join(Site).where(
                    Site.geo_area_id == site_obj.geo_area_id
                )
                ga_count = await db.scalar(count_query)
                parent_seq = str(ga_count + 1).zfill(3)
                generated_parent_id = f"{ga_code}-DRS-{parent_seq}"
                db_obj = Equipment(
                    site_id=site_id,
                    equipment_number=generated_parent_id,
                    status_id=3,
                    created_by=actor_id,
                    is_deleted=0,
                )
                db.add(db_obj)
                await db.flush()

            elif db_obj.is_deleted == 1:
                logger.info(f"Step 3: Reactivating soft-deleted equipment ID {db_obj.id}.")
                db_obj.is_deleted = 0
                parent_seq = db_obj.equipment_number.split("-")[-1]

            else:
                logger.info(
                    f"Step 3: Updating existing equipment ID {db_obj.id} "
                    f"status={db_obj.status_id}."
                )
                if db_obj.status_id in [9, 10]:
                    raise HTTPException(
                        400, "This record has already been approved and cannot be edited."
                    )
                if db_obj.status_id in [5, 7] and obj_in.is_final_submit:
                    raise HTTPException(
                        400,
                        "Record is under review. Please wait for TPI to send it back before resubmitting.",
                    )
                if db_obj.status_id in [5, 7] and not obj_in.is_final_submit:
                    raise HTTPException(
                        400,
                        "Record is currently under review and cannot be moved back to draft.",
                    )
                if db_obj.status_id == 6 and obj_in.is_final_submit and not (obj_in.remarks and obj_in.remarks.strip()):
                    raise HTTPException(
                        400,
                        "Please enter remarks for rework before submitting.",
                    )
                parent_seq = db_obj.equipment_number.split("-")[-1]

            # Step 4 — Capture plain scalars BEFORE any mutation
            equipment_pk_id = int(db_obj.id)
            old_status_id = int(db_obj.status_id)

            # Step 4b — Guard against no-op rework resubmissions
            update_data_for_check = {
                "activity_date": obj_in.activity_date,
                "drs_capacity_scmh": obj_in.drs_capacity_scmh,
                "is_meter_available": obj_in.is_meter_available,
                "latitude": obj_in.latitude,
                "longitude": obj_in.longitude,
            }
            await assert_rework_resubmission_valid(
                db,
                old_status_id=old_status_id,
                is_final_submit=obj_in.is_final_submit,
                obj_in_remarks=obj_in.remarks,
                db_obj=db_obj,
                update_data=update_data_for_check,
                owner_type="equipment",
                owner_id=equipment_pk_id,
            )

            # Step 5 — Map parent fields + flush
            db_obj.activity_date = obj_in.activity_date
            db_obj.drs_capacity_scmh = obj_in.drs_capacity_scmh
            db_obj.is_meter_available = obj_in.is_meter_available
            db_obj.latitude = obj_in.latitude
            db_obj.longitude = obj_in.longitude
            db_obj.updated_by = actor_id
            if obj_in.is_final_submit:
                new_status_id = 7 if old_status_id == 6 else 5
            else:
                # In rework state, draft saves keep the record in rework until resubmission.
                new_status_id = 6 if old_status_id == 6 else 3
            db_obj.status_id = new_status_id

            await db.flush()
            logger.info(
                f"Step 5: Parent flushed. equipment_id={equipment_pk_id} "
                f"new_status={new_status_id}"
            )

            # Step 6 — Fetch active subs, build id map + number map
            existing_res = await db.execute(
                select(SubEquipment).where(
                    SubEquipment.equipment_id == equipment_pk_id,
                    SubEquipment.is_deleted == 0,
                )
            )
            existing_subs = existing_res.scalars().all()
            existing_by_id = {s.id: s for s in existing_subs}

            # number map — first-wins
            existing_by_number: dict[str, SubEquipment] = {}
            for s in existing_subs:
                if s.sub_equipment_number not in existing_by_number:
                    existing_by_number[s.sub_equipment_number] = s

            # incoming ids — source of truth for stale detection
            incoming_ids = {sub.id for sub in obj_in.sub_equipments if sub.id}

            logger.info(
                f"Step 6: incoming_ids={incoming_ids} | "
                f"existing_ids={set(existing_by_id.keys())}"
            )

            # Step 7 — Draft/rework-save only: stale sub-equipment deletion + document cleanup
            stale_sub_ids: list[int] = []
            allow_destructive_sub_changes = not obj_in.is_final_submit
            if allow_destructive_sub_changes:
                for existing_sub in existing_subs:
                    if existing_sub.id not in incoming_ids:
                        stale_id = int(existing_sub.id)
                        logger.info(
                            f"Step 7: Hard deleting stale sub ID {stale_id} "
                            f"({existing_sub.sub_equipment_number})"
                        )
                        await db.delete(existing_sub)
                        stale_sub_ids.append(stale_id)

            # Step 8 — Update existing OR insert new
            for sub_in in obj_in.sub_equipments:
                type_str = (
                    sub_in.sub_equipment_type.value
                    if hasattr(sub_in.sub_equipment_type, "value")
                    else sub_in.sub_equipment_type
                )

                db_sub = None
                if sub_in.id and sub_in.id in existing_by_id:
                    db_sub = existing_by_id[sub_in.id]
                    logger.info(
                        f"Step 8: Updating sub id={sub_in.id} "
                        f"({db_sub.sub_equipment_number})"
                    )
                elif (
                    sub_in.sub_equipment_number
                    and sub_in.sub_equipment_number in existing_by_number
                ):
                    db_sub = existing_by_number[sub_in.sub_equipment_number]
                    logger.info(
                        f"Step 8: Matched by number "
                        f"'{sub_in.sub_equipment_number}' id={db_sub.id}"
                    )

                if db_sub:
                    # UPDATE — never touch protected fields
                    sub_data = sub_in.model_dump(
                        exclude=_PROTECTED_UPDATE, exclude_unset=True
                    )
                    for field, value in sub_data.items():
                        setattr(db_sub, field, value)
                    db_sub.is_deleted = 0
                    db_sub.is_active = 1
                    db_sub.updated_by = actor_id
                else:
                    # INSERT — frontend's number goes in as-is
                    sub_data = sub_in.model_dump(exclude=_PROTECTED_INSERT)
                    new_sub = SubEquipment(
                        **sub_data,
                        equipment_id=equipment_pk_id,
                        sub_equipment_number=sub_in.sub_equipment_number,
                        created_by=actor_id,
                        is_active=1,
                        is_deleted=0,
                    )
                    db.add(new_sub)
                    logger.info(
                        f"Step 8: Inserted new sub "
                        f"({sub_in.sub_equipment_number}) type={type_str}"
                    )

            # Step 9 — Remarks
            if obj_in.remarks:
                history = await comment_service.get_for_owner(
                    db, owner_type="equipment", owner_id=equipment_pk_id
                )
                create_new = True
                if history:
                    last = history[-1]
                    if last.created_by == actor_id:
                        last.text = obj_in.remarks
                        last.updated_by = actor_id
                        create_new = False
                    elif last.text == obj_in.remarks:
                        create_new = False
                if create_new:
                    await comment_service.create(
                        db,
                        actor_id=actor_id,
                        obj_in=CommentCreate(
                            text=obj_in.remarks,
                            owner_type="equipment",
                            owner_id=equipment_pk_id,
                        ),
                    )

            # Step 10 — Commit everything
            await db.commit()
            logger.info(
                f"Step 10: Committed equipment ID {equipment_pk_id} | "
                f"new_status={new_status_id}"
            )

            # Step 11 — Post-commit blob cleanup for stale subs (best-effort, non-fatal)
            if stale_sub_ids:
                logger.info(f"Step 12: Blob cleanup for stale sub ids: {stale_sub_ids}")
                try:
                    await db.rollback()
                    doc_res = await db.execute(
                        select(Document).where(
                            Document.owner_type == "sub_equipment",
                            Document.owner_id.in_(stale_sub_ids),
                            Document.is_deleted == 0,
                        )
                    )
                    doc_keys = [doc.file_key for doc in doc_res.scalars().all()]

                    for doc_key in doc_keys:
                        try:
                            await document_service.hard_delete(db, doc_key)
                            logger.info(f"Step 12: Deleted blob + doc: {doc_key}")
                        except Exception as e:
                            logger.warning(
                                f"Step 12: Blob cleanup failed for {doc_key} "
                                f"(non-fatal): {e}"
                            )
                            await db.rollback()

                    if doc_keys:
                        await db.commit()
                        logger.info(
                            f"Step 12: Cleanup committed for {len(doc_keys)} files"
                        )

                except Exception as e:
                    logger.error(
                        f"Step 12: Cleanup error (non-fatal): {e}", exc_info=True
                    )
                    await db.rollback()

            # Step 13 — Notifications (non-fatal)
            try:
                await self._send_status_notification(
                    db, equipment_pk_id, old_status_id, new_status_id, site_obj, actor_id
                )
            except Exception as e:
                logger.error(
                    f"Step 13: Notification failed for equipment {equipment_pk_id}: {e}",
                    exc_info=True,
                )

            # Step 14 — Re-fetch fresh from DB and return
            logger.info(f"Step 14: Re-fetching equipment ID {equipment_pk_id} for response")
            return await self.get_with_history(db, pk_id=equipment_pk_id)

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            logger.exception(
                f"FATAL EQUIPMENT ERROR | site_id={site_id} | actor_id={actor_id}"
            )
            await db.rollback()
            raise HTTPException(
                500,
                "Something went wrong while saving the equipment. Please try again or contact support.",
            )

    # LEGACY TABLE-BASED FLOW (Equipment/SubEquipment tables). Kept for reference.
    async def delete_sub_equipment(
        self, db: AsyncSession, *, sub_id: int, actor_id: int
    ) -> None:
        """Hard-delete a single sub-equipment and all its documents."""
        try:
            sub = await db.get(SubEquipment, sub_id)
            if not sub:
                raise HTTPException(404, "Sub-equipment not found.")

            parent = await db.get(Equipment, sub.equipment_id)
            if not parent or parent.is_deleted:
                raise HTTPException(404, "Parent equipment not found.")
            if parent.status_id != 3:
                raise HTTPException(
                    400,
                    "Sub-equipment can only be deleted while the equipment is in Draft status.",
                )

            doc_res = await db.execute(
                select(Document).where(
                    Document.owner_type == "sub_equipment",
                    Document.owner_id == sub_id,
                )
            )
            doc_keys = [doc.file_key for doc in doc_res.scalars().all()]

            await db.execute(delete(SubEquipment).where(SubEquipment.id == sub_id))
            await db.commit()
            logger.info(f"Sub-equipment {sub_id} hard deleted from DB")

            for doc_key in doc_keys:
                try:
                    await document_service.hard_delete(db, doc_key)
                    logger.info(f"Deleted blob and document record: {doc_key}")
                except Exception as e:
                    logger.warning(
                        f"Could not delete document {doc_key} for sub {sub_id}: {e}"
                    )

            if doc_keys:
                await db.commit()

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            logger.exception(f"FATAL DELETE SUB ERROR | sub_id={sub_id} | actor_id={actor_id}")
            await db.rollback()
            raise HTTPException(
                500, "Something went wrong while deleting the sub-equipment. Please try again."
            )

    # LEGACY TABLE-BASED FLOW (Equipment/SubEquipment tables). Kept for reference.
    async def list_records(
        self,
        db: AsyncSession,
        *,
        site_id: Optional[int] = None,
        activity_date: Optional[date] = None,
        skip: int = 0,
        limit: int = 100,
    ) -> List[Equipment]:
        """List equipment records with last remark summary."""
        try:
            query = self._apply_eager_loading(select(self.model)).where(
                self.model.is_deleted == 0
            )

            if site_id:
                query = query.where(self.model.site_id == site_id)
            if activity_date:
                query = query.where(self.model.activity_date == activity_date)

            result = await db.execute(
                query.order_by(self.model.activity_date.desc())
                .offset(skip)
                .limit(limit)
            )
            records = result.unique().scalars().all()

            for r in records:
                r.sub_equipments[:] = [
                    s for s in r.sub_equipments if s.is_deleted == 0
                ]
                await populate_comment_fields(
                    db,
                    r,
                    owner_type="equipment",
                    owner_id=r.id,
                )
                history = r.comments or []
                r.remarks = next(
                    (
                        c.text
                        for c in reversed(history)
                        if c.creator and c.creator.role == UserRole.SUPERVISOR
                    ),
                    None,
                )
                await self._load_documents_for_sub_equipments(db, r)

            return records
        except HTTPException:
            raise
        except Exception as e:
            logger.exception(
                f"FATAL LIST RECORDS ERROR | site_id={site_id} | activity_date={activity_date}"
            )
            raise HTTPException(
                500, "Something went wrong while fetching equipment records. Please try again."
            )

    # LEGACY TABLE-BASED FLOW notification helper. Kept for reference.
    async def _send_status_notification(
        self,
        db: AsyncSession,
        equipment_id: int,
        old_status_id: int,
        new_status_id: int,
        site: Site,
        actor_id: int,
    ) -> None:
        """Send status notifications to relevant users."""
        if old_status_id == new_status_id:
            return

        equipment = await db.get(Equipment, equipment_id)
        if not equipment:
            return

        try:
            from app.modules.users.models import User
            from app.modules.tpi_engineers.models import TpiEngineer

            project_query = select(Site).where(Site.id == site.id).options(
                selectinload(Site.project).selectinload(Project.asset),
                selectinload(Site.project)
                .selectinload(Project.tpi_engineer)
                .selectinload(TpiEngineer.user),
            )
            site_obj = (await db.execute(project_query)).scalar_one_or_none()

            if not site_obj or not site_obj.project:
                return

            project = site_obj.project
            context = {
                "asset": project.asset.asset_name if project.asset else "N/A",
                "project_id": str(project.project_id),
                "site_id": str(site_obj.site_id),
                "equipment_no": str(equipment.equipment_number),
                "date": datetime.now().strftime("%d-%m-%Y"),
            }

            creator_user = None
            if equipment.created_by:
                c_query = select(User).where(
                    User.id == equipment.created_by
                ).options(selectinload(User.contractor))
                creator_user = (await db.execute(c_query)).scalar_one_or_none()

            tpi_user = None
            if project.tpi_engineer and project.tpi_engineer.user:
                tpi_user = project.tpi_engineer.user
                tpi_user.mobile_number = project.tpi_engineer.mobile_number

            current_actor_user = await db.get(User, actor_id)

            async def notify(user, role, key_suffix):
                if not user:
                    return
                template_key = f"EQUIPMENT_{key_suffix}"
                mobile = None
                if (
                    (role == "CONTRACTOR" or role == "SUPERVISOR")
                    and hasattr(user, "contractor")
                    and user.contractor
                ):
                    mobile = user.contractor.mobile_number
                elif role == "TPI_ENGINEER" and hasattr(user, "mobile_number"):
                    mobile = user.mobile_number
                await NotificationOrchestrator.notify(
                    db=db,
                    template_key=template_key,
                    recipients=[
                        {
                            "user_id": user.id,
                            "role": role,
                            "mobile": normalize_mobile_for_sms(mobile),
                            "email": user.email,
                        }
                    ],
                    context=context,
                    project_id=project.id,
                    site_id=site.id,
                )

            if new_status_id == 5:
                await notify(creator_user, "SUPERVISOR", "SUBMITTED_ACTOR")
                await notify(tpi_user, "TPI_ENGINEER", "SUBMITTED_RECEIVER")
            elif new_status_id == 9:
                await notify(current_actor_user, "TPI_ENGINEER", "APPROVED_ACTOR")
                await notify(creator_user, "SUPERVISOR", "APPROVED_RECEIVER")
            elif new_status_id == 6:
                await notify(current_actor_user, "TPI_ENGINEER", "REWORK_ACTOR")
                await notify(creator_user, "SUPERVISOR", "REWORK_RECEIVER")
            elif new_status_id == 7:
                await notify(creator_user, "SUPERVISOR", "RESUBMITTED_ACTOR")
                await notify(tpi_user, "TPI_ENGINEER", "RESUBMITTED_RECEIVER")

        except Exception as e:
            logger.error(
                f"Notification failed for equipment {equipment.id}: {str(e)}",
                exc_info=True,
            )

    async def _send_activity_status_notification(
            self,
            db: AsyncSession,
            *,
            old_status_id: int,
            new_status_id: int,
            site: Site,
            actor_id: int,
            equipment_number: str,
            created_by: Optional[int],
    ) -> None:
        """Send notifications for SiteActivity-based equipment status transitions."""
        if old_status_id == new_status_id:
            return

        try:
            from app.modules.users.models import User
            from app.modules.tpi_engineers.models import TpiEngineer
            from app.modules.supervisor.models import Supervisor  # Added Import

            project_query = select(Site).where(Site.id == site.id).options(
                selectinload(Site.project).selectinload(Project.asset),
                selectinload(Site.project)
                .selectinload(Project.tpi_engineer)
                .selectinload(TpiEngineer.user),
            )
            site_obj = (await db.execute(project_query)).scalar_one_or_none()

            if not site_obj or not site_obj.project:
                return

            project = site_obj.project
            context = {
                "asset": project.asset.asset_name if project.asset else "N/A",
                "project_id": str(project.project_id),
                "site_id": str(site_obj.site_id),
                "equipment_no": str(equipment_number or "N/A"),
                "date": datetime.now().strftime("%d-%m-%Y"),
            }

            # --- BUG FIX START: Resolve CURRENT Personnel instead of original creator ---
            recipient_user = None
            recipient_role = "CONTRACTOR"
            final_mobile = None

            # 1. Try to get the CURRENTLY assigned supervisor from the project
            if project.supervisor_id:
                sup_res = await db.execute(
                    select(User, Supervisor.mobile_number)
                    .join(Supervisor, Supervisor.user_id == User.id)
                    .where(Supervisor.id == project.supervisor_id)
                    .options(selectinload(User.contractor))
                )
                row = sup_res.first()
                if row:
                    recipient_user, final_mobile = row
                    recipient_role = "SUPERVISOR"
                    logger.info(f"Equipment Notif: Routing to current supervisor {recipient_user.id}")

            # 2. Fallback to original record creator if no supervisor is assigned to the project
            if not recipient_user:
                if created_by:
                    recipient_user = await db.get(User, created_by, options=[selectinload(User.contractor)])
                    recipient_role = "CONTRACTOR"
                    if recipient_user and recipient_user.contractor:
                        final_mobile = recipient_user.contractor.mobile_number
            # --- BUG FIX END ---

            tpi_user = None
            if project.tpi_engineer and project.tpi_engineer.user:
                tpi_user = project.tpi_engineer.user
                tpi_user.mobile_number = project.tpi_engineer.mobile_number

            current_actor_user = await db.get(User, actor_id)

            async def notify(target, role, key_suffix, mobile_override=None):
                if not target:
                    return
                template_key = f"EQUIPMENT_{key_suffix}"

                # Use provided mobile override (from Supervisor table) or fallback to contractor mobile
                mobile = mobile_override or (getattr(target.contractor, 'mobile_number', None) if hasattr(target,
                                                                                                          'contractor') and target.contractor else None)

                await NotificationOrchestrator.notify(
                    db=db,
                    template_key=template_key,
                    recipients=[
                        {
                            "user_id": target.id,
                            "role": role,
                            "name": target.full_name,  # Added name for template safety
                            "mobile": normalize_mobile_for_sms(mobile),
                            "email": target.email,
                        }
                    ],
                    context=context,
                    project_id=project.id,
                    site_id=site.id,
                )

            # --- Update calls to use recipient_user and recipient_role ---
            if new_status_id == 5:
                await notify(recipient_user, recipient_role, "SUBMITTED_ACTOR", mobile_override=final_mobile)
                await notify(tpi_user, "TPI_ENGINEER", "SUBMITTED_RECEIVER")
            elif new_status_id == 9:
                await notify(current_actor_user, "TPI_ENGINEER", "APPROVED_ACTOR")
                await notify(recipient_user, recipient_role, "APPROVED_RECEIVER", mobile_override=final_mobile)
            elif new_status_id == 6:
                await notify(current_actor_user, "TPI_ENGINEER", "REWORK_ACTOR")
                await notify(recipient_user, recipient_role, "REWORK_RECEIVER", mobile_override=final_mobile)
            elif new_status_id == 7:
                await notify(recipient_user, recipient_role, "RESUBMITTED_ACTOR", mobile_override=final_mobile)
                await notify(tpi_user, "TPI_ENGINEER", "RESUBMITTED_RECEIVER")

        except Exception as e:
            logger.error(
                "Activity notification failed for site_activity flow (site=%s, actor=%s): %s",
                site.id if site else None,
                actor_id,
                str(e),
                exc_info=True,
            )

    async def create_equipment_activity(
        self, db: AsyncSession, *, obj_in: EquipmentActivityCreate, actor_id: int
    ) -> EquipmentActivityOut:
        """
        Create equipment as a SiteActivity record with JSON storage.

        Equipment data is stored in activity_details (JSONB column).
        File references are stored in activity_attachments (JSONB column).

        Validation steps use centralized validators from .validators module.
        """
        logger.info(
            f"--- CREATING EQUIPMENT ACTIVITY | Site {obj_in.site_id} | actor={actor_id} ---"
        )

        try:
            # Step 1: Validate site exists (eager loads project + geo_area)
            site_obj = await validate_site_exists(db, obj_in.site_id)
            project = site_obj.project

            # Step 2: Validate project exists for this site
            await validate_project_exists(obj_in.site_id, project)
            self._assert_project_in_progress(project)

            # Step 3: Authorization check
            await assert_site_access(
                db, actor_id=actor_id, site_id=obj_in.site_id, project=project
            )

            # Step 4: Validate record_date against project timeline
            record_date = validate_record_date(obj_in.record_date, project)

            # Step 4b: Prerequisite check — Install DRS must be completed/approved first.
            from app.modules.install_drs.models import InstallDRS

            approved_count_query = (
                select(func.count(func.distinct(InstallDRS.sub_activity_type)))
                .where(
                    InstallDRS.site_id == obj_in.site_id,
                    InstallDRS.is_deleted == 0,
                    InstallDRS.status_id.in_([9, 10])
                )
            )
            approved_sub_activities = await db.scalar(approved_count_query) or 0

            if approved_sub_activities < 3:
                raise HTTPException(
                    400,
                    f"Install DRS is incomplete. Only {approved_sub_activities}/3 sub-activities are approved. "
                    "All Install DRS activities must be approved before starting Equipment."
                )

            # Step 5: Auto-populate drs_capacity from project.demand_scm (non-editable)
            drs_capacity = int(project.demand_scm) if project.demand_scm else 0
            logger.info(f"Auto-populated drs_capacity from project.demand_scm: {drs_capacity}")

            # Step 6: Validate geo-location coordinates
            validate_geo_location(
                obj_in.geo_location.lat, obj_in.geo_location.lon
            )

            # Step 7: Validate common equipment attachments (meter and gds max 1 image each)
            validate_common_equipment_attachments(
                obj_in.activity_attachments or {}
            )
            validate_activity_attachment_file_rules(obj_in.activity_attachments or {})

            # Step 8: Get or create "Equipment" MasterActivity
            master_activity_query = select(MasterActivity).where(
                MasterActivity.name.ilike("equipment%")
            ).limit(1)
            master_activity_res = await db.execute(master_activity_query)
            master_activity = master_activity_res.scalar_one_or_none()

            if not master_activity:
                logger.warning("No Equipment MasterActivity found, creating one...")
                master_activity = MasterActivity(
                    asset_id=project.asset.id if project.asset else 1,
                    name="Equipment",
                )
                db.add(master_activity)
                await db.flush()

            # Step 8b: Enforce one equipment record per project.
            existing_project_equipment_id = await db.scalar(
                select(SiteActivity.id)
                .join(Site, Site.id == SiteActivity.site_id)
                .where(
                    Site.project_id == project.id,
                    SiteActivity.master_activity_id == master_activity.id,
                    SiteActivity.is_deleted == 0,
                )
                .limit(1)
            )
            if existing_project_equipment_id:
                raise HTTPException(
                    400,
                    "Only one equipment record can be created within a project.",
                )

            # Step 9: Auto-generate equipment_number if not provided
            equipment_number = obj_in.equipment_number
            if not equipment_number:
                # Serialize per-site sequence generation to avoid duplicate numbers under concurrency.
                await db.execute(
                    select(Site.id)
                    .where(Site.id == obj_in.site_id)
                    .with_for_update()
                )
                # Count existing equipment records for this project to generate sequential ID
                count_query = select(func.count(SiteActivity.id)).where(
                    SiteActivity.site_id == obj_in.site_id,
                    SiteActivity.master_activity_id == master_activity.id,
                )
                equipment_count = await db.scalar(count_query) or 0
                ga_code = (
                    site_obj.geo_area.ga_area_code if site_obj.geo_area else "DRS"
                )
                equipment_number = (
                    f"{ga_code}-DRS-{str(equipment_count + 1).zfill(3)}"
                )
                logger.info(f"Auto-generated equipment_number: {equipment_number}")

            # Step 10: Build activity_details JSON structure
            activity_details = {
                "equipment_number": equipment_number,
                "drs_capacity": drs_capacity,
                "geo_location": {
                    "lat": obj_in.geo_location.lat,
                    "lon": obj_in.geo_location.lon,
                },
            }
            used_numbers = self._collect_used_sub_equipment_numbers(activity_details)
            used_ids = self._collect_used_sub_equipment_ids(activity_details)

            # Add construction sub-equipment if provided
            if obj_in.const_sub_equip:
                const_equip_data = obj_in.const_sub_equip.model_dump(
                    mode='json', exclude_none=True
                )
                const_equip_data = self._ensure_section_ids_for_create(
                    const_equip_data,
                    used_numbers,
                    used_ids,
                )
                # Auto-populate image_key from blob keys if not provided
                const_equip_data = self._enrich_with_blob_keys(
                    const_equip_data, obj_in.activity_attachments or {}, "const_sub_equip"
                )
                activity_details["const_sub_equip"] = const_equip_data

            # Add stream A equipment if provided
            if obj_in.stream_a:
                stream_a_data = obj_in.stream_a.model_dump(
                    mode='json', exclude_none=True
                )
                stream_a_data = self._ensure_section_ids_for_create(
                    stream_a_data,
                    used_numbers,
                    used_ids,
                )
                # Auto-populate image_key from blob keys if not provided
                stream_a_data = self._enrich_with_blob_keys(
                    stream_a_data, obj_in.activity_attachments or {}, "stream_a"
                )
                activity_details["stream_a"] = stream_a_data

            # Add stream B equipment if provided
            if obj_in.stream_b:
                stream_b_data = obj_in.stream_b.model_dump(
                    mode='json', exclude_none=True
                )
                stream_b_data = self._ensure_section_ids_for_create(
                    stream_b_data,
                    used_numbers,
                    used_ids,
                )
                # Auto-populate image_key from blob keys if not provided
                stream_b_data = self._enrich_with_blob_keys(
                    stream_b_data, obj_in.activity_attachments or {}, "stream_b"
                )
                activity_details["stream_b"] = stream_b_data

            # Step 11: Determine status_id from is_final_submit only.
            # Frontend should not send status transitions for create flow.
            is_final_submit = bool(obj_in.is_final_submit)
            status_id = 5 if is_final_submit else 3
            logger.info(
                "Create equipment workflow resolved from is_final_submit=%s to status_id=%s",
                is_final_submit,
                status_id,
            )

            validate_equipment_activity_payload(
                activity_details=activity_details,
                is_final_submit=is_final_submit,
            )

            # Step 11b: Enforce project-level workflow guards before create
            assert_project_activity_write_allowed(
                project=project,
                is_final_submit=is_final_submit,
                activity_date=record_date,
            )

            # Step 12: Create SiteActivity record
            site_activity = SiteActivity(
                site_id=obj_in.site_id,
                master_activity_id=master_activity.id,
                status_id=status_id,
                record_date=record_date,
                activity_details=activity_details,
                activity_attachments=obj_in.activity_attachments or {},
                created_by=actor_id,
            )
            db.add(site_activity)
            await db.flush()
            logger.info(
                f"Created SiteActivity ID {site_activity.id} for equipment {equipment_number}"
            )

            # Step 12b: Persist initial supervisor remark (if provided)
            if obj_in.remarks and obj_in.remarks.strip():
                await comment_service.create(
                    db,
                    actor_id=actor_id,
                    obj_in=CommentCreate(
                        text=obj_in.remarks.strip(),
                        owner_type="activity_log",
                        owner_id=site_activity.id,
                    ),
                )

            # Step 13: Commit
            await db.commit()
            logger.info(f"Committed SiteActivity {site_activity.id}")

            # Step 13a: Notifications for create flow (non-fatal)
            try:
                await self._send_activity_status_notification(
                    db,
                    old_status_id=3,
                    new_status_id=status_id,
                    site=site_obj,
                    actor_id=actor_id,
                    equipment_number=equipment_number,
                    created_by=site_activity.created_by,
                )
            except Exception as e:
                logger.error(
                    "Create activity notification failed for site_activity_id=%s: %s",
                    site_activity.id,
                    str(e),
                    exc_info=True,
                )

            # Step 13b: Ensure Document records exist for all blob keys
            await self._ensure_documents_exist(
                db, obj_in.activity_attachments or {}, site_activity.id
            )

            # Step 14: Generate attachment URLs
            activity_attachment_urls = await self._generate_attachment_urls(
                db, obj_in.activity_attachments or {}
            )

            # Step 14b: Load attachment documents (metadata for display)
            doc_ids, _ = self._extract_document_ids_from_urls(activity_attachment_urls)
            documents_by_id = await self._load_documents_batch(db, doc_ids)

            # Step 15: Build response with activity_details from JSON (which has enriched image_keys)
            const_sub_equip = None
            const_data = activity_details.get("const_sub_equip", {})
            if const_data:
                # Populate image_urls for meter (lookup by image_key or serial)
                if const_data.get("meter"):
                    const_data["meter"]["image_urls"] = self._resolve_image_urls(
                        const_data["meter"], activity_attachment_urls, "meter"
                    )
                    # Populate image_documents for meter
                    self._populate_equipment_documents(
                        const_data["meter"], "meter", activity_attachment_urls, documents_by_id
                    )
                    # DEBUG: Log populated image_urls and image_documents for meter
                    logger.debug(f"METER image_urls: {const_data['meter'].get('image_urls')}")
                    logger.debug(f"METER image_documents: {const_data['meter'].get('image_documents')}")
                
                # Populate image_urls for gds (lookup by image_key or serial)
                if const_data.get("gds"):
                    const_data["gds"]["image_urls"] = self._resolve_image_urls(
                        const_data["gds"], activity_attachment_urls, "gds"
                    )
                    # Populate image_documents for gds
                    self._populate_equipment_documents(
                        const_data["gds"], "gds", activity_attachment_urls, documents_by_id
                    )
                    # DEBUG: Log populated image_urls and image_documents for gds
                    logger.debug(f"GDS image_urls: {const_data['gds'].get('image_urls')}")
                    logger.debug(f"GDS image_documents: {const_data['gds'].get('image_documents')}")
                
                const_sub_equip = ConstSubEquipment(**const_data)
            
            # Populate image_urls in stream_a if present (now supports lists)
            stream_a = None
            stream_a_data = activity_details.get("stream_a", {})
            logger.debug(f"STREAM_A raw data: {stream_a_data}")
            if stream_a_data:
                for key, equip_type in [("regulators", "regulator"), ("gauges", "gauge"), ("filters", "filter")]:
                    if stream_a_data.get(key):
                        for item in stream_a_data[key]:
                            # Resolve Image URLs
                            item["image_urls"] = self._resolve_image_urls(
                                item, activity_attachment_urls, equip_type, activity_attachment_urls, "image"
                            )
                            if item["image_urls"]:
                                self._populate_equipment_documents(
                                    item, equip_type, activity_attachment_urls, documents_by_id, activity_attachment_urls, "image_documents", "image"
                                )
                            else:
                                item["image_documents"] = []
                            
                            # Resolve Calibration URLs
                            item["calibration_urls"] = self._resolve_image_urls(
                                item, activity_attachment_urls, equip_type, activity_attachment_urls, "calibration"
                            )
                            if item["calibration_urls"]:
                                self._populate_equipment_documents(
                                    item, equip_type, activity_attachment_urls, documents_by_id, activity_attachment_urls, "calibration_documents", "calibration"
                                )
                            else:
                                item["calibration_documents"] = []
                stream_a = StreamEquipment(**stream_a_data)

            # Populate image_urls in stream_b if present (now supports lists)
            stream_b = None
            stream_b_data = activity_details.get("stream_b", {})
            logger.debug(f"STREAM_B raw data: {stream_b_data}")
            if stream_b_data:
                for key, equip_type in [("regulators", "regulator"), ("gauges", "gauge"), ("filters", "filter")]:
                    if stream_b_data.get(key):
                        for item in stream_b_data[key]:
                            # Resolve Image URLs
                            item["image_urls"] = self._resolve_image_urls(
                                item, activity_attachment_urls, equip_type, activity_attachment_urls, "image"
                            )
                            if item["image_urls"]:
                                self._populate_equipment_documents(
                                    item, equip_type, activity_attachment_urls, documents_by_id, activity_attachment_urls, "image_documents", "image"
                                )
                            else:
                                item["image_documents"] = []
                            
                            # Resolve Calibration URLs
                            item["calibration_urls"] = self._resolve_image_urls(
                                item, activity_attachment_urls, equip_type, activity_attachment_urls, "calibration"
                            )
                            if item["calibration_urls"]:
                                self._populate_equipment_documents(
                                    item, equip_type, activity_attachment_urls, documents_by_id, activity_attachment_urls, "calibration_documents", "calibration"
                                )
                            else:
                                item["calibration_documents"] = []
                stream_b = StreamEquipment(**stream_b_data)

            # Step 16: Fetch status name
            status_obj = await status_service.get(db, pk_id=status_id)
            status_name = status_obj.status_name if status_obj else None
            
            # Step 17: Build final response
            logger.info(f"Successfully created equipment activity {equipment_number}")
            return await self.get_equipment_activity(
                db, site_activity_id=site_activity.id, actor_id=actor_id
            )

        except HTTPException:
            raise
        except Exception as e:
            logger.exception(f"FATAL ERROR creating equipment activity: {str(e)}")
            await db.rollback()
            raise HTTPException(500, "Unable to process request. Please try again later.")

    def _pick_attachment_blob_key(
        self,
        activity_attachments: dict,
        equipment_type: str,
        *,
        section: Optional[str] = None,
        sub_equipment_id: Optional[int] = None,
        sub_equipment_number: Optional[str] = None,
        prefer_calibration: bool = False,
    ) -> Optional[str]:
        """Pick the best blob key for an equipment type using attachment field names.

        Now also matches keys that start with sub_equipment_id or sub_equipment_number (e.g. 8_image, 77152947_image).
        """
        if not isinstance(activity_attachments, dict) or not activity_attachments:
            return None

        scored: list[tuple[int, str]] = []
        sub_id = str(sub_equipment_id).strip() if sub_equipment_id is not None else ""
        sub_no = str(sub_equipment_number).strip().lower() if sub_equipment_number else ""

        for field_name, blob_keys in activity_attachments.items():
            if not isinstance(blob_keys, list) or not blob_keys:
                continue

            field_l = str(field_name).lower()
            has_type_token = equipment_type in field_l
            has_id_token = bool(
                sub_id and (
                    re.search(rf"(^|[^0-9]){re.escape(sub_id)}([^0-9]|$)", field_l)
                    or field_l.startswith(f"{sub_id}_")
                )
            )
            has_number_token = bool(
                sub_no and (
                    sub_no in field_l or field_l.startswith(f"{sub_no}_")
                )
            )

            # Accept either explicit equipment type keys (meter_*) OR
            # compact id/number keys (1_calibration, MTR-001-001_image).
            if not (has_type_token or has_id_token or has_number_token):
                continue

            score = 1
            if has_type_token:
                score += 2
            if section == "stream_a":
                if "stream_a" in field_l or "_a_" in f"_{field_l}_" or field_l.endswith("_a"):
                    score += 3
                if "stream_b" in field_l or "_b_" in f"_{field_l}_" or field_l.endswith("_b"):
                    score -= 3
            elif section == "stream_b":
                if "stream_b" in field_l or "_b_" in f"_{field_l}_" or field_l.endswith("_b"):
                    score += 3
                if "stream_a" in field_l or "_a_" in f"_{field_l}_" or field_l.endswith("_a"):
                    score -= 3
            elif section == "const_sub_equip":
                if "const" in field_l or "common" in field_l:
                    score += 2

            is_calibration_field = any(tok in field_l for tok in ("calibration", "report", "document"))
            if prefer_calibration and is_calibration_field:
                score += 3
            if not prefer_calibration and "image" in field_l:
                score += 2

            if sub_equipment_id is not None:
                if sub_id and (
                    re.search(rf"(^|[^0-9]){re.escape(sub_id)}([^0-9]|$)", field_l)
                    or field_l.startswith(f"{sub_id}_")
                ):
                    score += 6
                if isinstance(blob_keys[0], str) and (
                    re.search(rf"(^|[^0-9]){re.escape(sub_id)}([^0-9]|$)", blob_keys[0].lower())
                    or blob_keys[0].lower().startswith(f"{sub_id}_")
                ):
                    score += 5

            if sub_equipment_number:
                if sub_no and (sub_no in field_l or field_l.startswith(f"{sub_no}_")):
                    score += 5
                if isinstance(blob_keys[0], str) and (
                    sub_no in blob_keys[0].lower() or blob_keys[0].lower().startswith(f"{sub_no}_")
                ):
                    score += 4

            first_blob = blob_keys[0]
            if isinstance(first_blob, str) and first_blob:
                scored.append((score, first_blob))

        if not scored:
            return None

        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[0][1]

    def _enrich_with_blob_keys(
        self,
        equipment_dict: dict,
        activity_attachments: dict,
        section: Optional[str] = None,
    ) -> dict:
        """Populate missing media keys from activity_attachments for each equipment object."""
        if not equipment_dict or not isinstance(equipment_dict, dict):
            return equipment_dict

        for equipment_type in ("meter", "gds", "regulator", "gauge", "filter"):
            equipment_obj = equipment_dict.get(equipment_type)
            if not equipment_obj or not isinstance(equipment_obj, dict):
                continue

            if not equipment_obj.get("image_key"):
                image_key = self._pick_attachment_blob_key(
                    activity_attachments,
                    equipment_type,
                    section=section,
                    sub_equipment_id=equipment_obj.get("sub_equipment_id"),
                    sub_equipment_number=equipment_obj.get("sub_equipment_number"),
                    prefer_calibration=False,
                )
                if image_key:
                    equipment_obj["image_key"] = image_key

            if not equipment_obj.get("calibration_document_key"):
                calibration_key = self._pick_attachment_blob_key(
                    activity_attachments,
                    equipment_type,
                    section=section,
                    sub_equipment_id=equipment_obj.get("sub_equipment_id"),
                    sub_equipment_number=equipment_obj.get("sub_equipment_number"),
                    prefer_calibration=True,
                )
                if calibration_key:
                    equipment_obj["calibration_document_key"] = calibration_key

        return equipment_dict

    def _deep_merge_dict(self, base: dict, patch: dict) -> dict:
        """Recursively merge patch onto base, preserving untouched nested fields.

        Nested `None` values are ignored to avoid accidental data wipes from
        partial form payloads. Section-level clearing is still supported by
        sending the whole section as `null`.
        """
        if not isinstance(base, dict):
            base = {}
        if not isinstance(patch, dict):
            return patch

        merged = deepcopy(base)
        for key, value in patch.items():
            # Ignore nested nulls in PATCH; keep existing value.
            if value is None:
                continue
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = self._deep_merge_dict(merged[key], value)
            else:
                merged[key] = value
        return merged

    @staticmethod
    def _extract_sub_equipment_seq(value: Optional[str]) -> Optional[int]:
        if not value:
            return None
        match = re.search(r"(\d+)$", str(value).strip())
        if not match:
            return None
        try:
            return int(match.group(1))
        except ValueError:
            return None

    def _collect_used_sub_equipment_numbers(self, details: dict) -> set[str]:
        used: set[str] = set()
        for section in ("const_sub_equip", "stream_a", "stream_b"):
            section_obj = details.get(section)
            if not isinstance(section_obj, dict):
                continue
            for equipment_type in ("meter", "gds", "regulator", "gauge", "filter"):
                item = section_obj.get(equipment_type)
                if isinstance(item, dict) and item.get("sub_equipment_number"):
                    used.add(str(item["sub_equipment_number"]).strip())
        return used

    def _collect_used_sub_equipment_ids(self, details: dict) -> set[int]:
        used: set[int] = set()
        for section in ("const_sub_equip", "stream_a", "stream_b"):
            section_obj = details.get(section)
            if not isinstance(section_obj, dict):
                continue
            for equipment_type in ("meter", "gds", "regulator", "gauge", "filter"):
                item = section_obj.get(equipment_type)
                if isinstance(item, dict):
                    value = item.get("sub_equipment_id")
                    if value is None:
                        continue
                    try:
                        used.add(int(value))
                    except (TypeError, ValueError):
                        continue
        return used

    def _next_sub_equipment_id(self, used_ids: set[int]) -> int:
        next_id = (max(used_ids) + 1) if used_ids else 1
        used_ids.add(next_id)
        return next_id

    def _next_sub_equipment_number(self, equipment_type: str, used_numbers: set[str]) -> str:
        prefix_map = {
            "meter": "MTR",
            "gds": "GDS",
            "regulator": "REG",
            "gauge": "GGE",
            "filter": "FTR",
        }
        prefix = prefix_map.get((equipment_type or "").lower())
        if not prefix:
            raise HTTPException(400, f"Unsupported equipment type: {equipment_type}")

        max_seq = 0
        for value in used_numbers:
            normalized = str(value or "").strip().upper()
            if not normalized.startswith(f"{prefix}-"):
                continue
            seq = self._extract_sub_equipment_seq(normalized)
            if seq and seq > max_seq:
                max_seq = seq
        next_value = f"{prefix}-001-{max_seq + 1:03d}"
        used_numbers.add(next_value)
        return next_value

    def _ensure_section_ids_for_create(
        self,
        section_data: dict,
        used_numbers: set[str],
        used_ids: set[int],
    ) -> dict:
        """Assign auto-increment sub_equipment_number and sub_equipment_id for create when missing, supporting both single and list fields."""
        if not isinstance(section_data, dict):
            return section_data

        enriched = deepcopy(section_data)
        # Handle single sub-equipment fields
        for equipment_type in ("meter", "gds"):
            item = enriched.get(equipment_type)
            if not isinstance(item, dict):
                continue
            current_id = item.get("sub_equipment_id")
            if current_id is not None:
                try:
                    item["sub_equipment_id"] = int(current_id)
                    used_ids.add(int(current_id))
                except (TypeError, ValueError):
                    item["sub_equipment_id"] = self._next_sub_equipment_id(used_ids)
            else:
                item["sub_equipment_id"] = self._next_sub_equipment_id(used_ids)

            current_no = item.get("sub_equipment_number")
            if current_no:
                validate_sub_equipment_number_format(equipment_type, current_no)
                normalized_no = str(current_no).strip().upper()
                item["sub_equipment_number"] = normalized_no
                used_numbers.add(normalized_no)
            else:
                item["sub_equipment_number"] = self._next_sub_equipment_number(
                    equipment_type,
                    used_numbers,
                )

        # Handle plural sub-equipment fields (lists)
        for plural_key, equipment_type in [
            ("regulators", "regulator"),
            ("gauges", "gauge"),
            ("filters", "filter"),
        ]:
            items = enriched.get(plural_key)
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                current_id = item.get("sub_equipment_id")
                if current_id is not None:
                    try:
                        item["sub_equipment_id"] = int(current_id)
                        used_ids.add(int(current_id))
                    except (TypeError, ValueError):
                        item["sub_equipment_id"] = self._next_sub_equipment_id(used_ids)
                else:
                    item["sub_equipment_id"] = self._next_sub_equipment_id(used_ids)

                current_no = item.get("sub_equipment_number")
                if current_no:
                    validate_sub_equipment_number_format(equipment_type, current_no)
                    normalized_no = str(current_no).strip().upper()
                    item["sub_equipment_number"] = normalized_no
                    used_numbers.add(normalized_no)
                else:
                    item["sub_equipment_number"] = self._next_sub_equipment_number(
                        equipment_type,
                        used_numbers,
                    )
        return enriched

    def _apply_section_upsert_with_ids(
        self,
        existing_section: dict,
        patch_section: dict,
        used_numbers: set[str],
        used_ids: set[int],
    ) -> dict:
        """Apply ID-based upsert: with id=update, without id=create new sub-equipment. Supports both single and plural (list) fields."""
        result = deepcopy(existing_section or {})
        if not isinstance(patch_section, dict):
            return result

        # Handle single sub-equipment fields
        for equipment_type in ("meter", "gds"):
            incoming = patch_section.get(equipment_type)
            if incoming is None:
                continue
            if not isinstance(incoming, dict):
                result[equipment_type] = incoming
                continue

            existing_item = result.get(equipment_type)
            existing_item = existing_item if isinstance(existing_item, dict) else {}
            incoming_id = incoming.get("sub_equipment_id")
            incoming_no = incoming.get("sub_equipment_number")

            if incoming_id is not None:
                try:
                    incoming_id = int(incoming_id)
                except (TypeError, ValueError):
                    incoming_id = None

            if incoming_id is not None:
                validate_sub_equipment_id_for_edit(
                    equipment_type,
                    incoming_id,
                    existing_item,
                    used_ids,
                )
                used_ids.add(incoming_id)
                if existing_item.get("sub_equipment_id") == incoming_id:
                    merged = self._deep_merge_dict(existing_item, incoming)
                else:
                    merged = deepcopy(incoming)
                merged["sub_equipment_id"] = incoming_id
                if not merged.get("sub_equipment_number"):
                    merged["sub_equipment_number"] = self._next_sub_equipment_number(
                        equipment_type,
                        used_numbers,
                    )
                validate_sub_equipment_number_format(
                    equipment_type,
                    merged.get("sub_equipment_number"),
                )
                merged["sub_equipment_number"] = str(
                    merged.get("sub_equipment_number")
                ).strip().upper()
                result[equipment_type] = merged
                continue

            if incoming_no:
                incoming_no = str(incoming_no).strip()
                validate_sub_equipment_number_format(equipment_type, incoming_no)
                incoming_no = incoming_no.upper()
                used_numbers.add(incoming_no)
                existing_no = str(existing_item.get("sub_equipment_number") or "").strip().upper()
                if existing_no == incoming_no:
                    merged = self._deep_merge_dict(existing_item, incoming)
                else:
                    merged = deepcopy(incoming)
                merged["sub_equipment_number"] = incoming_no
                if merged.get("sub_equipment_id") is None:
                    merged["sub_equipment_id"] = self._next_sub_equipment_id(used_ids)
                result[equipment_type] = merged
            else:
                # No id provided => add new sub-equipment (singleton slot replacement).
                new_item = deepcopy(incoming)
                new_item["sub_equipment_id"] = self._next_sub_equipment_id(used_ids)
                new_item["sub_equipment_number"] = self._next_sub_equipment_number(
                    equipment_type,
                    used_numbers,
                )
                result[equipment_type] = new_item

        # Handle plural sub-equipment fields (lists)
        for plural_key, equipment_type in [
            ("regulators", "regulator"),
            ("gauges", "gauge"),
            ("filters", "filter"),
        ]:
            incoming_list = patch_section.get(plural_key)
            if not isinstance(incoming_list, list):
                continue
            existing_list = result.get(plural_key, [])
            # Build a map of existing items by id or number
            existing_map = {}
            for item in existing_list:
                if not isinstance(item, dict):
                    continue
                key = item.get("sub_equipment_id") or item.get("sub_equipment_number")
                if key is not None:
                    existing_map[str(key)] = item
            new_list = []
            for incoming in incoming_list:
                if not isinstance(incoming, dict):
                    new_list.append(incoming)
                    continue
                incoming_id = incoming.get("sub_equipment_id")
                incoming_no = incoming.get("sub_equipment_number")
                key = str(incoming_id) if incoming_id is not None else (str(incoming_no).upper() if incoming_no else None)
                existing_item = existing_map.get(key) if key else None
                # Upsert logic
                if incoming_id is not None:
                    try:
                        incoming_id = int(incoming_id)
                    except (TypeError, ValueError):
                        incoming_id = None
                if incoming_id is not None:
                    used_ids.add(incoming_id)
                    if existing_item and existing_item.get("sub_equipment_id") == incoming_id:
                        merged = self._deep_merge_dict(existing_item, incoming)
                    else:
                        merged = deepcopy(incoming)
                    merged["sub_equipment_id"] = incoming_id
                    if not merged.get("sub_equipment_number"):
                        merged["sub_equipment_number"] = self._next_sub_equipment_number(
                            equipment_type,
                            used_numbers,
                        )
                    validate_sub_equipment_number_format(
                        equipment_type,
                        merged.get("sub_equipment_number"),
                    )
                    merged["sub_equipment_number"] = str(
                        merged.get("sub_equipment_number")
                    ).strip().upper()
                    new_list.append(merged)
                    continue
                if incoming_no:
                    incoming_no = str(incoming_no).strip().upper()
                    validate_sub_equipment_number_format(equipment_type, incoming_no)
                    used_numbers.add(incoming_no)
                    if existing_item and str(existing_item.get("sub_equipment_number") or "").strip().upper() == incoming_no:
                        merged = self._deep_merge_dict(existing_item, incoming)
                    else:
                        merged = deepcopy(incoming)
                    merged["sub_equipment_number"] = incoming_no
                    if merged.get("sub_equipment_id") is None:
                        merged["sub_equipment_id"] = self._next_sub_equipment_id(used_ids)
                    new_list.append(merged)
                else:
                    # No id/number provided => add new sub-equipment
                    new_item = deepcopy(incoming)
                    new_item["sub_equipment_id"] = self._next_sub_equipment_id(used_ids)
                    new_item["sub_equipment_number"] = self._next_sub_equipment_number(
                        equipment_type,
                        used_numbers,
                    )
                    new_list.append(new_item)
            result[plural_key] = new_list

        return result

    def _resolve_image_urls(
        self,
        equipment_obj: dict,
        activity_attachment_urls: dict,
        equipment_type: str,
        activity_attachments: dict = None,
        key_type: str = "both"
    ) -> list:
        """
        Resolve URLs for an equipment object.

        Lookup order:
        1) image_key (if key_type includes "image")
        2) calibration_document_key (if key_type includes "calibration")
        3) sub_equipment_id_<suffix> fallback (e.g., "8_image", "8_calibration")
        4) sub_equipment_id fallback
        5) serial number fallback

        If both image_key and calibration_document_key are present, URLs from both
        are merged (deduplicated, preserving order).
        
        Args:
            equipment_obj: Equipment dict with serial fields
            activity_attachment_urls: Dict mapping blob keys/field names to download URLs
            equipment_type: Type of equipment (meter, gds, regulator, gauge, filter)
            activity_attachments: Optional dict mapping field names to lists of blob keys
            key_type: "image", "calibration", or "both" - which keys to resolve
        
        Returns:
            List of download URLs, or empty list if not found
        """
        if not equipment_obj or not activity_attachment_urls:
            return []

        resolved_urls: list[str] = []

        # Strategy 1 (primary): sub_equipment_id with type suffix — e.g. "8_image" / "8_calibration"
        # This is the primary DB storage format and should be tried first.
        sub_equipment_id = equipment_obj.get("sub_equipment_id")
        if sub_equipment_id is not None and activity_attachment_urls:
            id_str = str(sub_equipment_id)
            suffixed_keys = []
            if key_type in ("image", "both"):
                suffixed_keys.append(f"{id_str}_image")
            if key_type in ("calibration", "both"):
                suffixed_keys.append(f"{id_str}_calibration")

            for suffixed_key in suffixed_keys:
                if suffixed_key in activity_attachment_urls:
                    urls = activity_attachment_urls[suffixed_key] or []
                    if isinstance(urls, list):
                        for url in urls:
                            if url not in resolved_urls:
                                resolved_urls.append(url)
                    logger.info(
                        "%s: Found URLs by suffixed key '%s'",
                        equipment_type,
                        suffixed_key,
                    )

            if resolved_urls:
                return resolved_urls

            # Plain sub_equipment_id fallback (legacy — no suffix)
            if key_type in ("image", "both") and id_str in activity_attachment_urls:
                urls = activity_attachment_urls[id_str] or []
                if isinstance(urls, list):
                    for url in urls:
                        if url not in resolved_urls:
                            resolved_urls.append(url)
                logger.info("%s: Found URLs by plain sub_equipment_id '%s'", equipment_type, id_str)
                return resolved_urls
            
            # Additional fallback for legacy calibration lookup (if needed)
            # Generally calibration didn't exist in the legacy plain sub_equipment_id format,
            # so we only fallback for images above.

        # Strategy 2: explicit image_key / calibration_document_key on the equipment object
        keys_to_process = []
        if key_type in ("image", "both"):
            keys_to_process.append("image_key")
        if key_type in ("calibration", "both"):
            keys_to_process.append("calibration_document_key")

        for key_name in keys_to_process:
            key_value = equipment_obj.get(key_name)
            if key_value and key_value in activity_attachment_urls:
                urls = activity_attachment_urls.get(key_value) or []
                if isinstance(urls, list):
                    for url in urls:
                        if url not in resolved_urls:
                            resolved_urls.append(url)

        if resolved_urls:
            logger.debug(
                "Resolved %s URLs by explicit key(s) key_type=%s",
                equipment_type,
                key_type,
            )
            return resolved_urls

        # Strategy 3: backward compat — key_value is a raw blob key, find which field it belongs to
        if activity_attachments:
            for key_name in keys_to_process:
                key_value = equipment_obj.get(key_name)
                if key_value:
                    for field, blob_keys in activity_attachments.items():
                        if isinstance(blob_keys, list) and key_value in blob_keys:
                            candidate_urls = activity_attachment_urls.get(field) or []
                            if isinstance(candidate_urls, list):
                                for url in candidate_urls:
                                    if url not in resolved_urls:
                                        resolved_urls.append(url)
                            logger.info(
                                "%s: Found URLs by backward compat %s in field '%s'",
                                equipment_type,
                                key_name,
                                field,
                            )
                            break
                if resolved_urls:
                    break

        if resolved_urls:
            return resolved_urls

        # Strategy 4: serial number fallback
        serial_field_map = {
            "meter": ("meter_serial_number", "meter_serial"),
            "gds": ("gds_serial_number", "gds_serial"),
            "regulator": ("regulator_serial_number", "regulator_serial"),
            "gauge": ("gauge_serial_number", "gauge_serial"),
            "filter": ("filter_serial_number", "filter_serial"),
        }

        serial_fields = serial_field_map.get(equipment_type, ())
        for serial_field in serial_fields:
            serial_number = equipment_obj.get(serial_field)
            if serial_number and serial_number in activity_attachment_urls:
                logger.debug(f"Resolved {equipment_type} URLs by serial: {serial_number}")
                return activity_attachment_urls[serial_number]

        logger.debug(f"No URLs found for {equipment_type} using key_type={key_type}")
        return []


    def _enrich_equipment_with_urls(
        self, 
        equipment_data: dict, 
        activity_attachment_urls: dict
    ) -> dict:
        """
        Populate image_urls in equipment structures based on image_key values.
        
        For each equipment object (meter, gds, regulator, gauge, filter), if it has
        an image_key, lookup the corresponding URLs in activity_attachment_urls
        and populate the image_urls field.
        
        Args:
            equipment_data: Equipment dict with nested structure (e.g., const_sub_equip)
            activity_attachment_urls: Dict mapping blob keys to lists of download URLs
        
        Returns:
            Equipment data with image_urls populated
        """
        if not activity_attachment_urls or not equipment_data:
            return equipment_data
        
        # Equipment types to process
        equipment_types = ["meter", "gds", "regulator", "gauge", "filter"]
        
        # Process const_sub_equip
        if "const_sub_equip" in equipment_data and equipment_data["const_sub_equip"]:
            const_equip = equipment_data["const_sub_equip"]
            for equip_type in equipment_types:
                if equip_type in const_equip and const_equip[equip_type]:
                    equip_obj = const_equip[equip_type]
                    if equip_obj.get("image_key"):
                        image_key = equip_obj["image_key"]
                        equip_obj["image_urls"] = activity_attachment_urls.get(image_key, [])
                        logger.debug(
                            f"Enriched const_sub_equip.{equip_type} with {len(equip_obj.get('image_urls', []))} URLs"
                        )
        
        # Process stream_a
        if "stream_a" in equipment_data and equipment_data["stream_a"]:
            stream_a = equipment_data["stream_a"]
            for equip_type in equipment_types:
                if equip_type in stream_a and stream_a[equip_type]:
                    equip_obj = stream_a[equip_type]
                    if equip_obj.get("image_key"):
                        image_key = equip_obj["image_key"]
                        equip_obj["image_urls"] = activity_attachment_urls.get(image_key, [])
                        logger.debug(
                            f"Enriched stream_a.{equip_type} with {len(equip_obj.get('image_urls', []))} URLs"
                        )
        
        # Process stream_b
        if "stream_b" in equipment_data and equipment_data["stream_b"]:
            stream_b = equipment_data["stream_b"]
            for equip_type in equipment_types:
                if equip_type in stream_b and stream_b[equip_type]:
                    equip_obj = stream_b[equip_type]
                    if equip_obj.get("image_key"):
                        image_key = equip_obj["image_key"]
                        equip_obj["image_urls"] = activity_attachment_urls.get(image_key, [])
                        logger.debug(
                            f"Enriched stream_b.{equip_type} with {len(equip_obj.get('image_urls', []))} URLs"
                        )
        
        return equipment_data

    # ============================================================================
    # GENERIC DOCUMENT LOADING (Delegated to file_handler module)
    # ============================================================================

    def _extract_document_ids_from_urls(self, activity_attachment_urls: dict) -> tuple[set, dict]:
        """Extract document IDs from URLs. Delegates to file_handler module."""
        return extract_document_ids_from_urls(activity_attachment_urls)

    async def _load_documents_batch(
        self, db: AsyncSession, doc_ids: set
    ) -> dict:
        """Batch-load documents. Delegates to file_handler module."""
        return await load_documents_batch(db, doc_ids)

    def _build_attachment_documents(
        self,
        activity_attachment_urls: dict,
        documents_by_id: dict
    ) -> dict:
        """Build attachment documents. Delegates to file_handler module."""
        return build_attachment_documents(activity_attachment_urls, documents_by_id)

    async def _load_attachment_documents(
        self, db: AsyncSession, activity_attachment_urls: dict
    ) -> dict:
        """
        Load Document objects for all attachment URLs.
        
        Convenience wrapper that delegates to file_handler module.
        """
        if not activity_attachment_urls:
            return {}
        
        try:
            # Step 1: Extract document IDs from URLs
            doc_ids, _ = extract_document_ids_from_urls(activity_attachment_urls)
            
            # Step 2: Batch-load documents from DB
            documents_by_id = await load_documents_batch(db, doc_ids)
            
            # Step 3: Rebuild mapping with DocumentOut objects
            activity_attachment_documents = build_attachment_documents(
                activity_attachment_urls, documents_by_id
            )
            
            logger.info(
                f"Loaded attachment documents: {len(documents_by_id)} total documents, "
                f"{len(activity_attachment_documents)} blob keys"
            )
            return activity_attachment_documents
            
        except Exception as e:
            logger.error(f"Error loading attachment documents: {e}", exc_info=True)
            return {}

    def _populate_equipment_documents(
        self,
        equipment_obj: dict,
        equipment_type: str,
        activity_attachment_urls: dict,
        documents_by_id: dict,
        activity_attachments: dict = None,
        document_field: str = "image_documents",
        key_type: str = "both"
    ) -> None:
        """Populate image_documents or calibration_documents. Delegates to image_documents module."""
        populate_equipment_documents(
            equipment_obj=equipment_obj,
            equipment_type=equipment_type,
            activity_attachment_urls=activity_attachment_urls,
            documents_by_id=documents_by_id,
            document_field=document_field,
            key_type=key_type,
        )


    async def _build_equipment_activity_response(
        self,
        db: AsyncSession,
        *,
        site_activity: SiteActivity,
        site_obj: Site,
    ) -> EquipmentActivityOut:
        """Build EquipmentActivityOut from preloaded SiteActivity/Site objects."""
        history = await self._get_equipment_activity_history(
            db, site_activity_id=site_activity.id
        )
        latest_supervisor_remark = next(
            (
                c.text
                for c in reversed(history)
                if c.creator and c.creator.role == UserRole.SUPERVISOR
            ),
            None,
        )
        latest_tpi_remark = next(
            (
                c.text
                for c in reversed(history)
                if c.creator and c.creator.role == UserRole.TPI_ENGINEER
            ),
            None,
        )

        activity_details = deepcopy(site_activity.activity_details or {})
        activity_attachments = site_activity.activity_attachments or {}
        activity_attachment_urls = await self._generate_attachment_urls(
            db, activity_attachments
        )
        doc_ids, _ = self._extract_document_ids_from_urls(activity_attachment_urls)
        documents_by_id = await self._load_documents_batch(db, doc_ids)

        const_sub_equip = None
        const_data = activity_details.get("const_sub_equip", {})
        if const_data:
            if const_data.get("meter"):
                const_data["meter"]["image_urls"] = self._resolve_image_urls(
                    const_data["meter"], activity_attachment_urls, "meter", activity_attachments, "image"
                )
                if const_data["meter"]["image_urls"]:
                    self._populate_equipment_documents(
                        const_data["meter"], "meter", activity_attachment_urls, documents_by_id, activity_attachments, "image_documents", "image"
                    )
                else:
                    const_data["meter"]["image_documents"] = []
                const_data["meter"]["calibration_urls"] = self._resolve_image_urls(
                    const_data["meter"], activity_attachment_urls, "meter", activity_attachments, "calibration"
                )
                if const_data["meter"]["calibration_urls"]:
                    self._populate_equipment_documents(
                        const_data["meter"], "meter", activity_attachment_urls, documents_by_id, activity_attachments, "calibration_documents", "calibration"
                    )
                else:
                    const_data["meter"]["calibration_documents"] = []

            if const_data.get("gds"):
                const_data["gds"]["image_urls"] = self._resolve_image_urls(
                    const_data["gds"], activity_attachment_urls, "gds", activity_attachments, "image"
                )
                if const_data["gds"]["image_urls"]:
                    self._populate_equipment_documents(
                        const_data["gds"], "gds", activity_attachment_urls, documents_by_id, activity_attachments, "image_documents", "image"
                    )
                else:
                    const_data["gds"]["image_documents"] = []
                const_data["gds"]["calibration_urls"] = self._resolve_image_urls(
                    const_data["gds"], activity_attachment_urls, "gds", activity_attachments, "calibration"
                )
                if const_data["gds"]["calibration_urls"]:
                    self._populate_equipment_documents(
                        const_data["gds"], "gds", activity_attachment_urls, documents_by_id, activity_attachments, "calibration_documents", "calibration"
                    )
                else:
                    const_data["gds"]["calibration_documents"] = []

            const_sub_equip = ConstSubEquipment(**const_data)

        stream_a = None
        stream_a_data = activity_details.get("stream_a", {})
        if stream_a_data:
            # NOTE: stream_a uses plural keys (regulators/gauges/filters). Older drafts used
            # singular keys (regulator/gauge/filter). The response schema is plural.
            for gauge_obj in (stream_a_data.get("gauges") or []):
                if not isinstance(gauge_obj, dict):
                    continue
                gauge_obj["image_urls"] = self._resolve_image_urls(
                    gauge_obj,
                    activity_attachment_urls,
                    "gauge",
                    activity_attachments,
                    "image",
                )
                if gauge_obj["image_urls"]:
                    self._populate_equipment_documents(
                        gauge_obj,
                        "gauge",
                        activity_attachment_urls,
                        documents_by_id,
                        activity_attachments,
                        "image_documents",
                        "image",
                    )
                else:
                    gauge_obj["image_documents"] = []

            for filter_obj in (stream_a_data.get("filters") or []):
                if not isinstance(filter_obj, dict):
                    continue
                filter_obj["image_urls"] = self._resolve_image_urls(
                    filter_obj,
                    activity_attachment_urls,
                    "filter",
                    activity_attachments,
                    "image",
                )
                if filter_obj["image_urls"]:
                    self._populate_equipment_documents(
                        filter_obj,
                        "filter",
                        activity_attachment_urls,
                        documents_by_id,
                        activity_attachments,
                        "image_documents",
                        "image",
                    )
                else:
                    filter_obj["image_documents"] = []

            stream_a = StreamEquipment(**stream_a_data)

        stream_b = None
        stream_b_data = activity_details.get("stream_b", {})
        if stream_b_data:
            # NOTE: stream_b uses plural keys (regulators/gauges/filters). Older drafts used
            # singular keys (regulator/gauge/filter). The response schema is plural.
            for gauge_obj in (stream_b_data.get("gauges") or []):
                if not isinstance(gauge_obj, dict):
                    continue
                gauge_obj["image_urls"] = self._resolve_image_urls(
                    gauge_obj,
                    activity_attachment_urls,
                    "gauge",
                    activity_attachments,
                    "image",
                )
                if gauge_obj["image_urls"]:
                    self._populate_equipment_documents(
                        gauge_obj,
                        "gauge",
                        activity_attachment_urls,
                        documents_by_id,
                        activity_attachments,
                        "image_documents",
                        "image",
                    )
                else:
                    gauge_obj["image_documents"] = []

            for filter_obj in (stream_b_data.get("filters") or []):
                if not isinstance(filter_obj, dict):
                    continue
                filter_obj["image_urls"] = self._resolve_image_urls(
                    filter_obj,
                    activity_attachment_urls,
                    "filter",
                    activity_attachments,
                    "image",
                )
                if filter_obj["image_urls"]:
                    self._populate_equipment_documents(
                        filter_obj,
                        "filter",
                        activity_attachment_urls,
                        documents_by_id,
                        activity_attachments,
                        "image_documents",
                        "image",
                    )
                else:
                    filter_obj["image_documents"] = []

            stream_b = StreamEquipment(**stream_b_data)

        status_name = (
            site_activity.status.status_name
            if getattr(site_activity, "status", None)
            else None
        )

        return EquipmentActivityOut(
            id=site_activity.id,
            equipment_number=activity_details.get("equipment_number", ""),
            drs_capacity=activity_details.get("drs_capacity", 0),
            geo_location=GeoLocation(
                lat=activity_details.get("geo_location", {}).get("lat", 0.0),
                lon=activity_details.get("geo_location", {}).get("lon", 0.0),
            ),
            gps_source=activity_details.get("gps_source", "system_gps"),
            const_sub_equip=const_sub_equip,
            stream_a=stream_a,
            stream_b=stream_b,
            site_id=site_activity.site_id,
            status_id=site_activity.status_id,
            status_name=status_name,
            record_date=site_activity.record_date,
            created_date=site_activity.created_date,
            updated_date=site_activity.updated_date,
            created_at=site_activity.created_date.date() if site_activity.created_date else None,
            created_by=site_activity.created_by,
            creator=site_activity.creator,
            project_id=site_obj.project.project_id if site_obj.project else None,
            project_name=site_obj.project.project_name if site_obj.project else None,
            site_name=site_obj.site_name,
            start_date=site_obj.project.start_date if site_obj.project else None,
            target_date=site_obj.project.target_date if site_obj.project else None,
            project_status=(
                site_obj.project.status.status_name
                if site_obj.project and site_obj.project.status
                else None
            ),
            last_remark=history[-1].text if history else None,
            remarks=latest_supervisor_remark,
            tpi_remarks=latest_tpi_remark,
            updater=site_activity.updater,
            comments=history,
        )

    async def get_equipment_activity(
        self, db: AsyncSession, site_activity_id: int, actor_id: int
    ) -> EquipmentActivityOut:
        """
        Retrieve an equipment activity by SiteActivity ID.
        
        Validates that the actor has access to the site before returning equipment details.
        """
        logger.info(f"--- RETRIEVING EQUIPMENT ACTIVITY | ID {site_activity_id} | actor={actor_id} ---")
        
        try:
            # Step 1: Fetch SiteActivity with related data
            activity_query = select(SiteActivity).options(
                joinedload(SiteActivity.master_activity),
                joinedload(SiteActivity.status),
                joinedload(SiteActivity.creator),
                joinedload(SiteActivity.updater),
            ).where(
                SiteActivity.id == site_activity_id,
                SiteActivity.is_deleted == 0,
            )
            
            activity_res = await db.execute(activity_query)
            site_activity = activity_res.scalar_one_or_none()
            
            if not site_activity:
                logger.warning(f"Equipment activity {site_activity_id} not found")
                raise HTTPException(
                    status_code=404,
                    detail={
                        "error": "not_found",
                        "message": "Equipment activity not found",
                        "site_activity_id": site_activity_id
                    }
                )
            
            # Step 2: Authorization check - verify actor has access to this site
            site_obj = await validate_site_exists(db, site_activity.site_id)
            await validate_project_exists(site_activity.site_id, site_obj.project)
            await assert_site_access(
                db,
                actor_id=actor_id,
                site_id=site_activity.site_id,
                project=site_obj.project,
            )

            response = await self._build_equipment_activity_response(
                db,
                site_activity=site_activity,
                site_obj=site_obj,
            )
            logger.info(f"Successfully retrieved equipment activity {site_activity_id}")
            return response
            
        except HTTPException:
            raise
        except Exception as e:
            logger.exception(f"Error retrieving equipment activity {site_activity_id}: {str(e)}")
            raise HTTPException(500, "Failed to retrieve equipment activity.")

    async def list_equipment_activities_by_site(
        self,
        db: AsyncSession,
        *,
        site_id: int,
        actor_id: int,
        page: int = 1,
        per_page: int = 10,
    ) -> tuple[list[EquipmentActivityOut], int]:
        """List paginated SiteActivity-based equipment records for a single site."""
        try:
            site_obj = await validate_site_exists(db, site_id)
            await validate_project_exists(site_id, site_obj.project)
            await assert_site_access(
                db,
                actor_id=actor_id,
                site_id=site_id,
                project=site_obj.project,
            )

            base_query = (
                select(SiteActivity)
                .join(MasterActivity, SiteActivity.master_activity_id == MasterActivity.id)
                .where(
                    SiteActivity.site_id == site_id,
                    SiteActivity.is_deleted == 0,
                    MasterActivity.name.ilike("equipment%"),
                )
            )

            total_count = (
                await db.execute(select(func.count()).select_from(base_query.subquery()))
            ).scalar_one()

            offset = (page - 1) * per_page
            activity_rows = await db.execute(
                base_query.options(joinedload(SiteActivity.status))
                .options(joinedload(SiteActivity.creator))
                .options(joinedload(SiteActivity.updater))
                .order_by(SiteActivity.record_date.desc(), SiteActivity.id.desc())
                .offset(offset)
                .limit(per_page)
            )
            activities = activity_rows.scalars().all()

            items: list[EquipmentActivityOut] = []
            for activity in activities:
                items.append(
                    await self._build_equipment_activity_response(
                        db,
                        site_activity=activity,
                        site_obj=site_obj,
                    )
                )

            return items, total_count

        except HTTPException:
            raise
        except Exception:
            logger.exception(
                "Failed to list equipment activities for site_id=%s actor_id=%s",
                site_id,
                actor_id,
            )
            raise HTTPException(500, "Failed to list equipment activities.")

    async def update_equipment_activity(
        self,
        db: AsyncSession,
        *,
        site_activity_id: int,
        obj_in: EquipmentActivityUpdate,
        actor_id: int,
    ) -> EquipmentActivityOut:
        """Partially update an existing equipment activity stored in SiteActivity JSON fields."""
        logger.info(
            f"--- UPDATING EQUIPMENT ACTIVITY | ID {site_activity_id} | actor={actor_id} ---"
        )

        try:
            activity_query = select(SiteActivity).where(
                SiteActivity.id == site_activity_id,
                SiteActivity.is_deleted == 0,
            )
            activity_res = await db.execute(activity_query)
            site_activity = activity_res.scalar_one_or_none()

            if not site_activity:
                raise HTTPException(404, "Equipment activity not found")
            from app.modules.install_drs.models import InstallDRS

            approved_sub_activities = await db.scalar(
                select(func.count(func.distinct(InstallDRS.sub_activity_type)))
                .where(
                    InstallDRS.site_id == site_activity.site_id,
                    InstallDRS.is_deleted == 0,
                    InstallDRS.status_id.in_([9, 10])
                )
            ) or 0

            if approved_sub_activities < 3:
                raise HTTPException(
                    400,
                    "Cannot update or submit equipment. Install DRS activities are no longer in 'Approved' status."
                )

            old_status_id = int(site_activity.status_id)

            site_obj = await validate_site_exists(db, site_activity.site_id)
            project = site_obj.project
            await validate_project_exists(site_activity.site_id, project)
            self._assert_project_in_progress(project)
            await assert_site_access(
                db, actor_id=actor_id, site_id=site_activity.site_id, project=project
            )

            if site_activity.status_id in LOCKED_STATUSES:
                raise HTTPException(
                    400,
                    "This record has already been approved and cannot be edited.",
                )
            if site_activity.status_id in UNDER_REVIEW_STATUSES:
                raise HTTPException(
                    400,
                    "Record is under review and cannot be edited until it is sent for rework.",
                )

            payload = obj_in.model_dump(exclude_unset=True, mode="json")

            # Rework rule: when currently in Sent for Rework, date remains immutable.
            if (
                site_activity.status_id == REWORK_STATUS_ID
                and "record_date" in payload
                and payload.get("record_date")
                and payload["record_date"] != site_activity.record_date.isoformat()
            ):
                raise HTTPException(
                    400,
                    "In rework mode, all fields are editable except Date.",
                )

            is_final_submit = bool(payload.pop("is_final_submit", False))
            supervisor_remark = (payload.pop("remarks", None) or "").strip()

            if is_final_submit:
                if site_activity.status_id not in {3, REWORK_STATUS_ID}:
                    raise HTTPException(
                        400,
                        "Activity can only be submitted from Draft or Sent for Rework status.",
                    )
                if site_activity.status_id == REWORK_STATUS_ID and not supervisor_remark:
                    raise HTTPException(
                        400,
                        "Please enter remarks for rework before submitting.",
                    )

            record_date = validate_record_date(
                payload.get("record_date", site_activity.record_date),
                project,
            )
            assert_project_activity_write_allowed(
                project=project,
                is_final_submit=is_final_submit,
                activity_date=record_date,
            )

            if "geo_location" in payload and payload["geo_location"] is not None:
                validate_geo_location(
                    payload["geo_location"]["lat"],
                    payload["geo_location"]["lon"],
                )

            activity_attachments = payload.get(
                "activity_attachments", site_activity.activity_attachments or {}
            )
            validate_common_equipment_attachments(activity_attachments or {})
            validate_activity_attachment_file_rules(activity_attachments or {})

            current_details = (site_activity.activity_details or {}).copy()
            drs_capacity = int(project.demand_scm) if project.demand_scm else 0

            equipment_number = payload.get(
                "equipment_number",
                current_details.get("equipment_number", ""),
            )
            geo_location = payload.get("geo_location") or current_details.get("geo_location") or {
                "lat": 0.0,
                "lon": 0.0,
            }

            updated_details = {
                "equipment_number": equipment_number,
                "drs_capacity": drs_capacity,
                "geo_location": geo_location,
            }
            used_numbers = self._collect_used_sub_equipment_numbers(current_details)
            used_ids = self._collect_used_sub_equipment_ids(current_details)

            for section in ["const_sub_equip", "stream_a", "stream_b"]:
                if section in payload:
                    section_data = payload[section]
                    if section_data is not None:
                        existing_section = current_details.get(section) or {}
                        section_data = self._apply_section_upsert_with_ids(
                            existing_section,
                            section_data,
                            used_numbers,
                            used_ids,
                        )
                        section_data = self._enrich_with_blob_keys(
                            section_data, activity_attachments or {}, section
                        )
                        updated_details[section] = section_data
                    else:
                        updated_details.pop(section, None)
                elif section in current_details:
                    updated_details[section] = current_details[section]

            validate_equipment_activity_payload(
                activity_details=updated_details,
                is_final_submit=is_final_submit,
            )

            site_activity.record_date = record_date
            if is_final_submit:
                site_activity.status_id = (
                    REWORK_SUBMITTED_STATUS_ID
                    if old_status_id == REWORK_STATUS_ID
                    else 5
                )
            else:
                site_activity.status_id = (
                    REWORK_STATUS_ID if old_status_id == REWORK_STATUS_ID else 3
                )
            new_status_id = int(site_activity.status_id)
            site_activity.activity_details = updated_details
            site_activity.activity_attachments = activity_attachments or {}
            site_activity.updated_by = actor_id

            if supervisor_remark:
                await db.flush()
                history = await comment_service.get_for_owner(db, owner_type="activity_log", owner_id=site_activity.id)

                create_new = True
                if history:
                    last = history[-1]
                    if last.created_by == actor_id:
                        last.text = supervisor_remark
                        last.updated_by = actor_id
                        create_new = False
                    elif last.text == supervisor_remark:
                        create_new = False

                if create_new:
                    await comment_service.create(
                        db,
                        actor_id=actor_id,
                        obj_in=CommentCreate(
                            text=supervisor_remark,
                            owner_type="activity_log",
                            owner_id=site_activity.id,
                        ),
                    )

            await db.commit()

            # Notifications for update flow (non-fatal)
            try:
                await self._send_activity_status_notification(
                    db,
                    old_status_id=old_status_id,
                    new_status_id=new_status_id,
                    site=site_obj,
                    actor_id=actor_id,
                    equipment_number=updated_details.get("equipment_number", ""),
                    created_by=site_activity.created_by,
                )
            except Exception as e:
                logger.error(
                    "Update activity notification failed for site_activity_id=%s: %s",
                    site_activity.id,
                    str(e),
                    exc_info=True,
                )

            await self._ensure_documents_exist(
                db, activity_attachments or {}, site_activity.id
            )

            return await self.get_equipment_activity(
                db, site_activity_id=site_activity.id, actor_id=actor_id
            )

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            logger.exception(
                f"Error updating equipment activity {site_activity_id}: {str(e)}"
            )
            raise HTTPException(500, "Unable to process request. Please try again later.")

    async def delete_equipment_activity(
        self,
        db: AsyncSession,
        *,
        site_activity_id: int,
        actor_id: int,
    ) -> None:
        """Soft-delete an equipment activity record."""
        logger.info(
            f"--- DELETING EQUIPMENT ACTIVITY | ID {site_activity_id} | actor={actor_id} ---"
        )

        try:
            activity_query = select(SiteActivity).where(
                SiteActivity.id == site_activity_id,
                SiteActivity.is_deleted == 0,
            )
            activity_res = await db.execute(activity_query)
            site_activity = activity_res.scalar_one_or_none()

            if not site_activity:
                raise HTTPException(404, "Equipment activity not found")

            # Draft-only delete guard
            if site_activity.status_id != 3:
                raise HTTPException(
                    400,
                    "Only draft equipment activities can be deleted.",
                )

            site_obj = await validate_site_exists(db, site_activity.site_id)
            await assert_site_access(
                db, actor_id=actor_id, site_id=site_activity.site_id, project=site_obj.project
            )

            site_activity.is_deleted = 1
            site_activity.is_active = 0
            site_activity.updated_by = actor_id
            await db.commit()

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            logger.exception(
                f"Error deleting equipment activity {site_activity_id}: {str(e)}"
            )
            raise HTTPException(500, "Failed to delete equipment activity.")

    async def delete_activity_sub_equipment(
        self,
        db: AsyncSession,
        *,
        site_activity_id: int,
        sub_equipment_ids: list[int],
        actor_id: int,
    ) -> EquipmentActivityOut:
        """Delete nested sub-equipment entries by IDs from SiteActivity.activity_details."""
        logger.info(
            "--- DELETING ACTIVITY SUB-EQUIPMENT | activity_id=%s | actor=%s ---",
            site_activity_id,
            actor_id,
        )

        try:
            activity_query = select(SiteActivity).where(
                SiteActivity.id == site_activity_id,
                SiteActivity.is_deleted == 0,
            )
            activity_res = await db.execute(activity_query)
            site_activity = activity_res.scalar_one_or_none()

            if not site_activity:
                raise HTTPException(404, "Equipment activity not found")

            site_obj = await validate_site_exists(db, site_activity.site_id)
            project = site_obj.project
            await validate_project_exists(site_activity.site_id, project)
            self._assert_project_in_progress(project)
            await assert_site_access(
                db, actor_id=actor_id, site_id=site_activity.site_id, project=project
            )

            if site_activity.status_id in LOCKED_STATUSES:
                raise HTTPException(
                    400,
                    "This record has already been approved and cannot be edited.",
                )
            if site_activity.status_id in UNDER_REVIEW_STATUSES:
                raise HTTPException(
                    400,
                    "Record is under review and cannot be edited until it is sent for rework.",
                )

            assert_project_activity_write_allowed(
                project=project,
                is_final_submit=False,
                activity_date=site_activity.record_date,
            )

            requested_ids: set[int] = set()
            for raw_id in sub_equipment_ids:
                try:
                    requested_ids.add(int(raw_id))
                except (TypeError, ValueError):
                    raise HTTPException(400, "Invalid sub_equipment_ids")
            if not requested_ids:
                raise HTTPException(400, "sub_equipment_ids is required")

            activity_details = dict(site_activity.activity_details or {})
            removed_sub_equipment_objs: list[dict] = []
            for section_name in ("const_sub_equip", "stream_a", "stream_b"):
                section_data = activity_details.get(section_name)
                if not isinstance(section_data, dict):
                    continue

                for equipment_key in ("meter", "gds", "regulator", "gauge", "filter"):
                    value = section_data.get(equipment_key)
                    if isinstance(value, dict):
                        if value.get("sub_equipment_id") in requested_ids:
                            removed_sub_equipment_objs.append(value)
                            section_data.pop(equipment_key, None)
                    elif isinstance(value, list):
                        remaining_items: list[dict] = []
                        for item in value:
                            if isinstance(item, dict) and item.get("sub_equipment_id") in requested_ids:
                                removed_sub_equipment_objs.append(item)
                            elif isinstance(item, dict):
                                remaining_items.append(item)
                        if remaining_items:
                            section_data[equipment_key] = remaining_items
                        else:
                            section_data.pop(equipment_key, None)

                if not section_data:
                    activity_details.pop(section_name, None)

            if not removed_sub_equipment_objs:
                raise HTTPException(
                    404,
                    "No matching sub-equipment found for provided sub_equipment_ids.",
                )

            activity_attachments = dict(site_activity.activity_attachments or {})
            attachment_keys_to_remove: set[str] = set()
            for obj in removed_sub_equipment_objs:
                for key in (
                    obj.get("image_key"),
                    obj.get("calibration_document_key"),
                    obj.get("sub_equipment_number"),
                    str(obj.get("sub_equipment_id")) if obj.get("sub_equipment_id") is not None else None,
                    obj.get("meter_serial"),
                    obj.get("gds_serial"),
                    obj.get("regulator_serial"),
                    obj.get("gauge_serial"),
                    obj.get("filter_serial"),
                    obj.get("meter_serial_number"),
                    obj.get("gds_serial_number"),
                    obj.get("regulator_serial_number"),
                    obj.get("gauge_serial_number"),
                    obj.get("filter_serial_number"),
                ):
                    if isinstance(key, str) and key.strip():
                        attachment_keys_to_remove.add(key)

            blob_keys_to_delete: list[str] = []
            for attachment_key in attachment_keys_to_remove:
                removed_blob_keys = activity_attachments.pop(attachment_key, None)
                if isinstance(removed_blob_keys, list):
                    blob_keys_to_delete.extend(
                        blob_key
                        for blob_key in removed_blob_keys
                        if isinstance(blob_key, str) and blob_key.strip()
                    )

            site_activity.activity_details = activity_details
            site_activity.activity_attachments = activity_attachments
            site_activity.updated_by = actor_id
            await db.commit()

            # Best-effort cleanup for detached document records/blobs.
            for blob_key in blob_keys_to_delete:
                try:
                    await document_service.hard_delete(db, blob_key)
                except Exception as cleanup_error:
                    logger.warning(
                        "Failed to cleanup blob '%s' for activity %s: %s",
                        blob_key,
                        site_activity_id,
                        cleanup_error,
                    )

            return await self.get_equipment_activity(
                db, site_activity_id=site_activity.id, actor_id=actor_id
            )

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            logger.exception(
                "Error deleting activity sub-equipment for activity %s: %s",
                site_activity_id,
                str(e),
            )
            raise HTTPException(500, "Failed to delete activity sub-equipment.")

    async def _generate_attachment_urls(
        self, db: AsyncSession, activity_attachments: dict
    ) -> dict:
        """
        Generate download URLs for all attachment blob keys.
        
        Converts blob keys to document records and generates secure URLs.
        
        Args:
            db: AsyncSession
            activity_attachments: Dict mapping field names to lists of blob keys
                e.g., {"meter_001": ["path/to/file.jpg"], "gds_001": ["path/to/file.png"]}
        
        Returns:
            Dict with same structure but blob keys replaced with URLs
        """
        if not activity_attachments:
            logger.warning("_generate_attachment_urls: activity_attachments is None or empty")
            return {}
        
        logger.info(
            f"_generate_attachment_urls: Processing {len(activity_attachments)} keys: "
            f"{list(activity_attachments.keys())}"
        )
        
        attachment_urls = {}
        
        for field_name, blob_keys in activity_attachments.items():
            if not blob_keys:
                logger.debug(f"  Skipping field '{field_name}': no blob_keys")
                continue
            
            logger.debug(f"  Processing field '{field_name}' with {len(blob_keys)} blob_keys: {blob_keys}")
            urls = []
            for blob_key in blob_keys:
                try:
                    # Step 1: Check if document already exists for this blob key
                    doc_query = select(Document).where(
                        Document.file_key == blob_key
                    )
                    doc_res = await db.execute(doc_query)
                    document = doc_res.scalar_one_or_none()
                    
                    if document:
                        # Step 2: Generate download URL for existing document
                        url = f"/api/documents/download/{document.id}"
                        urls.append(url)
                        logger.info(
                            f"    blob_key '{blob_key}' -> Document ID {document.id} -> URL {url}"
                        )
                    else:
                        logger.warning(
                            f"    blob_key '{blob_key}': NO DOCUMENT FOUND in database. "
                            f"Available documents with file_key: {blob_key}"
                        )
                        
                except Exception as e:
                    logger.error(f"Error generating URL for blob key {blob_key}: {str(e)}")
                    continue
            
            if urls:
                attachment_urls[field_name] = urls
                logger.debug(f"  Field '{field_name}' -> {len(urls)} URLs")
            else:
                logger.debug(f"  Field '{field_name}' -> NO URLS generated")
        
        logger.info(
            f"_generate_attachment_urls RESULT: {len(attachment_urls)} fields with URLs: "
            f"{list(attachment_urls.keys()) if attachment_urls else 'NONE'}"
        )
        return attachment_urls

    async def _ensure_documents_exist(
        self, db: AsyncSession, activity_attachments: dict, site_activity_id: int
    ) -> None:
        """Ensure Document records exist. Delegates to file_handler module."""
        await ensure_documents_exist(db, activity_attachments, "SiteActivity", site_activity_id)

    def _get_file_type(self, file_name: str) -> str:
        """Get MIME type based on file extension."""
        return get_file_type(file_name)


service = EquipmentService(Equipment)
