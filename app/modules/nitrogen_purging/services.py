from __future__ import annotations
import logging
from datetime import date, datetime
from typing import List, Optional, Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload
from fastapi import HTTPException, status

from app.modules.common.base_service import BaseService
from app.core.enums import UserRole
from app.modules.comments.service import service as comment_service
from app.modules.comments.schemas import CommentCreate
from app.modules.sites.models import Site
from app.modules.notifications.orchestrator import NotificationOrchestrator, normalize_mobile_for_sms
from app.modules.common.site_auth import assert_site_access, assert_project_activity_write_allowed
from app.modules.reviews.validators import assert_rework_resubmission_valid

from .models import NitrogenPurging
from .schemas import NitrogenPurgingUpdate
from ..documents.models import Document
from ..documents.schemas import DocumentOut

logger = logging.getLogger(__name__)




class NitrogenPurgingService(BaseService[NitrogenPurging, Any, NitrogenPurgingUpdate]):
    """
    Nitrogen purging lifecycle management with notifications.

    Status Flow:
    3 (Draft) → 5 (Submitted to TPI) → 9 (Approved) → 10 (Completed)
    Rework Path: 6 (Sent for Rework) → 7 (Rework Submitted) → back to review
    """

    def _apply_eager_loading(self, query):
        """Eager load relationships to prevent N+1 queries."""
        return query.options(
            joinedload(self.model.status),
            joinedload(self.model.site)
        )

    @staticmethod
    def _extract_keys(data) -> list:
        """Normalize image/report keys from either list or dict format into a flat list."""
        if not data:
            return []
        if isinstance(data, dict):
            keys = []
            for v in data.values():
                if isinstance(v, list):
                    keys.extend(k for k in v if k)
            return keys
        return [k for k in data if k] if isinstance(data, list) else []

    async def _load_documents(self, db: AsyncSession, nitrogen_purging: NitrogenPurging):
        """Load and categorize document attachments by type."""
        try:
            result = await db.execute(
                select(Document)
                .where(
                    Document.owner_type == "nitrogen_purging",
                    Document.owner_id == nitrogen_purging.id,
                    Document.is_deleted == 0
                )
            )
            documents = result.scalars().all()

            image_keys = self._extract_keys(nitrogen_purging.image_keys)
            report_keys = self._extract_keys(nitrogen_purging.report_keys)
            no_keys = not image_keys and not report_keys

            image_documents = []
            report_documents = []

            for doc in documents:
                if not doc.file_key:
                    continue

                if no_keys:
                    # No keys stored yet (e.g. draft before upload) — include all as images
                    image_documents.append(DocumentOut.model_validate(doc))
                    continue

                is_image = any(key in doc.file_key or doc.file_key.endswith(key) for key in image_keys)
                is_report = any(key in doc.file_key or doc.file_key.endswith(key) for key in report_keys)

                if is_image:
                    image_documents.append(DocumentOut.model_validate(doc))
                elif is_report:
                    report_documents.append(DocumentOut.model_validate(doc))
                else:
                    # Document exists in DB but not tracked in keys — include as image
                    image_documents.append(DocumentOut.model_validate(doc))
                    report_documents.append(DocumentOut.model_validate(doc))

            nitrogen_purging.image_documents = image_documents
            nitrogen_purging.report_documents = report_documents

        except Exception as e:
            logger.error(f"Failed to load documents for nitrogen_purging {nitrogen_purging.id}: {str(e)}",
                         exc_info=True)
            nitrogen_purging.image_documents = []
            nitrogen_purging.report_documents = []

    async def get_by_site_id(self, db: AsyncSession, *, site_id: int) -> NitrogenPurging | None:
        """Get unique nitrogen purging record for a site."""
        try:
            query = self._apply_eager_loading(select(self.model)).where(
                self.model.site_id == site_id,
                self.model.is_deleted == 0
            )
            result = await db.execute(query)
            obj = result.scalars().first()
            if obj:
                await self._load_documents(db, obj)
            return obj
        except Exception as e:
            logger.error(f"Failed to get nitrogen purging by site_id {site_id}: {str(e)}", exc_info=True)
            raise

    async def get_by_site_and_date(self, db: AsyncSession, *, site_id: int, activity_date) -> NitrogenPurging | None:
        """Get nitrogen purging record for a site and date, including soft-deleted (for upsert)."""
        query = self._apply_eager_loading(select(self.model)).where(
            self.model.site_id == site_id,
            self.model.activity_date == activity_date
        )
        result = await db.execute(query)
        return result.scalars().first()

    async def get_with_history(self, db: AsyncSession, pk_id: int) -> NitrogenPurging | None:
        """Fetch record with comment history and contractor remarks."""
        try:
            obj = await self.get(db, pk_id=pk_id, with_relations=True)
            if obj:
                history = await comment_service.get_for_owner(db, owner_type="nitrogen_purging", owner_id=pk_id)
                obj.comments = history
                obj.last_remark = history[-1].text if history else None
                
                # Get last remark from contractor only
                obj.remarks = next(
                    (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.CONTRACTOR),
                    None
                )
                
                await self._load_documents(db, obj)
            return obj
        except Exception as e:
            logger.error(f"Failed to get nitrogen purging with history {pk_id}: {str(e)}", exc_info=True)
            raise

    async def create_or_update_purging(
            self,
            db: AsyncSession,
            *,
            site_id: int,
            obj_in: NitrogenPurgingUpdate,
            actor_id: int
    ) -> NitrogenPurging:
        logger.info(f"Nitrogen purging operation started for site {site_id}")

        new_status_id = 3
        try:
            site_query = select(Site).options(joinedload(Site.project)).where(Site.id == site_id)
            site_res = await db.execute(site_query)
            site_obj = site_res.scalar_one_or_none()

            if not site_obj or not site_obj.project:
                raise HTTPException(404, "Site or parent project not found")

            project = site_obj.project

            await assert_site_access(db, actor_id=actor_id, site_id=site_id, project=project)

            assert_project_activity_write_allowed(
                project=project,
                is_final_submit=obj_in.is_final_submit,
                activity_date=obj_in.activity_date,
            )

            # Validate previous activity: Equipment must be Approved (9)
            from app.modules.pneumatic_test.models import PneumaticTest
            
            prev_activity_query = select(PneumaticTest).where(
                PneumaticTest.site_id == site_id,
                PneumaticTest.status_id == 9,
                PneumaticTest.is_deleted == 0
            )
            prev_activity = await db.scalar(prev_activity_query)
            if not prev_activity:
                raise HTTPException(400, "PneumaticTest activity must be Approved before creating Nitrogen Purging.")

            db_obj = await self.get_by_site_and_date(db, site_id=site_id, activity_date=obj_in.activity_date)

            if not db_obj:
                logger.info(f"Step 1: No record found for site {site_id} on {obj_in.activity_date}. Creating new.")
                db_obj = NitrogenPurging(
                    site_id=site_id,
                    status_id=3,
                    created_by=actor_id,
                    is_deleted=0
                )
                db.add(db_obj)
            elif db_obj.is_deleted == 1:
                logger.info(f"Step 1: Reactivating soft-deleted nitrogen purging record ID {db_obj.id}.")
                db_obj.is_deleted = 0
            else:
                logger.info(f"Step 1: Overwriting existing nitrogen purging record ID {db_obj.id}.")
                if db_obj.status_id in [9, 10]:
                    raise HTTPException(400, "Failed to save Nitrogen Purging record. The record has been approved or completed and no further edits are allowed.")
                if db_obj.status_id in [5, 7] and obj_in.is_final_submit:
                    raise HTTPException(400, "Failed to save Nitrogen Purging record. The record is currently under review. You cannot resubmit until TPI sends it back for rework.")

            old_status_id = db_obj.status_id

            await assert_rework_resubmission_valid(
                db,
                old_status_id=old_status_id,
                is_final_submit=obj_in.is_final_submit,
                obj_in_remarks=obj_in.remarks,
                db_obj=db_obj,
                update_data=obj_in.model_dump(exclude_unset=True, exclude={"remarks", "is_final_submit"}),
                owner_type="nitrogen_purging",
                owner_id=db_obj.id,
            )

            db_obj.activity_date = obj_in.activity_date
            db_obj.image_keys = self._extract_keys(obj_in.image_keys) if obj_in.image_keys else self._extract_keys(db_obj.image_keys)
            db_obj.report_keys = self._extract_keys(obj_in.report_keys) if obj_in.report_keys else self._extract_keys(db_obj.report_keys)
            db_obj.regulator_operating_successfully = obj_in.regulator_operating_successfully
            db_obj.no_leakage = obj_in.no_leakage
            db_obj.updated_by = actor_id
            db_obj.oem_vendor_radio = obj_in.oem_vendor_radio
            db_obj.oem_vendor_name = obj_in.oem_vendor_name if obj_in.oem_vendor_radio else None

            if obj_in.is_final_submit:
                new_status_id = 7 if db_obj.status_id == 6 else 5
                db_obj.status_id = new_status_id
                logger.info(f"Nitrogen purging submitted for TPI review (status: {db_obj.status_id})")
            else:
                if db_obj.status_id != 6:
                    db_obj.status_id = 3
                new_status_id = db_obj.status_id
                logger.info("Nitrogen purging saved as draft")

            if obj_in.remarks:
                await db.flush()
                history = await comment_service.get_for_owner(db, owner_type="nitrogen_purging", owner_id=db_obj.id)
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
                        obj_in=CommentCreate(text=obj_in.remarks, owner_type="nitrogen_purging", owner_id=db_obj.id)
                    )

            await self._send_status_notification(db, db_obj, old_status_id, new_status_id, site_obj, actor_id)
            await db.commit()
            return await self.get_with_history(db, pk_id=db_obj.id)

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            logger.exception(f"Nitrogen purging operation failed for site {site_id}")
            await db.rollback()
            raise HTTPException(500, "Internal server error")

    async def list_records(
            self,
            db: AsyncSession,
            *,
            site_id: Optional[int] = None,
            activity_date: Optional[date] = None,
            skip: int = 0,
            limit: int = 100,
            sort_by: Optional[str] = "id",
            order: Optional[Any] = None
    ) -> List[NitrogenPurging]:
        """List nitrogen purging records with last remark summary."""
        try:
            from app.modules.common.base_service import SortOrder

            query = self._apply_eager_loading(select(self.model)).where(self.model.is_deleted == 0)

            if site_id:
                query = query.where(self.model.site_id == site_id)
            if activity_date:
                query = query.where(self.model.activity_date == activity_date)

            if order is None:
                order = SortOrder.DESC
            query = self._apply_sorting(query, sort_by, order)

            result = await db.execute(query.offset(skip).limit(limit))
            records = result.unique().scalars().all()

            for r in records:
                history = await comment_service.get_for_owner(db, owner_type="nitrogen_purging", owner_id=r.id)
                r.comments = history
                r.last_remark = history[-1].text if history else None
                r.remarks = next(
                    (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.CONTRACTOR),
                    None
                )
                await self._load_documents(db, r)

            return records
        except Exception as e:
            logger.error(f"Failed to list nitrogen purging records: {str(e)}", exc_info=True)
            raise

    async def _send_status_notification(
            self,
            db: AsyncSession,
            nitrogen_purging: NitrogenPurging,
            old_status_id: int,
            new_status_id: int,
            site: Site,
            actor_id: int
    ) -> None:
        if old_status_id == new_status_id:
            return

        try:
            from app.modules.users.models import User
            from app.modules.tpi_engineers.models import TpiEngineer
            from app.modules.projects.models import Project

            project_query = select(Site).where(Site.id == site.id).options(
                selectinload(Site.project).selectinload(Project.asset),
                selectinload(Site.project).selectinload(Project.tpi_engineer).selectinload(TpiEngineer.user)
            )
            site_obj = (await db.execute(project_query)).scalar_one_or_none()

            if not site_obj or not site_obj.project:
                return

            project = site_obj.project
            context = {
                "asset": project.asset.asset_name if project.asset else "N/A",
                "project_id": str(project.project_id),
                "site_id": str(site_obj.site_id),
                "date": datetime.now().strftime("%d-%m-%Y")
            }

            contractor_user = None
            if nitrogen_purging.created_by:
                c_query = select(User).where(User.id == nitrogen_purging.created_by).options(
                    selectinload(User.contractor))
                contractor_user = (await db.execute(c_query)).scalar_one_or_none()

            tpi_user = None
            if project.tpi_engineer and project.tpi_engineer.user:
                tpi_user = project.tpi_engineer.user
                tpi_user.mobile_number = project.tpi_engineer.mobile_number

            current_actor_user = await db.get(User, actor_id)

            async def notify(user, role, key_suffix):
                if not user: return

                template_key = f"NITROGEN_{key_suffix}"
                mobile = None

                if role == "CONTRACTOR" and hasattr(user, 'contractor') and user.contractor:
                    mobile = user.contractor.mobile_number
                elif role == "TPI_ENGINEER" and hasattr(user, 'mobile_number'):
                    mobile = user.mobile_number

                await NotificationOrchestrator.notify(
                    db=db,
                    template_key=template_key,
                    recipients=[{
                        "user_id": user.id, "role": role,
                        "mobile": normalize_mobile_for_sms(mobile), "email": user.email
                    }],
                    context=context, project_id=project.id, site_id=site.id
                )

            if new_status_id == 5:
                await notify(contractor_user, "CONTRACTOR", "SUBMITTED_ACTOR")
                await notify(tpi_user, "TPI_ENGINEER", "SUBMITTED_RECEIVER")
            elif new_status_id == 9:
                await notify(current_actor_user, "TPI_ENGINEER", "APPROVED_ACTOR")
                await notify(contractor_user, "CONTRACTOR", "APPROVED_RECEIVER")
            elif new_status_id == 6:
                await notify(current_actor_user, "TPI_ENGINEER", "REWORK_ACTOR")
                await notify(contractor_user, "CONTRACTOR", "REWORK_RECEIVER")
            elif new_status_id == 7:
                await notify(contractor_user, "CONTRACTOR", "RESUBMITTED_ACTOR")
                await notify(tpi_user, "TPI_ENGINEER", "RESUBMITTED_RECEIVER")

        except Exception as e:
            logger.error(
                f"Notification failed for nitrogen_purging {nitrogen_purging.id}: {str(e)}",
                exc_info=True
            )


purging_service = NitrogenPurgingService(NitrogenPurging)
 