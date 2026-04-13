from __future__ import annotations
import logging
from datetime import date
from typing import Optional, List, Any, Dict
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, Select
from sqlalchemy.orm import selectinload, joinedload
from fastapi import HTTPException, status

from app.modules.common.base_service import BaseService
from app.modules.common.site_auth import assert_project_activity_write_allowed
from app.modules.sites.models import Site
from app.modules.activities.models import MasterActivity
from .models import ToolboxTalk, ToolboxParticipant
from .schemas import ToolboxTalkUpdate
from ..documents.models import Document
from ..documents.schemas import DocumentOut

logger = logging.getLogger(__name__)


class ToolboxTalkService(BaseService[ToolboxTalk, Any, ToolboxTalkUpdate]):

    def _apply_eager_loading(self, query: Select) -> Select:
        """Eagerly loads participants and status."""
        return query.options(
            selectinload(self.model.participants),
            joinedload(self.model.status)
        )

    async def _load_documents(self, db: AsyncSession, toolbox_talk: ToolboxTalk):
        """Loads and attaches document objects to the toolbox talk."""
        # Query all documents for this toolbox talk
        result = await db.execute(
            select(Document)
            .where(Document.owner_type == "toolbox_talk")
            .where(Document.owner_id == toolbox_talk.id)
            .where(Document.is_deleted == 0)
        )
        documents = result.scalars().all()
        
        # Initialized empty categorized dictionary
        categorized_docs: Dict[str, List[DocumentOut]] = {"other": []}
        
        # Handle categorization if media_keys provides structure
        media_keys = toolbox_talk.media_keys or {}
        if isinstance(media_keys, dict):
            for category in media_keys.keys():
                if category not in categorized_docs:
                    categorized_docs[category] = []
            
            # Build a mapping of file_key -> category
            key_to_cat = {}
            for cat, keys in media_keys.items():
                if isinstance(keys, list):
                    for k in keys:
                        key_to_cat[k] = cat

            for doc in documents:
                matched_cat = key_to_cat.get(doc.file_key) or key_to_cat.get(doc.file_name)
                if matched_cat:
                    categorized_docs[matched_cat].append(DocumentOut.model_validate(doc))
                else:
                    categorized_docs["other"].append(DocumentOut.model_validate(doc))
        else:
            # If media_keys is not a dict, put all in 'other'
            categorized_docs["other"] = [DocumentOut.model_validate(doc) for doc in documents]
        
        # Attach to toolbox talk object
        toolbox_talk.media_documents = categorized_docs


    async def get_record_including_deleted(
            self, db: AsyncSession, site_id: int, talk_date: date, activity_type: str
    ) -> ToolboxTalk | None:
        """Finds a record for Site + Date + Activity Type, ignoring the active filter."""
        query = self._apply_eager_loading(select(self.model)).where(
            self.model.site_id == site_id,
            self.model.talk_date == talk_date,
            self.model.activity_type == activity_type
        )
        result = await db.execute(query)
        return result.unique().scalar_one_or_none()

    async def create_or_update_toolbox(
            self, db: AsyncSession, *, site_id: int, obj_in: ToolboxTalkUpdate, actor_id: int
    ) -> ToolboxTalk:
        logger.info(f"--- ATOMIC TBT START: Site {site_id}, Date {obj_in.talk_date} ---")

        try:
            from app.modules.projects.models import Project
            # 1. PROJECT TIMELINE VALIDATION
            site_query = select(Site).options(joinedload(Site.project).joinedload(Project.asset)).where(Site.id == site_id)
            site_res = await db.execute(site_query)
            site_obj = site_res.scalar_one_or_none()

            if not site_obj or not site_obj.project:
                raise HTTPException(404, "Parent project information missing.")

            # --- STRICT ASSET-ACTIVITY VALIDATION ---
            allowed_activities = await self.get_activity_types_for_site(db, site_id)
            # Use case-insensitive check and normalization if needed, but usually exact match from dropdown is expected
            if obj_in.activity_type not in allowed_activities:
                logger.warning(f"Validation Error: Activity '{obj_in.activity_type}' not in {allowed_activities}")
                raise HTTPException(
                    status_code=400,
                    detail=f"Activity '{obj_in.activity_type}' is not valid for this site's asset type."
                )
            # -----------------------------------------

            project = site_obj.project
            assert_project_activity_write_allowed(
                project=project,
                is_final_submit=obj_in.is_final_submit,
                activity_date=obj_in.talk_date,
            )

            # 2. DATE-ACTIVITY LOOKUP & LOCK CHECK
            db_obj = await self.get_record_including_deleted(
                db, site_id=site_id, talk_date=obj_in.talk_date, activity_type=obj_in.activity_type
            )

            if db_obj:
                # Lock logic: In TBT, Status 4 (Submitted) is the final state.
                if db_obj.status_id == 4:
                    logger.warning(f"TBT LOCK: Site {site_id}, Date {obj_in.talk_date} is already submitted.")
                    raise HTTPException(
                        status_code=400,
                        detail=f"The safety log for {obj_in.activity_type} on this date is already submitted and locked."
                    )

                if db_obj.is_deleted == 1:
                    logger.info(f"Step 1: Reactivating record ID {db_obj.id}")
                    db_obj.is_deleted = 0
                    db_obj.is_active = 1

            # 3. INITIALIZATION
            if not db_obj:
                logger.info("Step 1: Creating new TBT instance.")
                db_obj = ToolboxTalk(
                    site_id=site_id,
                    talk_date=obj_in.talk_date,
                    activity_type=obj_in.activity_type,
                    status_id=3,  # Default Draft
                    created_by=actor_id,
                    is_deleted=0,
                    is_active=1
                )
                db.add(db_obj)

            # 4. DATA MAPPING
            db_obj.work_permit_no = obj_in.work_permit_no
            db_obj.activity_details = obj_in.activity_details
            db_obj.hazard_description = obj_in.hazard_description
            db_obj.control_measures = obj_in.control_measures
            db_obj.media_keys = obj_in.media_keys
            db_obj.updated_by = actor_id

            # 5. STATUS WORKFLOW (Matching Internal Contractor Scrum)
            # Status 3 = Saved as draft, Status 4 = Submitted
            old_status_id = db_obj.status_id
            db_obj.status_id = 4 if obj_in.is_final_submit else 3
            logger.info(f"Step 2: Status transitioned to {db_obj.status_id}")

            # 6. SYNC PARTICIPANTS (Wipe and Replace)
            await db.flush()  # Ensure ID availability
            if obj_in.participants is not None:
                await db.execute(delete(ToolboxParticipant).where(ToolboxParticipant.toolbox_talk_id == db_obj.id))
                for p_in in obj_in.participants:
                    db.add(ToolboxParticipant(toolbox_talk_id=db_obj.id, participant_name=p_in.participant_name))

            # 7. NOTIFICATION
            if obj_in.is_final_submit:
                await self._send_status_notification(db, db_obj, old_status_id, db_obj.status_id, site_obj)

            # 8. FINAL ATOMIC COMMIT
            await db.commit()
            logger.info(f"--- SUCCESS: TBT for {obj_in.activity_type} Persisted (ID {db_obj.id}) ---")

            # 9. LOAD DOCUMENTS AND RETURN
            result = await self.get(db, pk_id=db_obj.id, with_relations=True)
            await self._load_documents(db, result)
            return result

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"--- FAILURE: Rolling back TBT. Error: {str(e)} ---")
            await db.rollback()
            raise HTTPException(500, "Database error during safety log processing.")
 

    async def list_talks(
            self, db: AsyncSession, *, site_id: Optional[int] = None,
            talk_date: Optional[date] = None, skip: int = 0, limit: int = 100
    ) -> List[ToolboxTalk]:
        """Lists all active safety logs with filter support."""
        query = self._apply_eager_loading(select(self.model)).where(self.model.is_deleted == 0)
        if site_id: query = query.where(self.model.site_id == site_id)
        if talk_date: query = query.where(self.model.talk_date == talk_date)

        query = query.order_by(self.model.talk_date.desc())
        result = await db.execute(query.offset(skip).limit(limit))
        talks = result.unique().scalars().all()
        
        # Load documents for each talk
        for talk in talks:
            await self._load_documents(db, talk)
        
        return talks



    async def get_activity_types_for_site(self, db: AsyncSession, site_id: int) -> List[str]:
        """
        Fetches the allowed activity types for a site based on its asset pattern.
        """
        from app.core.enums import DRSActivityType
        from app.modules.projects.models import Project
        from app.modules.assets.models import Asset

        # 1. Fetch site with asset details
        site_query = select(Site).options(joinedload(Site.project).joinedload(Project.asset)).where(Site.id == site_id)
        site = await db.scalar(site_query)
        if not site or not site.project or not site.project.asset:
            logger.warning(f"Could not resolve asset for site {site_id}")
            return [activity.value for activity in DRSActivityType]

        asset = site.project.asset
        asset_name = asset.asset_name.upper()

        # 2. Logic branch based on asset type
        if "STEEL" in asset_name:
            # For Steel, we query MasterActivity table linked to this specific asset
            activity_query = select(MasterActivity.name).where(MasterActivity.asset_id == asset.id)
            result = await db.execute(activity_query)
            activity_names = result.scalars().all()
            return list(activity_names)
        
        # 3. Default to legacy DRS activity list for other assets
        return [activity.value for activity in DRSActivityType]


    async def _send_status_notification(
            self,
            db: AsyncSession,
            tbt: ToolboxTalk,
            old_status_id: int,
            new_status_id: int,
            site: Site
    ) -> None:
        """Send notifications on Toolbox Talk status changes."""
        if old_status_id == new_status_id or new_status_id != 4:
            return

        try:
            from app.modules.notifications.orchestrator import NotificationOrchestrator
            
            project = site.project
            context = {
                "activity_type": tbt.activity_type,
                "project_id": str(project.project_id),
                "site_id": str(site.site_id),
                "date": tbt.talk_date.strftime("%d-%m-%Y")
            }

            # TBTs are usually notified to relevant stakeholders or just logged.
            # Here we notify the project creator/TM that a TBT happened.
            if project.created_by:
                from app.modules.users.models import User
                creator_query = select(User).where(User.id == project.created_by)
                creator = await db.scalar(creator_query)
                
                if creator:
                    recipients = [{
                        "user_id": creator.id,
                        "role": str(creator.role),
                        "mobile": None,
                        "email": creator.email
                    }]
                    
                    await NotificationOrchestrator.notify(
                        db=db,
                        template_key="TBT_SUBMITTED",
                        recipients=recipients,
                        context=context,
                        project_id=project.id,
                        site_id=site.id
                    )
                    logger.info(f"TBT notification sent for site {site.site_id}")

        except Exception as e:
            logger.error(f"TBT Notification failed: {str(e)}", exc_info=True)


service = ToolboxTalkService(ToolboxTalk)
#
#
# service = ToolboxTalkService(ToolboxTalk)