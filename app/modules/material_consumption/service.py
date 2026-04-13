from __future__ import annotations
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, Select, desc
from sqlalchemy.orm import selectinload
from typing import List, Optional
from datetime import datetime
import logging

from app.modules.common.base_service import BaseService
from app.modules.comments.service import service as comment_service
from app.modules.comments.schemas import CommentCreate
from app.modules.comments.models import Comment
from app.modules.notifications.orchestrator import NotificationOrchestrator, normalize_mobile_for_sms

from .models import MaterialConsumption
from .schemas import MaterialConsumptionCreate, MaterialConsumptionUpdate, MaterialConsumptionBulk

logger = logging.getLogger(__name__)


class MaterialConsumptionService(
    BaseService[MaterialConsumption, MaterialConsumptionCreate, MaterialConsumptionUpdate]
):
    """
    Material consumption lifecycle management with multi-channel notifications.

    Status Flow:
    4 (Submitted) → 9 (Approved) or 12 (Rejected)
    """

    def _apply_eager_loading(self, query: Select) -> Select:
        """Apply eager loading to avoid N+1 queries."""
        query = super()._apply_eager_loading(query)
        return query.options(
            selectinload(self.model.tpi_engineer),
            selectinload(self.model.asset_type),
            selectinload(self.model.status)
        )

    async def create_bulk(
            self,
            db: AsyncSession,
            *,
            obj_in: MaterialConsumptionBulk,
            actor_id: Optional[int],
            commit: bool = True
    ) -> List[MaterialConsumption]:
        """Create multiple material consumption records from bulk submission."""
        if not obj_in.material_details:
            logger.warning("Bulk create called with empty material_details")
            return []

        records = []

        try:
            for material in obj_in.material_details:
                create_schema = MaterialConsumptionCreate(
                    start_date=obj_in.start_date,
                    end_date=obj_in.end_date,
                    tpi_id=obj_in.tpi_id,
                    asset_type_id=obj_in.asset_type_id,
                    material_name=material.material_name,
                    quantity=material.quantity,
                    uom=material.uom,
                    status_id=4,
                    remarks=obj_in.remarks,
                    bulk_upload=obj_in.bulk_upload
                )

                record = await self.create(
                    db,
                    obj_in=create_schema,
                    actor_id=actor_id,
                    commit=False
                )
                records.append(record)

            if commit:
                await db.commit()

                if records and records[0].tpi_id:
                    await self._send_bulk_submission_notification(db, records[0])

            logger.info(f"Bulk created {len(records)} material consumption records")
            return records

        except Exception as e:
            logger.error(f"Bulk create failed: {str(e)}", exc_info=True)
            await db.rollback()
            raise

    async def get_by_tpi_and_date_range(
            self,
            db: AsyncSession,
            *,
            tpi_id: int,
            start_date,
            end_date
    ) -> List[MaterialConsumption]:
        """Get material consumption records for TPI within date range."""
        try:
            query = select(self.model).where(
                self.model.tpi_id == tpi_id,
                self.model.start_date >= start_date,
                self.model.end_date <= end_date,
                self.model.is_deleted == 0
            )
            result = await db.execute(query)
            return result.scalars().all()
        except Exception as e:
            logger.error(f"Failed to get records by TPI and date range: {str(e)}", exc_info=True)
            raise

    async def get_by_status(
            self,
            db: AsyncSession,
            *,
            status_id: int,
            skip: int = 0,
            limit: int = 100
    ) -> List[MaterialConsumption]:
        """Get material consumption records by status with pagination."""
        try:
            query = select(self.model).where(
                self.model.status_id == status_id,
                self.model.is_deleted == 0
            ).offset(skip).limit(limit)

            query = self._apply_eager_loading(query)
            result = await db.execute(query)
            return result.unique().scalars().all()
        except Exception as e:
            logger.error(f"Failed to get records by status: {str(e)}", exc_info=True)
            raise

    async def update_status(
            self,
            db: AsyncSession,
            *,
            pk_id: int,
            status_id: int,
            actor_id: Optional[int]
    ) -> MaterialConsumption | None:
        """Update status and trigger notifications."""
        try:
            db_obj = await self.get(db, pk_id=pk_id)
            if not db_obj:
                logger.warning(f"Material consumption {pk_id} not found for status update")
                return None

            old_status_id = db_obj.status_id
            db_obj.status_id = status_id
            db_obj.updated_by = actor_id

            await db.flush()

            await self._send_status_notification(db, db_obj, old_status_id, status_id)

            return db_obj
        except Exception as e:
            logger.error(f"Status update failed for material_consumption {pk_id}: {str(e)}", exc_info=True)
            raise

    async def update_status_bulk(
            self,
            db: AsyncSession,
            *,
            pk_ids: List[int],
            status_id: int,
            actor_id: Optional[int],
            remarks: Optional[str] = None,
    ) -> List[MaterialConsumption]:
        """Update status for multiple records with optional remarks."""
        if not pk_ids:
            logger.warning("Bulk status update called with empty pk_ids")
            return []

        try:
            query = select(self.model).where(
                self.model.id.in_(pk_ids),
                self.model.is_deleted == 0
            )

            result = await db.execute(query)
            records = result.scalars().all()

            if not records:
                logger.warning(f"No records found for bulk status update: {pk_ids}")
                return []

            for obj in records:
                old_status_id = obj.status_id
                obj.status_id = status_id
                obj.updated_by = actor_id

                if remarks:
                    await comment_service.create(
                        db,
                        actor_id=actor_id,
                        obj_in=CommentCreate(
                            text=remarks,
                            owner_type="material_consumption",
                            owner_id=obj.id,
                        ),
                    )

                await self._send_status_notification(db, obj, old_status_id, status_id)

            await db.flush()
            logger.info(f"Bulk updated {len(records)} material consumption records to status {status_id}")
            return records

        except Exception as e:
            logger.error(f"Bulk status update failed: {str(e)}", exc_info=True)
            raise

    async def get_multi_by_bulk_flag(
            self,
            db: AsyncSession,
            *,
            bulk_upload: bool,
            skip: int = 0,
            limit: int = 100,
            with_relations: bool = False,
            current_user=None
    ):
        """Get records by bulk flag with role-based filtering and latest remarks."""
        try:
            from app.core.enums import UserRole

            query = select(self.model).where(
                self.model.bulk_upload == bulk_upload,
                self.model.is_deleted == 0
            )

            if current_user:
                if current_user.role == UserRole.CONTRACTOR:
                    query = query.where(self.model.created_by == current_user.id)
                elif current_user.role == UserRole.TPI_ENGINEER:
                    if current_user.tpi_engineer:
                        query = query.where(self.model.tpi_id == current_user.tpi_engineer.id)
                    else:
                        logger.warning(f"TPI_ENGINEER user {current_user.id} has no tpi_engineer profile")
                        return []

            if with_relations:
                query = self._apply_eager_loading(query)

            query = query.offset(skip).limit(limit)
            result = await db.execute(query)
            records = result.unique().scalars().all()

            if not records:
                return []

            material_ids = [mc.id for mc in records]
            comment_query = (
                select(Comment)
                .where(
                    Comment.owner_type == "material_consumption",
                    Comment.owner_id.in_(material_ids),
                    Comment.is_deleted == 0
                )
                .order_by(Comment.owner_id, desc(Comment.created_date))
            )

            comment_result = await db.execute(comment_query)
            comments = comment_result.scalars().all()

            comment_map: dict[int, str] = {}
            for comment in comments:
                if comment.owner_id not in comment_map:
                    comment_map[comment.owner_id] = comment.text

            for mc in records:
                mc.remarks = comment_map.get(mc.id, "") or ""

            return records

        except Exception as e:
            logger.error(f"Failed to get records by bulk flag: {str(e)}", exc_info=True)
            raise

    async def _send_bulk_submission_notification(
            self,
            db: AsyncSession,
            sample_record: MaterialConsumption
    ) -> None:
        """Send notification when bulk materials are submitted."""
        try:
            from app.modules.tpi_engineers.models import TpiEngineer

            query = select(MaterialConsumption).where(
                MaterialConsumption.id == sample_record.id
            ).options(
                selectinload(MaterialConsumption.tpi_engineer).selectinload(TpiEngineer.user),
                selectinload(MaterialConsumption.asset_type)
            )
            result = await db.execute(query)
            mc = result.scalar_one_or_none()

            if not mc or not mc.tpi_engineer or not mc.tpi_engineer.user:
                return

            context = {
                "asset": mc.asset_type.name if mc.asset_type else "N/A",
                "date": datetime.now().strftime("%d-%m-%Y")
            }

            await NotificationOrchestrator.notify(
                db=db,
                template_key="MATERIAL_SUBMITTED",
                recipients=[{
                    "user_id": mc.tpi_engineer.user_id,
                    "role": "TPI_ENGINEER",
                    "mobile": normalize_mobile_for_sms(mc.tpi_engineer.mobile_number),
                    "email": mc.tpi_engineer.user.email
                }],
                context=context
            )

        except Exception as e:
            logger.error(f"Failed to send bulk submission notification: {str(e)}", exc_info=True)

    async def _send_status_notification(
            self,
            db: AsyncSession,
            material_consumption: MaterialConsumption,
            old_status_id: int,
            new_status_id: int
    ) -> None:
        """
        Send notifications based on status changes.

        Status 4: Submitted → Notify TPI
        Status 9: Approved → Notify Contractor
        Status 12: Rejected → Notify Contractor
        """
        if old_status_id == new_status_id:
            return

        try:
            from app.modules.tpi_engineers.models import TpiEngineer
            from app.modules.users.models import User

            query = select(MaterialConsumption).where(
                MaterialConsumption.id == material_consumption.id
            ).options(
                selectinload(MaterialConsumption.tpi_engineer).selectinload(TpiEngineer.user),
                selectinload(MaterialConsumption.asset_type)
            )
            result = await db.execute(query)
            mc = result.scalar_one_or_none()

            if not mc:
                return

            context = {
                "asset": mc.asset_type.name if mc.asset_type else "N/A",
                "date": datetime.now().strftime("%d-%m-%Y")
            }

            template_key = None
            recipients = []

            if new_status_id == 4:
                if mc.tpi_engineer and mc.tpi_engineer.user:
                    template_key = "MATERIAL_SUBMITTED"
                    recipients = [{
                        "user_id": mc.tpi_engineer.user_id,
                        "role": "TPI_ENGINEER",
                        "mobile": normalize_mobile_for_sms(mc.tpi_engineer.mobile_number),
                        "email": mc.tpi_engineer.user.email
                    }]

            elif new_status_id == 9:
                contractor_query = select(User).where(
                    User.id == mc.created_by
                ).options(selectinload(User.contractor))
                contractor_result = await db.execute(contractor_query)
                contractor_user = contractor_result.scalar_one_or_none()

                if contractor_user:
                    template_key = "MATERIAL_APPROVED"
                    contractor_profile = getattr(contractor_user, 'contractor', None)
                    mobile_raw = getattr(contractor_profile, 'mobile_number', None) if contractor_profile else None
                    recipients = [{
                        "user_id": contractor_user.id,
                        "role": str(contractor_user.role),
                        "mobile": normalize_mobile_for_sms(mobile_raw),
                        "email": contractor_user.email
                    }]

            elif new_status_id == 12:
                contractor_query = select(User).where(
                    User.id == mc.created_by
                ).options(selectinload(User.contractor))
                contractor_result = await db.execute(contractor_query)
                contractor_user = contractor_result.scalar_one_or_none()

                if contractor_user:
                    template_key = "MATERIAL_REJECTED"
                    contractor_profile = getattr(contractor_user, 'contractor', None)
                    mobile_raw = getattr(contractor_profile, 'mobile_number', None) if contractor_profile else None
                    recipients = [{
                        "user_id": contractor_user.id,
                        "role": str(contractor_user.role),
                        "mobile": normalize_mobile_for_sms(mobile_raw),
                        "email": contractor_user.email
                    }]

            if template_key and recipients:
                await NotificationOrchestrator.notify(
                    db=db,
                    template_key=template_key,
                    recipients=recipients,
                    context=context
                )
                logger.info(
                    f"Material consumption notification sent: {template_key}",
                    extra={
                        "material_consumption_id": mc.id,
                        "status_id": new_status_id
                    }
                )

        except Exception as e:
            logger.error(
                f"Notification failed for material_consumption {material_consumption.id}: {str(e)}",
                exc_info=True
            )


material_consumption_service = MaterialConsumptionService(MaterialConsumption)
 