from __future__ import annotations
import logging
from datetime import date, datetime
from typing import Any, Optional, List
from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload
from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import DBAPIError

from app.modules.common.base_service import BaseService
from app.core.enums import UserRole
from app.modules.comments.service import service as comment_service
from app.modules.comments.schemas import CommentCreate
from app.modules.sites.models import Site
from app.modules.notifications.orchestrator import NotificationOrchestrator, normalize_mobile_for_sms
from app.modules.common.site_auth import assert_site_access, assert_project_activity_write_allowed
from app.modules.reviews.validators import assert_rework_resubmission_valid

from .models import Commissioning
from .schemas import CommissioningUpdate
from ..documents.models import Document
from ..documents.schemas import DocumentOut

logger = logging.getLogger(__name__)


class CommissioningService(BaseService[Commissioning, Any, CommissioningUpdate]):
    """
    Commissioning lifecycle management with PESO validation and notifications.

    Status Flow:
    3 (Draft) → 5 (Submitted to TPI) → 9 (Approved) → 13 (Submitted to EO) → 10 (Completed)
    Rework Path: 6 (Sent for Rework) → 7 (Rework Submitted) → back to review
    """

    def _validate_pressure(self, value, field_name, max_value=None):
        if value is None:
            return
        try:
            from decimal import Decimal, InvalidOperation
            val_decimal = Decimal(str(value))
        except InvalidOperation:
            raise HTTPException(400, f"Invalid number format for {field_name}.")
        if val_decimal <= 0 or (max_value is not None and val_decimal > max_value) or val_decimal.as_tuple().exponent < -2:
            raise HTTPException(400, f"{field_name} must be > 0{f', ≤ {max_value}' if max_value else ''}, and have up to 2 decimal places")

    def _apply_eager_loading(self, query):
        """Eager load relationships to prevent N+1 queries."""
        return query.options(
            joinedload(self.model.status),
            joinedload(self.model.site).joinedload(Site.project)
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

    async def _load_documents(self, db: AsyncSession, commissioning: Commissioning):
        """Load and categorize document attachments using robust path/filename matching."""
        try:
            import re
            result = await db.execute(
                select(Document)
                .where(
                    Document.owner_type == "commissioning",
                    Document.owner_id == commissioning.id,
                    Document.is_deleted == 0
                )
            )
            documents = result.scalars().all()

            # Sanitization helper: handles the "(1)" -> "__1_" issue and case sensitivity
            def sanitize(s: str) -> str:
                if not s: return ""
                # Replace any non-alphanumeric char (except dots/hyphens) with underscore
                return re.sub(r'[^a-zA-Z0-9._-]', '_', s.lower())

            # Prepare sanitized keys from the JSON columns
            image_keys = [sanitize(k) for k in self._extract_keys(commissioning.image_keys)]
            meter_image_keys = [sanitize(k) for k in self._extract_keys(commissioning.meter_image_keys)]
            report_keys = [sanitize(k) for k in self._extract_keys(commissioning.report_keys)]

            image_documents = []
            meter_image_documents = []
            report_documents = []

            for doc in documents:
                if not doc.file_key:
                    continue

                # Prepare the DB strings for matching
                db_key_sanitized = sanitize(doc.file_key)
                db_name_sanitized = sanitize(doc.file_name)

                # --- RULE 1: PDF ENFORCEMENT ---
                # A PDF in Commissioning should ALWAYS go to reports, regardless of key matching
                if doc.file_type == "application/pdf" or doc.file_name.lower().endswith(".pdf"):
                    report_documents.append(DocumentOut.model_validate(doc))
                    continue

                # --- RULE 2: METER IMAGE MATCHING (Priority) ---
                # Match if key is part of path OR part of filename
                is_meter = any(k in db_key_sanitized or k in db_name_sanitized for k in meter_image_keys)
                if is_meter:
                    meter_image_documents.append(DocumentOut.model_validate(doc))
                    continue

                # --- RULE 3: REPORT MATCHING (Fallback for non-PDF reports) ---
                is_report = any(k in db_key_sanitized or k in db_name_sanitized for k in report_keys)
                if is_report:
                    report_documents.append(DocumentOut.model_validate(doc))
                    continue

                # --- RULE 4: SPECIFIC IMAGE MATCHING ---
                is_image = any(k in db_key_sanitized or k in db_name_sanitized for k in image_keys)
                if is_image:
                    image_documents.append(DocumentOut.model_validate(doc))
                    continue

                # --- RULE 5: ABSOLUTE FALLBACK ---
                # If nothing matched but it's an image, put it in photos
                image_documents.append(DocumentOut.model_validate(doc))

            commissioning.image_documents = image_documents
            commissioning.meter_image_documents = meter_image_documents
            commissioning.report_documents = report_documents

        except Exception as e:
            logger.error(f"Failed to load documents for commissioning {commissioning.id}: {str(e)}", exc_info=True)
            commissioning.image_documents = []
            commissioning.meter_image_documents = []
            commissioning.report_documents = []

    async def get_by_site_id(self, db: AsyncSession, *, site_id: int) -> Commissioning | None:
        """Get unique commissioning record for a site."""
        query = self._apply_eager_loading(select(self.model)).where(
            self.model.site_id == site_id,
            self.model.is_deleted == 0
        )
        result = await db.execute(query)
        obj = result.unique().scalars().first()
        if obj:
            await self._load_documents(db, obj)
        return obj

    async def get_by_site_and_date(self, db: AsyncSession, *, site_id: int, activity_date) -> Commissioning | None:
        """Get commissioning record for a site and date, including soft-deleted (for upsert)."""
        query = self._apply_eager_loading(select(self.model)).where(
            self.model.site_id == site_id,
            self.model.activity_date == activity_date
        )
        result = await db.execute(query)
        return result.unique().scalars().first()

    async def get_with_history(self, db: AsyncSession, pk_id: int) -> Commissioning | None:
        """Fetch record with comment history and contractor remarks."""
        obj = await self.get(db, pk_id=pk_id, with_relations=True)
        if obj:
            history = await comment_service.get_for_owner(db, owner_type="commissioning", owner_id=pk_id)
            obj.comments = history
            obj.last_remark = history[-1].text if history else None
            
            # Get last remark from contractor only
            obj.remarks = next(
                (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.CONTRACTOR),
                None
            )
            
            await self._load_documents(db, obj)

            project_peso = obj.site.project.peso_doc_path
            obj.is_peso_approved = bool(project_peso and project_peso.strip())

            obj.image_keys = obj.image_keys or []
            obj.meter_image_keys = obj.meter_image_keys or []
            obj.report_keys = obj.report_keys or []

        return obj

    async def create_or_update_commissioning(
            self,
            db: AsyncSession,
            *,
            site_id: int,
            obj_in: CommissioningUpdate,
            actor_id: int
    ) -> Commissioning:
        logger.info(f"Commissioning operation started for site {site_id}")

        new_status_id = 3
        try:
            site_query = select(Site).options(joinedload(Site.project)).where(Site.id == site_id)
            site_res = await db.execute(site_query)
            site_obj = site_res.scalar_one_or_none()

            if not site_obj or not site_obj.project:
                raise HTTPException(404, "Parent project not found")

            project = site_obj.project

            await assert_site_access(db, actor_id=actor_id, site_id=site_id, project=project)

            db_has_peso_file = bool(project.peso_doc_path and project.peso_doc_path.strip())
            is_peso_applicable = project.project_details.get('is_peso_applicable', False)

            assert_project_activity_write_allowed(
                project=project,
                is_final_submit=obj_in.is_final_submit,
                activity_date=obj_in.activity_date,
            )

            # Check if commissioning is already completed for this site
            commissioning_check = select(Commissioning.id).where(
                Commissioning.site_id == site_id,
                Commissioning.status_id.in_([9, 10, 13])  # Approved, Completed, Submitted to EO
            ).limit(1)
            if await db.scalar(commissioning_check):
                raise HTTPException(400, "Commissioning has already been completed for this site.")

            # PESO validation: Only required if is_peso_applicable is True
            if is_peso_applicable:
                # When PESO is applicable, document must exist and user must acknowledge it
                if not db_has_peso_file:
                    logger.error(f"PESO document missing for project {project.project_id} where PESO is applicable")
                    raise HTTPException(400, "PESO document verification failed - document not found in system")
                
                if not obj_in.is_peso_approved:
                    raise HTTPException(400, "You must acknowledge the PESO approval document before proceeding")
            else:
                # When PESO is not applicable, skip the acknowledgment requirement
                # Force is_peso_approved to False since there's no PESO document
                pass

            # Validate previous activity: Pneumatic Test must be Approved (9)
            from app.modules.pneumatic_test.models import PneumaticTest
            
            prev_activity_query = select(PneumaticTest).where(
                PneumaticTest.site_id == site_id,
                PneumaticTest.status_id == 9,
                PneumaticTest.is_deleted == 0
            )
            prev_activity = await db.scalar(prev_activity_query)
            if not prev_activity:
                raise HTTPException(400, "Pneumatic Test activity must be Approved before Commissioning.")

            db_obj = await self.get_by_site_and_date(db, site_id=site_id, activity_date=obj_in.activity_date)

            if not db_obj:
                logger.info(f"Step 1: No record found for site {site_id} on {obj_in.activity_date}. Creating new.")
                db_obj = Commissioning(site_id=site_id, status_id=3, created_by=actor_id, is_deleted=0)
                db.add(db_obj)
            elif db_obj.is_deleted == 1:
                logger.info(f"Step 1: Reactivating soft-deleted commissioning record ID {db_obj.id}.")
                db_obj.is_deleted = 0
            else:
                logger.info(f"Step 1: Overwriting existing commissioning record ID {db_obj.id}.")
                if db_obj.status_id in [9, 10, 13]:
                    raise HTTPException(400, "Failed to save Commissioning record. The record has been approved or completed and no further edits are allowed.")
                if db_obj.status_id in [4, 5, 7, 28] and obj_in.is_final_submit:
                    raise HTTPException(400, "Failed to save Commissioning record. The record is currently under review. You cannot resubmit until TPI sends it back for rework.")

            old_status_id = db_obj.status_id
            update_data = obj_in.model_dump(exclude_unset=True,
                                            exclude={"remarks", "is_final_submit", "is_peso_approved"})

            await assert_rework_resubmission_valid(
                db,
                old_status_id=old_status_id,
                is_final_submit=obj_in.is_final_submit,
                obj_in_remarks=obj_in.remarks,
                db_obj=db_obj,
                update_data=update_data,
                owner_type="commissioning",
                owner_id=db_obj.id,
            )

            for field, value in update_data.items():
                if hasattr(db_obj, field):
                    setattr(db_obj, field, value)
            # Normalize key fields to flat lists regardless of incoming format (dict or list)
            db_obj.image_keys = self._extract_keys(db_obj.image_keys)
            db_obj.meter_image_keys = self._extract_keys(db_obj.meter_image_keys)
            db_obj.report_keys = self._extract_keys(db_obj.report_keys)

            if obj_in.is_final_submit:
                new_status_id = 28 if db_obj.status_id == 27 else 5
                db_obj.status_id = new_status_id
            else:
                if db_obj.status_id != 27:
                    db_obj.status_id = 3
                new_status_id = db_obj.status_id

            db_obj.updated_by = actor_id
            db_obj.oem_vendor_radio = obj_in.oem_vendor_radio
            db_obj.oem_vendor_name = obj_in.oem_vendor_name if obj_in.oem_vendor_radio else None

            if obj_in.remarks:
                await db.flush()
                history = await comment_service.get_for_owner(db, owner_type="commissioning", owner_id=db_obj.id)
                create_new = True
                if history:
                    last = history[-1]
                    if db_obj.status_id == 3 and last.created_by == actor_id:
                        last.text = obj_in.remarks
                        create_new = False
                    elif last.text == obj_in.remarks:
                        create_new = False
                if create_new:
                    await comment_service.create(db, actor_id=actor_id,
                                                 obj_in=CommentCreate(text=obj_in.remarks, owner_type="commissioning",
                                                                      owner_id=db_obj.id))

            await self._send_status_notification(db, db_obj, old_status_id, new_status_id, site_obj, actor_id)
            await db.commit()
            return await self.get_with_history(db, pk_id=db_obj.id)

        except HTTPException:
            await db.rollback()
            raise
        except ValidationError as ve:
            await db.rollback()
            # Extract field-level messages from Pydantic and return as 422
            errors = [
                {"field": " -> ".join(str(loc) for loc in err["loc"]), "message": err["msg"]}
                for err in ve.errors()
            ]
            raise HTTPException(status_code=422, detail=errors)
        except DBAPIError as e:
            logger.error("Numeric overflow in commissioning data: %s", e)
            raise HTTPException(status_code=400, detail="One or more input values exceed the allowed limits.")
        except Exception as e:
            await db.rollback()
            logger.exception(f"Commissioning operation failed for site {site_id}")
            raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again later.")

    async def list_records(
            self,
            db: AsyncSession,
            *,
            site_id: Optional[int] = None,
            activity_date: Optional[date] = None,
            skip: int = 0,
            limit: int = 100,
            sort_by: Optional[str] = "activity_date",
            order: Optional[Any] = None
    ) -> List[Commissioning]:
        """List commissioning records with last remark summary."""
        try:
            from app.modules.common.base_service import SortOrder

            query = select(self.model).options(
                joinedload(self.model.status),
                joinedload(self.model.site)
            ).where(self.model.is_deleted == 0)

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
                history = await comment_service.get_for_owner(db, owner_type="commissioning", owner_id=r.id)
                r.comments = history
                r.last_remark = history[-1].text if history else None
                r.remarks = next(
                    (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.CONTRACTOR),
                    None
                )
                await self._load_documents(db, r)

            return records

        except Exception as e:
            logger.error(f"Failed to list commissioning records: {str(e)}", exc_info=True)
            raise HTTPException(500, "Failed to retrieve commissioning records")

    async def _send_status_notification(
            self,
            db: AsyncSession,
            commissioning: Commissioning,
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
            from app.core.enums import UserRole

            project_query = select(Site).where(Site.id == site.id).options(
                selectinload(Site.project).selectinload(Project.asset),
                selectinload(Site.project).selectinload(Project.tpi_engineer).selectinload(TpiEngineer.user)
            )
            site_obj = (await db.execute(project_query)).scalar_one_or_none()
            if not site_obj or not site_obj.project: return

            project = site_obj.project
            context = {
                "asset": project.asset.asset_name if project.asset else "N/A",
                "project_id": str(project.project_id),
                "site_id": str(site_obj.site_id),
                "date": datetime.now().strftime("%d-%m-%Y")
            }

            contractor_user = None
            if commissioning.created_by:
                c_query = select(User).where(User.id == commissioning.created_by).options(selectinload(User.contractor))
                contractor_user = (await db.execute(c_query)).scalar_one_or_none()

            tpi_user = None
            if project.tpi_engineer and project.tpi_engineer.user:
                tpi_user = project.tpi_engineer.user
                tpi_user.mobile_number = project.tpi_engineer.mobile_number

            current_actor_user = await db.get(User, actor_id)

            async def notify(user, role, key_suffix):
                if not user: return
                template_key = f"COMMISSIONING_{key_suffix}"
                mobile = None
                if role == "CONTRACTOR" and hasattr(user, 'contractor') and user.contractor:
                    mobile = user.contractor.mobile_number
                elif role == "TPI_ENGINEER" and hasattr(user, 'mobile_number'):
                    mobile = user.mobile_number
                await NotificationOrchestrator.notify(
                    db=db, template_key=template_key,
                    recipients=[{"user_id": user.id, "role": role, "mobile": normalize_mobile_for_sms(mobile),
                                 "email": user.email}],
                    context=context, project_id=project.id, site_id=site.id
                )

            if new_status_id == 5:
                await notify(contractor_user, "CONTRACTOR", "SUBMITTED_ACTOR")
                await notify(tpi_user, "TPI_ENGINEER", "SUBMITTED_RECEIVER")

            elif new_status_id == 9 and old_status_id in [5, 7, 28, 26, 13]:  # Covers both TPI and EO approvals
                if current_actor_user and current_actor_user.role == UserRole.TPI_ENGINEER:
                    await notify(current_actor_user, "TPI_ENGINEER", "APPROVED_TPI_ACTOR")
                    await notify(contractor_user, "CONTRACTOR", "APPROVED_TPI_RECEIVER")
                    # Also notify EO per Row 43
                    eo_users_res = await db.execute(select(User).where(User.role == UserRole.BPCL_ENGINEER))
                    for eo in eo_users_res.scalars():
                        await notify(eo, "BPCL_ENGINEER", "APPROVED_TPI_RECEIVER")
                elif current_actor_user and current_actor_user.role == UserRole.BPCL_ENGINEER:
                    await notify(current_actor_user, "BPCL_ENGINEER", "APPROVED_EO_ACTOR")
                    await notify(contractor_user, "CONTRACTOR", "APPROVED_EO_RECEIVER")
                    await notify(tpi_user, "TPI_ENGINEER", "APPROVED_EO_RECEIVER")
                    # Notify TM, Supervisor, O&M... (Rows 50-52)

            elif new_status_id == 27:
                await notify(current_actor_user, str(current_actor_user.role), "REWORK_ACTOR")
                await notify(contractor_user, "CONTRACTOR", "REWORK_RECEIVER")

            elif new_status_id == 28:
                await notify(contractor_user, "CONTRACTOR", "RESUBMITTED_ACTOR")
                await notify(tpi_user, "TPI_ENGINEER", "RESUBMITTED_RECEIVER")

        except Exception as e:
            logger.error(f"Notification failed for commissioning {commissioning.id}: {str(e)}", exc_info=True)


commissioning_service = CommissioningService(Commissioning)