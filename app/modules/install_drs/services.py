from __future__ import annotations
import logging
from datetime import date, datetime
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from sqlalchemy.orm import joinedload, selectinload
from fastapi import HTTPException

from app.modules.common.base_service import BaseService
from app.core.enums import UserRole
from app.modules.comments.service import service as comment_service
from app.modules.comments.schemas import CommentCreate
from app.modules.sites.models import Site
from app.modules.projects.models import Project
from app.modules.status.models import Status
from app.modules.notifications.orchestrator import NotificationOrchestrator, normalize_mobile_for_sms
from app.modules.common.site_auth import assert_site_access, assert_project_activity_write_allowed
from app.modules.reviews.validators import assert_rework_resubmission_valid
from .models import InstallDRS
from .schemas import InstallDRSUpdate
from ..documents.models import Document
from ..documents.schemas import DocumentOut

logger = logging.getLogger(__name__)


class InstallDRSService(BaseService[InstallDRS, Any, InstallDRSUpdate]):
    """
    DRS installation lifecycle management with grouped submissions.

    Status Flow:
    3 (Draft) → 4 (Internal Submit) → 5 (Submitted to TPI) → 9 (Approved) → 10 (Completed)
    Rework Path: 6 (Sent for Rework) → 7 (Rework Submitted) → back to review
    """

    def _apply_eager_loading(self, query):
        """Eager load relationships to prevent N+1 queries."""
        return query.options(
            joinedload(self.model.site),
            joinedload(self.model.status)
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

    async def _load_documents(self, db: AsyncSession, install_drs: InstallDRS):
        """Load and categorize document attachments by type."""
        try:
            result = await db.execute(
                select(Document)
                .where(
                    Document.owner_type == "install_drs",
                    Document.owner_id == install_drs.id,
                    Document.is_deleted == 0
                )
            )
            documents = result.scalars().all()

            image_keys = self._extract_keys(install_drs.image_keys)
            report_keys = self._extract_keys(install_drs.report_keys)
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

            install_drs.image_documents = image_documents
            install_drs.report_documents = report_documents

        except Exception as e:
            logger.error(f"Failed to load documents for install_drs {install_drs.id}: {str(e)}", exc_info=True)
            install_drs.image_documents = []
            install_drs.report_documents = []

    async def get_by_site_type_date(
            self,
            db: AsyncSession,
            *,
            site_id: int,
            sub_type: str,
            install_date: date
    ) -> InstallDRS | None:
        """Get install DRS by site, activity type, and date, including soft-deleted (for upsert)."""
        try:
            query = select(self.model).where(
                self.model.site_id == site_id,
                self.model.sub_activity_type == sub_type,
                self.model.installation_date == install_date
            )
            result = await db.execute(query)
            return result.scalars().first()
        except Exception as e:
            logger.error(f"Failed to get install_drs by site/type/date: {str(e)}", exc_info=True)
            raise

    async def get_with_history(self, db: AsyncSession, pk_id: int) -> InstallDRS | None:
        """Fetch record with comment history and contractor remarks."""
        try:
            obj = await self.get(db, pk_id=pk_id, with_relations=True)
            if obj:
                history = await comment_service.get_for_owner(db, owner_type="install_drs", owner_id=pk_id)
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
            logger.error(f"Failed to get install_drs with history {pk_id}: {str(e)}", exc_info=True)
            raise

    async def create_or_update_activity(
            self,
            db: AsyncSession,
            *,
            site_id: int,
            obj_in: InstallDRSUpdate,
            actor_id: int
    ) -> InstallDRS:
        """Atomic upsert with friendly validation messages, sequence enforcement, and precise audit trail management."""
        logger.info(f"Install DRS operation started - Site: {site_id}, Type: {obj_in.sub_activity_type}")

        try:
            # 1. Check if the work is already finalized (Approved or Completed)
            approved_check = select(self.model).where(
                self.model.site_id == site_id,
                self.model.sub_activity_type == obj_in.sub_activity_type,
                self.model.is_marked_completed == True,
                self.model.status_id.in_([9, 10, 13])
            ).limit(1)
            val = await db.scalar(approved_check)
            if val:
                status_obj = await db.get(Status, val.status_id)
                status_name = status_obj.status_name if status_obj else "Finalized"
                raise HTTPException(400, f"This activity is already '{status_name}'. No further edits are allowed.")

            # 2. Site/Project Context retrieval
            site_query = select(Site).where(Site.id == site_id).options(joinedload(Site.project))
            site_res = await db.execute(site_query)
            site_obj = site_res.scalar_one_or_none()
            if not site_obj or not site_obj.project:
                raise HTTPException(404, "Site or parent project not found.")

            # 3. Permissions check
            await assert_site_access(db, actor_id=actor_id, site_id=site_id, project=site_obj.project)
            assert_project_activity_write_allowed(project=site_obj.project, is_final_submit=obj_in.is_final_submit,
                                                  activity_date=obj_in.installation_date)

            """Enforce sequence: Civil work and Earthing must be Approved before DRS Installation can be submitted."""
            if obj_in.sub_activity_type == "DRS Installation" and obj_in.is_final_submit:
                prereq_stmt = select(self.model.sub_activity_type).where(
                    self.model.site_id == site_id, self.model.status_id == 9, self.model.is_deleted == 0
                )
                approved_lower = [a.lower().strip() for a in (await db.execute(prereq_stmt)).scalars().all() if a]
                missing = [m.title() for m in ["civil work", "earthing"] if m not in approved_lower]
                if missing:
                    raise HTTPException(400,
                                        f"Cannot submit Installation. Please ensure '{', '.join(missing)}' is Approved by the TPI first.")

            # 4. Fetch existing record or prepare for creation
            db_obj = await self.get_by_site_type_date(db, site_id=site_id, sub_type=obj_in.sub_activity_type,
                                                      install_date=obj_in.installation_date)

            if not db_obj:
                db_obj = InstallDRS(site_id=site_id, created_by=actor_id, is_deleted=0, is_active=1,
                                    is_marked_completed=False, image_keys=[], report_keys=[])
                db.add(db_obj)
            else:
                # Friendly message if record is already with TPI for review
                if db_obj.status_id in [4, 5, 7, 28]:
                    raise HTTPException(400,
                                        f"This activity is currently under review by the TPI. You cannot edit it at this time.")

            old_status_id = db_obj.status_id

            """Centralized check to ensure that something (data or remarks) has actually changed before allowing a resubmission."""
            await assert_rework_resubmission_valid(
                db,
                old_status_id=old_status_id,
                is_final_submit=obj_in.is_final_submit,
                obj_in_remarks=obj_in.remarks,
                db_obj=db_obj,
                update_data=obj_in.model_dump(exclude_unset=True, exclude={"remarks", "is_final_submit"}),
                owner_type="install_drs",
                owner_id=db_obj.id,
            )

            """Force a unique explanation for rework resubmissions to maintain a clean and helpful remark history."""
            if old_status_id == 6 and obj_in.is_final_submit:
                if not obj_in.remarks or not obj_in.remarks.strip():
                    raise HTTPException(400,
                                        "Please provide a remark explaining the corrections you have made for this rework.")

                history = await comment_service.get_for_owner(db, owner_type="install_drs", owner_id=db_obj.id)
                last_contractor_remark = next((c.text for c in reversed(history) if c.created_by == actor_id), None)
                if last_contractor_remark and obj_in.remarks.strip() == last_contractor_remark.strip():
                    raise HTTPException(400,
                                        "Your remark is identical to your previous submission. Please provide a new comment describing your updates.")

            # 5. Apply technical data updates
            db_obj.installation_date = obj_in.installation_date
            db_obj.sub_activity_type = obj_in.sub_activity_type
            db_obj.image_keys = self._extract_keys(obj_in.image_keys) if obj_in.image_keys else db_obj.image_keys
            db_obj.report_keys = self._extract_keys(obj_in.report_keys) if obj_in.report_keys else db_obj.report_keys
            db_obj.is_marked_completed = obj_in.is_marked_completed
            db_obj.updated_by = actor_id

            # 6. Workflow Status Automation
            new_status_id = 3
            if obj_in.is_final_submit:
                if db_obj.is_marked_completed:
                    new_status_id = 7 if old_status_id == 6 else 5
                else:
                    new_status_id = 4
            elif old_status_id == 6:
                new_status_id = 6

            db_obj.status_id = new_status_id

            # 7. Automate grouped submission for partial records
            if new_status_id == 5:
                await db.execute(update(InstallDRS).where(InstallDRS.site_id == site_id,
                                                          InstallDRS.sub_activity_type == obj_in.sub_activity_type,
                                                          InstallDRS.status_id.in_([3, 4])).values(status_id=5,
                                                                                                   updated_by=actor_id))

            """Persistent remark management: Ensures final submissions always create new audit entries while allowing drafts to be updated."""
            if obj_in.remarks:
                await db.flush()
                history_after = await comment_service.get_for_owner(db, owner_type="install_drs", owner_id=db_obj.id)
                create_new = True
                if history_after:
                    last = history_after[-1]
                    # Logic: Only overwrite if saving a DRAFT (Status 3 or 6). If SUBMITTING, always create a NEW entry.
                    if not obj_in.is_final_submit and last.created_by == actor_id and old_status_id in [3, 6]:
                        last.text = obj_in.remarks
                        create_new = False
                    elif last.text == obj_in.remarks:
                        create_new = False

                if create_new:
                    await comment_service.create(db, actor_id=actor_id,
                                                 obj_in=CommentCreate(text=obj_in.remarks, owner_type="install_drs",
                                                                      owner_id=db_obj.id))

            await self._send_status_notification(db, db_obj, old_status_id, new_status_id, site_obj, actor_id)
            await db.commit()
            return await self.get_with_history(db, pk_id=db_obj.id)

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            logger.error(f"Logic failure in Install DRS: {str(e)}")
            raise HTTPException(500, "An unexpected internal error occurred while processing your request.")

    async def list_activities(
            self,
            db: AsyncSession,
            *,
            site_id: int,
            skip: int = 0,
            limit: int = 100
    ) -> list[InstallDRS]:
        """List install DRS records with last remark summary."""
        try:
            query = self._apply_eager_loading(select(self.model)).where(
                self.model.site_id == site_id,
                self.model.is_deleted == 0
            ).order_by(self.model.installation_date.desc()).offset(skip).limit(limit)

            result = await db.execute(query)
            records = result.unique().scalars().all()

            for r in records:
                history = await comment_service.get_for_owner(db, owner_type="install_drs", owner_id=r.id)
                r.comments = history
                r.last_remark = history[-1].text if history else None
                r.remarks = next(
                    (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.CONTRACTOR),
                    None
                )
                await self._load_documents(db, r)

            return list(records)
        except Exception as e:
            logger.error(f"Failed to list install DRS records: {str(e)}", exc_info=True)
            raise

    async def _send_status_notification(
            self,
            db: AsyncSession,
            install_drs: InstallDRS,
            old_status_id: int,
            new_status_id: int,
            site: Site,
            actor_id: int
    ) -> None:
        """
        Send notifications on install DRS status changes for Civil, DRS Install, and Earthing.
        """
        if old_status_id == new_status_id:
            return

        try:
            from app.modules.users.models import User
            from app.modules.tpi_engineers.models import TpiEngineer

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

            # 1. Dynamically determine the template prefix
            type_map = {
                "Civil work": "CIVIL",
                "DRS Installation": "DRS",
                "Earthing": "EARTHING"
            }
            prefix = type_map.get(install_drs.sub_activity_type)
            if not prefix:
                logger.warning(
                    f"Unknown sub_activity_type for InstallDRS notification: {install_drs.sub_activity_type}")
                return

            # 2. Identify the Contractor (Creator) and TPI (Assignee)
            contractor_user = None
            if install_drs.created_by:
                c_query = select(User).where(User.id == install_drs.created_by).options(selectinload(User.contractor))
                contractor_user = (await db.execute(c_query)).scalar_one_or_none()

            tpi_user = None
            if project.tpi_engineer:
                tpi = project.tpi_engineer
                if tpi.user:
                    tpi_user = tpi.user
                    tpi_user.mobile_number = tpi.mobile_number

            # Helper function to prevent code repetition
            async def notify(user, role, key_suffix):
                if not user: return

                template_key = f"{prefix}_{key_suffix}"

                mobile = None
                if role == "CONTRACTOR" and hasattr(user, 'contractor') and user.contractor:
                    mobile = user.contractor.mobile_number
                elif role == "TPI_ENGINEER" and hasattr(user, 'mobile_number'):
                    mobile = user.mobile_number

                await NotificationOrchestrator.notify(
                    db=db,
                    template_key=template_key,
                    recipients=[{
                        "user_id": user.id,
                        "role": role,
                        "mobile": normalize_mobile_for_sms(mobile),
                        "email": user.email
                    }],
                    context=context,
                    project_id=project.id,
                    site_id=site.id
                )

            # 3. Trigger notifications based on status change

            # SUBMITTED (e.g., Row 7)
            if new_status_id == 5:
                await notify(contractor_user, "CONTRACTOR", "SUBMITTED_ACTOR")
                await notify(tpi_user, "TPI_ENGINEER", "SUBMITTED_RECEIVER")

            # APPROVED (e.g., Row 10)
            elif new_status_id == 9:
                # Here, the TPI is the Actor, Contractor is the Receiver
                await notify(tpi_user, "TPI_ENGINEER", "APPROVED_ACTOR")
                await notify(contractor_user, "CONTRACTOR", "APPROVED_RECEIVER")

            # REWORK (e.g., Row 13)
            elif new_status_id == 6:
                # TPI is Actor, Contractor is Receiver
                await notify(tpi_user, "TPI_ENGINEER", "REWORK_ACTOR")
                await notify(contractor_user, "CONTRACTOR", "REWORK_RECEIVER")

            # RESUBMITTED (e.g., Row 19)
            elif new_status_id == 7:
                await notify(contractor_user, "CONTRACTOR", "RESUBMITTED_ACTOR")
                await notify(tpi_user, "TPI_ENGINEER", "RESUBMITTED_RECEIVER")

        except Exception as e:
            logger.error(
                f"Notification failed for install_drs {install_drs.id}: {str(e)}",
                exc_info=True
            )
service = InstallDRSService(InstallDRS)
 