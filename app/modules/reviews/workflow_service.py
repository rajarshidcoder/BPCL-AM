from __future__ import annotations
import logging
from datetime import datetime
from typing import Any, Dict, List, Union
from sqlalchemy import select, update, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from fastapi import HTTPException
from starlette import status

from app.modules.activities.models import SiteActivity, MasterActivity
# from app.modules.activities.models import SiteActivity
from app.modules.assets.models import Asset
from app.modules.contractors.models import Contractor
from app.modules.material_consumption.models import MaterialConsumption
from app.modules.projects.models import Project
from app.modules.sites.models import Site
from app.modules.install_drs.models import InstallDRS
from app.modules.documents.models import Document
from app.modules.equipments.models import Equipment, SubEquipment
from app.modules.pneumatic_test.models import PneumaticTest
from app.modules.nitrogen_purging.models import NitrogenPurging
from app.modules.commissioning.models import Commissioning
from app.modules.comments.service import service as comment_service
from app.modules.comments.schemas import CommentCreate
from app.modules.notifications.orchestrator import NotificationOrchestrator, normalize_mobile_for_sms
from app.modules.projects.service import service as project_service
from app.core.enums import UserRole, InstallDRSSubActivity
from app.modules.tpi_engineers.models import TpiEngineer
from app.modules.supervisor.models import Supervisor
from app.modules.users.models import User
from app.modules.reviews.validators import remark_validation_service

logger = logging.getLogger(__name__)


class WorkflowService:
    """
    Unified workflow service for reviews, progress tracking, and notifications.

    Handles:
    - TPI/TM/EO reviews
    - Progress calculation based on activity weights
    - Dashboard status aggregation
    - Notification orchestration
    """

    MODEL_MAP = {
        "project": Project,
        "site": Site,
        "weights": Asset,
        "install_drs": InstallDRS,
        "equipment": Equipment,
        "pneumatic_test": PneumaticTest,
        "nitrogen_purging": NitrogenPurging,
        "commissioning": Commissioning,
        "material_consumptions": MaterialConsumption,
        "activity_log": SiteActivity
    }

    @staticmethod
    def _project_tm_approved_once(project: Project) -> bool:
        details = project.project_details
        if details is None:
            return False
        if isinstance(details, dict):
            return bool(details.get("is_already_approved_by_TM"))
        if hasattr(details, "model_dump"):
            return bool(details.model_dump().get("is_already_approved_by_TM"))
        return False

    async def _get_asset_weights(self, db: AsyncSession, site_id: int) -> Dict[str, float]:
        """Fetch dynamic activity weights from Asset via Site → Project → Asset."""
        try:
            site_result = await db.execute(
                select(Site)
                .options(joinedload(Site.project).joinedload(Project.asset))
                .where(Site.id == site_id)
            )
            site = site_result.scalar_one_or_none()

            if not site or not site.project or not site.project.asset:
                logger.warning(f"Weights missing for site {site_id}: Project/Asset relationship incomplete")
                return {}

            weights = site.project.asset.activity_weightage or {}
            if not isinstance(weights, dict) or not weights:
                logger.warning(f"Asset {site.project.asset.id} has empty activity_weightage")
                return {}

            return weights
        except Exception as e:
            logger.error(f"Failed to fetch dynamic weights for site {site_id}: {str(e)}", exc_info=True)
            return {}

    async def handle_review(
            self,
            db: AsyncSession,
            *,
            owner_type: str,
            owner_id: Union[int, List[int]],
            action: str,
            remarks: str,
            user: Any
    ) -> Any:
        """
        Unified review handler with batch support.

        Supports: APPROVE, REWORK, REJECT actions
        Roles: TPI_ENGINEER, BPCL_ENGINEER (EO), TM
        """
        logger.info(
            f"Review batch started - Type: {owner_type}, IDs: {owner_id}, "
            f"Action: {action}, User: {user.role}"
        )

        # Route accepts owner_id as int or list[int]. Normalize for SQLAlchemy IN clauses.
        if isinstance(owner_id, int):
            owner_ids = [owner_id]
        elif isinstance(owner_id, list):
            owner_ids = owner_id
        else:
            raise HTTPException(400, "owner_id must be an integer or list of integers")

        if not owner_ids:
            raise HTTPException(400, "owner_id cannot be empty")

        if user.role == UserRole.CONTRACTOR:
            raise HTTPException(403, "Contractors cannot perform reviews")
        
        # Checking if all images are viewed
        if action in ("APPROVE", "REJECT") and False:
            if owner_type == "equipment":
                query = select(SubEquipment).where(SubEquipment.equipment_id.in_(owner_ids))
                res = await db.execute(query)
                db_objs = res.scalars().all()
                owner_id_sub_equip = [db_obj.id for db_obj in db_objs]
                query = select(Document).where(
                    Document.owner_id.in_(owner_id_sub_equip),
                    Document.owner_type == "sub_equipment",
                    Document.is_deleted == 0
                )
            else:
                query = select(Document).where(
                    Document.owner_id.in_(owner_ids),
                    Document.owner_type == owner_type,
                    Document.is_deleted == 0
                )
            res = await db.execute(query)
            db_objs = res.scalars().all()
            # if there are no documents at all we no longer treat that as an error;
            # earlier the empty list triggered a 400 which is what you saw for Site
            # 16.  Only when docs exist do we enforce the "viewed" flag.
            if not db_objs:
                logger.info(f"No documents found for {owner_type} ids {owner_id}; skipping view check")
            else:
                is_viewed = [doc.is_viewed for doc in db_objs]
                is_all_viewed = all(is_viewed)
                logger.info(f"List of 'is_viewed' for image keys {owner_id}: {is_viewed}")
                logger.info(f"Is all viewed: {is_all_viewed}")
                if not is_all_viewed:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"{', '.join([doc.file_name for doc in db_objs if not doc.is_viewed])} is/are not viewed"
                    )
                logger.info("All images are Viewed, moving forward")


        try:
            model = self.MODEL_MAP.get(owner_type)
            if not model:
                raise HTTPException(400, "Invalid owner type")

            if owner_type == "equipment":
                # New equipment flow is stored in SiteActivity rows under Equipment master activity.
                query = (
                    select(SiteActivity)
                    .where(SiteActivity.id.in_(owner_ids), SiteActivity.is_deleted == 0)
                    .options(joinedload(SiteActivity.master_activity))
                )
            else:
                query = select(model).where(model.id.in_(owner_ids))
                if hasattr(model, 'is_deleted'):
                    query = query.where(model.is_deleted == 0)

                if owner_type == "activity_log":
                    query = query.options(joinedload(SiteActivity.master_activity))

            res = await db.execute(query)
            db_objs = res.scalars().all()

            if not db_objs:
                raise HTTPException(404, "No valid records found")

            for db_obj in db_objs:
                if owner_type == "commissioning":
                    await self._handle_commissioning_review(db, db_obj, action, remarks, user)
                elif owner_type == "weights":
                    await self._handle_asset_review(db, db_obj.id, action, remarks, user)
                elif owner_type == "project":
                    await self._handle_project_review(db, db_obj.id, action, remarks, user)
                elif owner_type == "site":
                    await self._handle_site_review(db, db_obj.id, action, remarks, user)
                else:
                    await self._handle_standard_review(db, db_obj,owner_type ,action, remarks, user)

            site_id = getattr(db_objs[0], 'site_id', None)
            if site_id and owner_type not in ["project", "site", "weights"]:
                await db.flush()
                await self.recalculate_progress(db, site_id=site_id)

            await db.commit()
            return {"processed_ids": [o.id for o in db_objs], "action": action}

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            logger.exception(f"Review batch failed for {owner_type}")
            await db.rollback()
            raise HTTPException(500, f"Internal error: {str(e)}")

    async def _handle_standard_review(
            self,
            db: AsyncSession,
            db_obj: Any,
            owner_type: str,
            action: str,
            remarks: str,
            user: Any
    ):

        # This ensures we have the LATEST assigned TPI, Contractor, and Supervisor
        site_res = await db.execute(
            select(Site)
            .where(Site.id == db_obj.site_id)
            .options(
                joinedload(Site.project).joinedload(Project.asset),
                joinedload(Site.project).selectinload(Project.tpi_engineer).selectinload(TpiEngineer.user),
                joinedload(Site.project).selectinload(Project.supervisor).joinedload(Supervisor.user),
                joinedload(Site.project).selectinload(Project.contractor).joinedload(Contractor.user)
            )
        )
        site = site_res.scalar_one_or_none()

        if not site or not site.project:
            logger.error(f"CRITICAL: Site/Project context missing for activity {db_obj.id}")
            raise HTTPException(404, "Project context not found")

        # LOG THE CURRENT PROJECT STATE
        logger.info(
            f"Reviewing Activity ID: {db_obj.id} | Site: {site.site_id} | Project: {site.project.project_id}\n"
            f"CURRENT ASSIGNMENTS -> TPI: {site.project.tpi_engineer_id} | "
            f"Contractor: {site.project.contractor_id} | "
            f"Supervisor: {site.project.supervisor_id}"
        )

        # ── 2. AUTHORIZATION (VERIFY CURRENT TPI) ─────────────────────────────
        if user.role != UserRole.TPI_ENGINEER:
            raise HTTPException(403, "Only TPI can review")

        assigned_tpi_user_id = site.project.tpi_engineer.user_id if site.project.tpi_engineer else None

        if assigned_tpi_user_id and user.id != assigned_tpi_user_id:
            logger.error(
                f"UNAUTHORIZED: TPI User {user.id} tried to review Project {site.project.id} assigned to TPI User {assigned_tpi_user_id}")
            raise HTTPException(403, "You are not the TPI engineer currently assigned to this project.")

        # ── 3. BUSINESS LOGIC (STATUSES & DEPENDENCIES) ──────────────────────
        approve_statuses = [5, 7, 20, 23, 29]
        rework_statuses = [4, 5, 7, 20, 23, 29]

        if owner_type == "equipment" and db_obj.status_id in {9, 10}:
            raise HTTPException(400, "Equipment activity is finalized and cannot be changed.")

        if action == "APPROVE":
            if db_obj.status_id not in approve_statuses:
                if db_obj.status_id == 4:
                    raise HTTPException(400,
                                        "This activity has not been fully submitted to TPI yet (Submitted to TPI).")
                raise HTTPException(400, "Record is not in a reviewable state")
            new_status_id = 24 if db_obj.status_id == 29 else 9
            action_suffix = "APPROVED"

            if owner_type == "install_drs" and db_obj.sub_activity_type == "DRS Installation":
                required = ["Civil work", "Earthing"]
                dep_check = await db.execute(
                    select(InstallDRS.sub_activity_type)
                    .where(InstallDRS.site_id == db_obj.site_id, InstallDRS.sub_activity_type.in_(required),
                        InstallDRS.status_id == 9, InstallDRS.is_deleted == 0)
                    .distinct()
                )
                approved_activities = dep_check.scalars().all()
                missing = [activity for activity in required if activity not in approved_activities]
                if missing:
                    raise HTTPException(400, f"Approval Denied: '{' & '.join(missing)}' must be approved first.")
        elif action == "REWORK":
            if db_obj.status_id not in rework_statuses:
                raise HTTPException(400, "Record is not in a reviewable state")
            new_status_id = 30 if db_obj.status_id == 29 else 6
            action_suffix = "REWORK"
        else:
            raise HTTPException(400, "Invalid action")

        # ── 4. DATA PERSISTENCE ───────────────────────────────────────────────
        await remark_validation_service.validate_remark(
            db=db, owner_type=owner_type, owner_id=db_obj.id, new_remark=remarks,
            old_status_id=db_obj.status_id, new_status_id=new_status_id, action=action
        )

        if isinstance(db_obj, InstallDRS):
            statuses_to_update = rework_statuses if action == "REWORK" else approve_statuses
            await db.execute(update(InstallDRS).where(
                InstallDRS.site_id == db_obj.site_id,
                InstallDRS.sub_activity_type == db_obj.sub_activity_type,
                InstallDRS.status_id.in_(statuses_to_update)
            ).values(status_id=new_status_id, updated_by=user.id))
        else:
            db_obj.status_id = new_status_id
            db_obj.updated_by = user.id

        await db.flush()

        if remarks and remarks.strip():
            await comment_service.create(
                db, actor_id=user.id,
                obj_in=CommentCreate(
                    text=remarks.strip(),
                    owner_type="activity_log" if isinstance(db_obj, SiteActivity) else owner_type,
                    owner_id=db_obj.id
                )
            )

        # ── 5. RESOLVE CURRENT PERSONNEL FOR NOTIFICATION ────────────────────
        recipient_user = None
        recipient_role = "CONTRACTOR"
        final_mobile = None

        # ROUTING LOGIC: Equipment -> Current Supervisor | Others -> Current Contractor
        if owner_type == "equipment" and site.project.supervisor:
            recipient_user = site.project.supervisor.user
            recipient_role = "SUPERVISOR"
            final_mobile = site.project.supervisor.mobile_number
            logger.info(
                f"Notification Target Resolved: CURRENT Supervisor {recipient_user.full_name} (ID: {recipient_user.id})")

        elif site.project.contractor:
            recipient_user = site.project.contractor.user
            recipient_role = "CONTRACTOR"
            final_mobile = site.project.contractor.mobile_number
            logger.info(
                f"Notification Target Resolved: CURRENT Contractor {recipient_user.full_name} (ID: {recipient_user.id})")

        # Last resort fallback to creator
        if not recipient_user:
            recipient_user = await db.get(User, db_obj.created_by, options=[selectinload(User.contractor)])
            recipient_role = "CONTRACTOR"
            if recipient_user and hasattr(recipient_user, 'contractor') and recipient_user.contractor:
                final_mobile = recipient_user.contractor.mobile_number
            logger.warning(
                f"Notification Target Fallback: No Project assignment found, using Creator {recipient_user.id if recipient_user else 'None'}")

        # ── 6. DISPATCH NOTIFICATIONS ──────────────────────────────────────────
        prefix_key = None
        if owner_type == "install_drs":
            try:
                prefix_key = InstallDRSSubActivity(db_obj.sub_activity_type).name.replace("_WORK", "").replace(
                    "_INSTALLATION", "")
            except ValueError:
                logger.error(f"Invalid InstallDRS sub_activity_type: {db_obj.sub_activity_type}")
                return
        elif owner_type == "equipment":
            prefix_key = "EQUIPMENT"
        elif owner_type == "pneumatic_test":
            prefix_key = "PNEUMATIC"
        elif owner_type == "nitrogen_purging":
            prefix_key = "NITROGEN"

        if not prefix_key:
            logger.error(f"Notification prefix missing owner_type={owner_type}")
            return

        context = {
            "asset": site.project.asset.asset_name if site.project.asset else "N/A",
            "project_id": str(site.project.project_id),
            "site_id": str(site.site_id),
            "date": datetime.now().strftime("%d-%m-%Y")
        }

        if owner_type == "equipment":
            details = getattr(db_obj, 'activity_details', {}) or {}
            context["equipment_no"] = str(
                details.get("equipment_number") or getattr(db_obj, 'equipment_number', db_obj.id))

        async def notify(target, role, suffix, mobile_override=None):
            if not target: return
            template_key = f"{prefix_key}_{suffix}"

            # Use the mobile resolved from CURRENT assignment
            mobile = mobile_override or (
                getattr(target.contractor, 'mobile_number', None) if hasattr(target, 'contractor') else None)

            logger.info(
                f"Dispatching Notification: Template={template_key} | Role={role} | User={target.full_name} (ID: {target.id})")

            await NotificationOrchestrator.notify(
                db, template_key, [{"user_id": target.id, "role": role, "name": target.full_name,
                                    "mobile": normalize_mobile_for_sms(mobile), "email": target.email}],
                context, project_id=site.project.id, site_id=site.id
            )

        # Notify Current TPI (The Actor)
        await notify(user, "TPI_ENGINEER", f"{action_suffix}_ACTOR")

        # Notify Current Receiver (New Contractor or New Supervisor)
        await notify(recipient_user, recipient_role, f"{action_suffix}_RECEIVER", mobile_override=final_mobile)

    async def _handle_project_review(
        self,
        db: AsyncSession,
        project_id: int,
        action: str,
        remarks: str,
        user: Any
    ):

        action = action.upper()

        logger.info(
            "PROJECT_REVIEW_START",
            extra={
                "project_id": project_id,
                "action": action,
                "user_id": user.id,
                "user_role": user.role.value
            }
        )

        if user.role != UserRole.TM:
            raise HTTPException(403, "Only TM can review project")

        project = await db.get(Project, project_id, options=[joinedload(Project.asset)])

        if not project:
            raise HTTPException(404, "Project not found")

        if project.status_id != 14:
            raise HTTPException(400, "Project not awaiting TM review")

        old_status_id = project.status_id

        if project.project_details is None:
            details = {}
        elif isinstance(project.project_details, dict):
            details = project.project_details.copy()
        else:
            details = project.project_details.model_dump()

        if action == "APPROVE":

            if not project.contractor_id:
                raise HTTPException(400, "Contractor must be assigned before approval")

            is_drs_project = project.asset and (project.asset.asset_name == "DRS Construction" or project.asset_id == 1)
            requires_supervisor_assignment = is_drs_project and not project.supervisor_id
            project.status_id = 11 if requires_supervisor_assignment else 8

            details["is_already_approved_by_TM"] = True
            project.project_details = details
            action_suffix = "APPROVED"

        elif action == "REWORK":
            project.status_id = 6
            action_suffix = "REWORK"

        elif action == "REJECT":

            if details.get("is_already_approved_by_TM"):
                raise HTTPException(400, "Approved project cannot be rejected")

            project.status_id = 12
            action_suffix = "REJECTED"

        else:
            raise HTTPException(400, "Invalid action")

        await remark_validation_service.validate_remark(
            db=db,
            owner_type="project",
            owner_id=project_id,
            new_remark=remarks,
            old_status_id=old_status_id,
            new_status_id=project.status_id,
            action=action
        )

        project.updated_by = user.id

        if remarks and remarks.strip():
            await comment_service.create(
                db,
                actor_id=user.id,
                obj_in=CommentCreate(
                    text=remarks.strip(),
                    owner_type="project",
                    owner_id=project_id
                )
            )

        creator = await db.get(User, project.created_by)

        project_db_id = project.id
        project_external_id = str(project.project_id)
        project_asset_name = project.asset.asset_name if project.asset else "N/A"
        project_contractor_id = project.contractor_id
        project_tpi_engineer_id = project.tpi_engineer_id

        pending_personnel_changes = details.get("pending_personnel_changes", {})

        if not isinstance(pending_personnel_changes, dict):
            logger.warning(
                "INVALID_PENDING_PERSONNEL_STRUCTURE",
                extra={"project_id": project.id}
            )
            pending_personnel_changes = {}

        await db.commit()
        await db.refresh(project)

        base_context = {
            "asset": project_asset_name,
            "project_id": project_external_id,
            "date": datetime.now().strftime("%d-%m-%Y"),
        }

        try:
            await NotificationOrchestrator.notify(
                db=db,
                template_key=f"PROJECT_{action_suffix}_ACTOR",
                recipients=[{
                    "user_id": user.id,
                    "role": user.role.value,
                    "name": user.full_name,
                    "mobile": None,
                    "email": user.email
                }],
                context={**base_context, "recipient_name": user.full_name},
                project_id=project_db_id
            )
        except Exception:
            logger.exception("TM_NOTIFICATION_FAILED", extra={"project_id": project_db_id})

        if creator:
            try:
                await NotificationOrchestrator.notify(
                    db=db,
                    template_key=f"PROJECT_{action_suffix}_RECEIVER",
                    recipients=[{
                        "user_id": creator.id,
                        "role": creator.role.value,
                        "name": creator.full_name,
                        "mobile": None,
                        "email": creator.email
                    }],
                    context={**base_context, "recipient_name": creator.full_name},
                    project_id=project_db_id
                )
            except Exception:
                logger.exception("EO_NOTIFICATION_FAILED", extra={"project_id": project_db_id})

        if action == "APPROVE":

            if pending_personnel_changes:

                for role, change in pending_personnel_changes.items():

                    if not isinstance(change, dict):
                        logger.warning(
                            "INVALID_PERSONNEL_CHANGE_ENTRY",
                            extra={"project_id": project_db_id, "role": role}
                        )
                        continue

                    old_id = change.get("old_id")
                    new_id = change.get("new_id")

                    if old_id and old_id != new_id:
                        try:
                            await project_service._send_personnel_unassignment_notification(
                                db=db,
                                project=project,
                                role=role,
                                old_person_id=old_id
                            )
                        except Exception:
                            logger.exception(
                                "UNASSIGN_NOTIFICATION_FAILED",
                                extra={"project_id": project_db_id, "role": role, "old_id": old_id}
                            )

                    if new_id:
                        try:

                            if role == "contractor":
                                await project_service._send_contractor_assignment_notification(db, project, new_id)

                            elif role == "tpi":
                                await project_service._send_tpi_assignment_notification(db, project, new_id)

                            elif role == "supervisor":
                                await project_service._send_supervisor_assignment_notification(db, project, new_id, user.id)

                        except Exception:
                            logger.exception(
                                "ASSIGN_NOTIFICATION_FAILED",
                                extra={"project_id": project_db_id, "role": role, "new_id": new_id}
                            )

                details.pop("pending_personnel_changes", None)
                project.project_details = details
                await db.commit()

            else:

                if project_contractor_id:

                    try:

                        contractor = await db.scalar(
                            select(Contractor)
                            .where(Contractor.id == project_contractor_id)
                            .options(selectinload(Contractor.user))
                        )

                        if contractor and contractor.user:

                            await NotificationOrchestrator.notify(
                                db=db,
                                template_key="PROJECT_ASSIGNED_RECEIVER",
                                recipients=[{
                                    "user_id": contractor.user.id,
                                    "role": contractor.user.role.value,
                                    "name": contractor.user.full_name,
                                    "mobile": normalize_mobile_for_sms(contractor.mobile_number),
                                    "email": contractor.user.email
                                }],
                                context={**base_context, "recipient_name": contractor.user.full_name},
                                project_id=project_db_id
                            )

                    except Exception:
                        logger.exception("CONTRACTOR_NOTIFICATION_FAILED", extra={"project_id": project_db_id})

                if project_tpi_engineer_id:

                    try:

                        tpi = await db.scalar(
                            select(TpiEngineer)
                            .where(TpiEngineer.id == project_tpi_engineer_id)
                            .options(selectinload(TpiEngineer.user))
                        )

                        if tpi and tpi.user:

                            await NotificationOrchestrator.notify(
                                db=db,
                                template_key="PROJECT_ASSIGNED_RECEIVER",
                                recipients=[{
                                    "user_id": tpi.user.id,
                                    "role": tpi.user.role.value,
                                    "name": tpi.user.full_name,
                                    "mobile": normalize_mobile_for_sms(tpi.mobile_number),
                                    "email": tpi.user.email
                                }],
                                context={**base_context, "recipient_name": tpi.user.full_name},
                                project_id=project_db_id
                            )

                    except Exception:
                        logger.exception("TPI_NOTIFICATION_FAILED", extra={"project_id": project_db_id})

        logger.info(
            "PROJECT_REVIEW_COMPLETE",
            extra={
                "project_id": project_db_id,
                "action": action
            }
        )

    async def _handle_asset_review(
            self,
            db: AsyncSession,
            asset_id: int,
            action: str,
            remarks: str,
            user: Any
    ):
        """TM/EO reviews activity weights for an asset."""
        if user.role not in [UserRole.TM, UserRole.BPCL_ENGINEER]:
            raise HTTPException(403, "Only TM or EO can review assets")

        asset = await db.get(Asset, asset_id)
        if not asset:
            raise HTTPException(404, "Asset not found")

        old_status_id = asset.status_id
        
        # Validate status based on user role
        if user.role == UserRole.BPCL_ENGINEER:
            if asset.status_id not in [13, 21]:
                raise HTTPException(400, "Asset not awaiting EO review")
        elif user.role == UserRole.TM:
            if asset.status_id != 14:
                raise HTTPException(400, "Asset not awaiting TM review")
        
        # Determine new status based on action and user role
        if action == "APPROVE":
            # EO approval moves to status 14 (for TM review)
            # TM approval moves to status 9 (final approval)
            asset.status_id = 14 if user.role == UserRole.BPCL_ENGINEER else 9
        elif action == "REWORK":
            # If BPCL_ENGINEER (EO) submits rework, set status to 7
            # If TM submits rework, set status to 6
            asset.status_id = 7 if user.role == UserRole.BPCL_ENGINEER else 6
        elif action == "REJECT":
            asset.status_id = 12
        else:
            raise HTTPException(400, "Invalid action")

        # Validate remark for duplicate when transitioning between status 6 and 7
        await remark_validation_service.validate_remark(
            db=db,
            owner_type="asset",
            owner_id=asset_id,
            new_remark=remarks,
            old_status_id=old_status_id,
            new_status_id=asset.status_id,
            action=action
        )

        asset.updated_by = user.id
        
        # Set appropriate role label in comment
        role_label = "EO" if user.role == UserRole.BPCL_ENGINEER else "TM"

        await comment_service.create(
            db,
            actor_id=user.id,
            obj_in=CommentCreate(
                text=f" Review ({action}): {remarks}",
                owner_type='asset',
                owner_id=asset_id
            )
        )

        await self._send_weights_notification(db, asset, old_status_id, asset.status_id, user)

    async def _send_weights_notification(
            self,
            db: AsyncSession,
            asset: Asset,
            old_status_id: int,
            new_status_id: int,
            actor_user: Any
    ):
        """Send weightage configuration notifications based on the review action/status transition."""
        try:
            context = {
                "asset": asset.asset_name,
                "date": datetime.now().strftime("%d-%m-%Y")
            }

            async def notify(target, role, template_key):
                if not target:
                    return
                await NotificationOrchestrator.notify(
                    db,
                    template_key,
                    [{
                        "user_id": target.id,
                        "role": role,
                        "email": target.email,
                        "name": getattr(target, 'full_name', None)
                    }],
                    context
                )

            # Fetch the EO who originally submitted the weights (creator)
            creator = await db.get(User, asset.created_by)

            # Fetch all TM users
            tm_users = (await db.execute(
                select(User).where(User.role == UserRole.TM, User.is_deleted == 0)
            )).scalars().all()

            if actor_user.role == UserRole.BPCL_ENGINEER:
                if new_status_id == 14:
                    # EO approved → pending TM review: notify EO (actor) + all TMs (receiver)
                    await notify(actor_user, UserRole.BPCL_ENGINEER.value, "WEIGHTAGE_SUBMITTED_ACTOR")
                    if tm_users:
                        tm_recipients = [
                            {"user_id": tm.id, "role": UserRole.TM.value,
                             "email": tm.email, "name": tm.full_name}
                            for tm in tm_users
                        ]
                        await NotificationOrchestrator.notify(
                            db, "WEIGHTAGE_SUBMITTED_RECEIVER", tm_recipients, context
                        )

                elif new_status_id == 7:
                    # EO sent for rework (EO reviewing for internal check)
                    await notify(actor_user, UserRole.BPCL_ENGINEER.value, "WEIGHTAGE_REWORK_ACTOR")
                    await notify(creator, UserRole.BPCL_ENGINEER.value, "WEIGHTAGE_REWORK_RECEIVER")

            elif actor_user.role == UserRole.TM:
                if new_status_id == 9:
                    # TM approved → weightage is final: notify TM (actor) + EO (receiver)
                    await notify(actor_user, UserRole.TM.value, "WEIGHTAGE_APPROVED_ACTOR")
                    await notify(creator, UserRole.BPCL_ENGINEER.value, "WEIGHTAGE_APPROVED_RECEIVER")

                elif new_status_id == 6:
                    # TM sent for rework → notify TM (actor) + EO (receiver to fix)
                    await notify(actor_user, UserRole.TM.value, "WEIGHTAGE_REWORK_ACTOR")
                    await notify(creator, UserRole.BPCL_ENGINEER.value, "WEIGHTAGE_REWORK_RECEIVER")

        except Exception as e:
            logger.error(f"Weightage notification failed for asset {asset.id}: {str(e)}", exc_info=True)

    async def _handle_site_review(self, db: AsyncSession, site_id: int, action: str, remarks: str, user: Any) -> Site:
        """
        Processes multi-tier site approvals.
        Note: We must use the 'site_service' to fetch the final object.
        """
        #  IMPORT SITE SERVICE INSIDE THE FUNCTION TO AVOID CIRCULAR DEPENDENCY
        from app.modules.sites.service import service as site_service
        query = select(Site).options(selectinload(Site.personnel)).where(Site.id == site_id)
        site = await db.scalar(query)

        if not site:
            raise HTTPException(404, "Site not found")

        old_status_id = site.status_id
        logger.info(f"Site Review: User {user.id} ({user.role}) for Site {site_id}, Action: {action}")
        query = select(Site).options(selectinload(Site.personnel)).where(Site.id == site_id)
        site = await db.scalar(query)
        if not site:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Site record not found.")

        try:
            if user.role == UserRole.BPCL_ENGINEER:
                if site.status_id not in [13, 21]:
                    raise HTTPException(status.HTTP_400_BAD_REQUEST, "Site is not awaiting EO review.")

                if action == "APPROVE":
                    tpi_assigned = any(p.role == UserRole.TPI_ENGINEER for p in site.personnel)
                    if not tpi_assigned:
                        raise HTTPException(400, "Cannot approve site. You must assign a TPI first.")
                    site.status_id = 16

                elif action == "REWORK":
                    site.status_id = 15
                else:
                    raise HTTPException(400, "Invalid action. Use APPROVE or REWORK.")
            elif user.role == UserRole.TPI_ENGINEER:
                # TPI acts on initial docs (18) or resubmitted docs (22)
                if site.status_id not in [18, 22]:
                    raise HTTPException(400, "Site documents are not currently awaiting TPI review.")
                if action == "APPROVE":
                    # FINAL APPROVAL: Site moves to In Progress (8). Work officially begins.
                    site.status_id = 8
                elif action == "REWORK":
                    # Rejected by TPI -> Back to Contractor for Doc Fixes (19)
                    site.status_id = 19
                    # Unlock the submission flag so contractor can edit and submit again
                    site.are_pre_construction_docs_submitted = False
                else:
                    raise HTTPException(400, "Invalid action. Use APPROVE or REWORK.")
            else:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "Role not authorized for site review.")
            site.updated_by = user.id
            role_label = "EO" if user.role == UserRole.BPCL_ENGINEER else "TPI"
            await remark_validation_service.validate_remark(
                db=db,
                owner_type="site",
                owner_id=site_id,
                new_remark=remarks,
                old_status_id=old_status_id,
                new_status_id=site.status_id,
                action=action
            )
            await comment_service.create(db, actor_id=user.id, obj_in=CommentCreate(
                text=f"{role_label} Review ({action}): {remarks}",
                owner_type='site',
                owner_id=site_id
            ))
            await db.commit()
            return await site_service.get_with_history(db, pk_id=site.id)
        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            logger.exception(f"Fatal error during site review: {str(e)}")
            raise HTTPException(status_code=500, detail="Internal server error during review process.")
    async def _handle_commissioning_review(
            self,
            db: AsyncSession,
            commissioning: Commissioning,
            action: str,
            remarks: str,
            actor_user: User
    ):
        old_status_id = commissioning.status_id
        new_status_id = commissioning.status_id

        if actor_user.role == UserRole.TPI_ENGINEER:
            if old_status_id not in [5, 28, 7, 15]:
                raise HTTPException(400, "Commissioning not ready for TPI review")
            if action == "APPROVE":
                new_status_id = 26
            elif action == "REWORK":
                new_status_id = 27
            else:
                # Restored exact message from Code B
                raise HTTPException(400,
                                    f"Invalid action '{action}' for commissioning TPI review. Allowed actions: APPROVE, REWORK")

        elif actor_user.role == UserRole.BPCL_ENGINEER:
            if old_status_id != 26:
                raise HTTPException(400, "EO can only review after TPI approval")
            if action == "APPROVE":
                new_status_id = 9
            elif action == "REWORK":
                new_status_id = 15
            else:
                # Restored exact message from Code B
                raise HTTPException(400,
                                    f"Invalid action '{action}' for commissioning EO review. Allowed actions: APPROVE, REWORK")
        else:
            raise HTTPException(403, "This user cannot review commissioning")

        # Validate remarks
        await remark_validation_service.validate_remark(
            db=db,
            owner_type="commissioning",
            owner_id=commissioning.id,
            new_remark=remarks,
            old_status_id=old_status_id,
            new_status_id=new_status_id,
            action=action
        )

        commissioning.status_id = new_status_id
        commissioning.updated_by = actor_user.id

        if remarks:
            # Restored unused label from Code B just for parity
            role_label = "TPI" if actor_user.role == UserRole.TPI_ENGINEER else "EO"
            await comment_service.create(
                db,
                actor_id=actor_user.id,
                obj_in=CommentCreate(
                    text=f"Review: {remarks}",
                    owner_type="commissioning",
                    owner_id=commissioning.id
                )
            )

        # ── RESOLVE PROJECT & PERSONNEL ──────────────────────────────────────
        site_query = select(Site).where(Site.id == commissioning.site_id).options(
            joinedload(Site.project).selectinload(Project.asset),
            joinedload(Site.project).selectinload(Project.creator),
            joinedload(Site.project).selectinload(Project.tpi_engineer).selectinload(TpiEngineer.user),
            joinedload(Site.project).selectinload(Project.supervisor).joinedload(Supervisor.user),
        )
        site = (await db.execute(site_query)).scalar_one_or_none()

        if not site or not site.project:
            return

        recipient_user = None
        recipient_role = "CONTRACTOR"
        final_mobile = None

        # BUG FIX: Logic to find the CURRENT Contractor
        if site.project.contractor_id:
            cont_res = await db.execute(
                select(User, Contractor.mobile_number)
                .join(Contractor, Contractor.user_id == User.id)
                .where(Contractor.id == site.project.contractor_id)
            )
            row = cont_res.first()
            if row:
                recipient_user, final_mobile = row
                recipient_role = "CONTRACTOR"

        # Fallback to the original record creator
        if not recipient_user:
            recipient_user = await db.get(User, commissioning.created_by, options=[selectinload(User.contractor)])
            if recipient_user and hasattr(recipient_user, 'contractor') and recipient_user.contractor:
                final_mobile = recipient_user.contractor.mobile_number

        # Notification Context
        context = {
            "asset": site.project.asset.asset_name if site.project.asset else "N/A",
            "project_id": str(site.project.project_id),
            "site_id": str(site.site_id),
            "date": datetime.now().strftime("%d-%m-%Y")
        }

        tpi_user = None
        if site.project.tpi_engineer and site.project.tpi_engineer.user:
            tpi_user = site.project.tpi_engineer.user
            tpi_user.mobile_number = site.project.tpi_engineer.mobile_number

        async def notify(user, role, key_suffix, mobile_override=None):
            if not user:
                return

            # Logic from B: Check user.mobile_number first, then contractor mobile
            mobile = mobile_override
            if not mobile:
                if hasattr(user, "mobile_number"):
                    mobile = user.mobile_number
                elif hasattr(user, "contractor") and user.contractor:
                    mobile = user.contractor.mobile_number

            await NotificationOrchestrator.notify(
                db,
                f"COMMISSIONING_{key_suffix}",
                [{
                    "user_id": user.id,
                    "role": role,
                    "name": user.full_name,
                    "mobile": normalize_mobile_for_sms(mobile),
                    "email": user.email
                }],
                context,
                project_id=site.project_id,
                site_id=site.id
            )

        # ── DISPATCH ─────────────────────────────────────────────────────────

        if new_status_id in (13, 26):  # TPI Approved
            await notify(actor_user, UserRole.TPI_ENGINEER.value, "APPROVED_TPI_ACTOR")
            await notify(recipient_user, recipient_role, "APPROVED_TPI_RECEIVER", mobile_override=final_mobile)

            eo_user = site.project.creator
            if eo_user:
                await notify(eo_user, UserRole.BPCL_ENGINEER.value, "APPROVED_TPI_RECEIVER")
            else:
                # Restored EXACT Logger from Code B
                logger.warning(
                    f"No EO (creator) found for project {site.project.id} to notify on commissioning TPI approval")

        elif new_status_id == 9:  # Fully Completed (EO Approved)
            tm_users = (await db.execute(select(User).where(User.role == UserRole.TM))).scalars().all()

            await notify(actor_user, UserRole.BPCL_ENGINEER.value, "COMPLETED_ACTOR")
            await notify(tpi_user, UserRole.TPI_ENGINEER.value, "COMPLETED_RECEIVER")
            await notify(recipient_user, recipient_role, "COMPLETED_RECEIVER", mobile_override=final_mobile)

            # Notify TMs
            if tm_users:
                tm_recipients = [{"user_id": tm.id, "role": "TM", "email": tm.email, "name": tm.full_name} for tm in
                                 tm_users]
                await NotificationOrchestrator.notify(db, "COMMISSIONING_COMPLETED_RECEIVER", tm_recipients, context,
                                                      project_id=site.project_id, site_id=site.id)

            # Supervisor notification
            supervisor = site.project.supervisor
            if supervisor and supervisor.user:
                sup_u = supervisor.user
                sup_u.mobile_number = supervisor.mobile_number
                await notify(sup_u, "SUPERVISOR", "COMPLETED_RECEIVER")
            else:
                # Restored EXACT Logger from Code B
                logger.warning(
                    f"No supervisor linked to project {site.project.id} for commissioning COMPLETED notification")

        elif new_status_id in (6, 27, 15):  # Rework
            await notify(actor_user, actor_user.role.name, "REWORK_ACTOR")
            await notify(recipient_user, recipient_role, "REWORK_RECEIVER", mobile_override=final_mobile)

            if actor_user.role == UserRole.BPCL_ENGINEER:
                await notify(tpi_user, "TPI_ENGINEER", "REWORK_RECEIVER")
    async def recalculate_progress(self, db: AsyncSession, site_id: int) -> Dict[str, Any] | None:
        """Recalculate project progress based on approved activities and weights."""
        site_res = await db.execute(
            select(Site).options(joinedload(Site.project)).where(Site.id == site_id)
        )
        site = site_res.scalar_one_or_none()

        if not site or not site.project:
            return None

        weights = await self._get_asset_weights(db, site_id)
        if not weights:
            return None

        total_score = 0
        approved_activities = {}

        for key, weight in weights.items():
            model = self.MODEL_MAP.get(key)
            if not model:
                continue

            if key == "install_drs":
                # Use trim and lower to ensure "Civil work" matches "civil work"
                res = await db.execute(
                    select(model.sub_activity_type).where(
                        model.site_id == site_id,
                        model.is_deleted == 0,
                        func.trim(func.lower(model.sub_activity_type)).in_(
                            ["civil work", "earthing", "drs installation"]
                        ),
                        model.status_id == 9
                    ).distinct()
                )
                approved_list = res.scalars().all()
                if len(approved_list) == 3:
                    total_score += weight
                    approved_activities[key] = True
                else:
                    logger.warning(
                        f"Progress Calculation: Site {site_id} only found {len(approved_list)}/3 approved DRS sub-activities")
            elif key == "equipment":
                # New equipment flow is stored in SiteActivity JSON rows under Equipment master activity.
                approved_check = await db.scalar(
                    select(SiteActivity.id)
                    .join(MasterActivity, MasterActivity.id == SiteActivity.master_activity_id)
                    .where(
                        SiteActivity.site_id == site_id,
                        SiteActivity.is_deleted == 0,
                        MasterActivity.name.ilike("equipment%"),
                        SiteActivity.status_id.in_([9, 10]),
                    )
                    .limit(1)
                )
                if approved_check:
                    total_score += weight
                    approved_activities[key] = True
            else:
                approved_check = await db.scalar(
                    select(model.id).where(
                        model.site_id == site_id,
                        model.status_id.in_([9, 10])
                    ).limit(1)
                )
                if approved_check:
                    total_score += weight
                    approved_activities[key] = True

        site.project.progress_percent = total_score

        if total_score == 100 and site.project.status_id != 10:
            site.project.status_id = 10
            await self._send_project_completion_notification(db, site.project)

        db.add(site.project)
        return {
            "project_id": site.project.id,
            "progress_percent": total_score,
            "approved": approved_activities
        }

    async def _send_project_completion_notification(self, db: AsyncSession, project: Project):
        """Send notifications to relevant parties when a project reaches 100% completion."""
        try:
            context = {
                "asset": project.asset.asset_name if project.asset else "N/A",
                "project_id": str(project.project_id),
                "date": datetime.now().strftime("%d-%m-%Y")
            }

            async def notify(target, role, suffix):
                if not target:
                    return
                await NotificationOrchestrator.notify(
                    db,
                    f"PROJECT_{suffix}",
                    [{
                        "user_id": target.id,
                        "role": role,
                        "name": target.full_name,
                        "mobile": target.mobile,
                        "email": target.email
                    }],
                    context,
                    project_id=project.id
                )

            creator = await db.get(User, project.created_by)
            await notify(creator, UserRole.BPCL_ENGINEER.value, "COMPLETED_RECEIVER")

            tm_users = (await db.execute(
                select(User).where(User.role == UserRole.TM)
            )).scalars().all()
            for tm in tm_users:
                await notify(tm, "TM", "COMPLETED_ACTOR")

        except Exception as e:
            logger.error(f"Failed to send project completion notification for project {project.id}: {str(e)}", exc_info=True)

    async def recalculate_all_projects_for_asset(self, db: AsyncSession, asset_id: int):
        """Recalculate progress for all projects linked to an asset (e.g., after weights update)."""
        logger.info(f"Mass progress recalculation triggered for Asset ID {asset_id}")

        # 1. Fetch all projects for this asset
        project_res = await db.execute(
            select(Project).where(Project.asset_id == asset_id, Project.is_deleted == 0)
        )
        projects = project_res.scalars().all()

        for project in projects:
            # 2. Fetch sites for each project (usually 1 for DRS)
            site_res = await db.execute(
                select(Site).where(Site.project_id == project.id, Site.is_deleted == 0)
            )
            sites = site_res.scalars().all()

            for site in sites:
                try:
                    await self.recalculate_progress(db, site.id)
                except Exception as e:
                    logger.error(f"Failed to recalculate progress for site {site.id} (Project {project.id}): {str(e)}")

    async def get_dashboard_status(self, db: AsyncSession, site_id: int) -> Dict[str, Any] | None:
        """Get comprehensive dashboard status for a site."""
        site_res = await db.execute(
            select(Site).options(joinedload(Site.project)).where(Site.id == site_id)
        )
        site = site_res.scalar_one_or_none()

        if not site or not site.project:
            return None

        project = await project_service.get_project_with_status(db, site.project_id)
        weights = await self._get_asset_weights(db, site_id)
        activities = {}
        calculated_progress = 0

        for key in weights.keys():
            model = self.MODEL_MAP.get(key)
            if not model:
                continue

            if key == "equipment":
                latest = await db.scalar(
                    select(SiteActivity)
                    .join(MasterActivity, MasterActivity.id == SiteActivity.master_activity_id)
                    .where(
                        SiteActivity.site_id == site_id,
                        SiteActivity.is_deleted == 0,
                        MasterActivity.name.ilike("equipment%"),
                    )
                    .order_by(SiteActivity.id.desc())
                    .limit(1)
                )
            else:
                latest = await db.scalar(
                    select(model).where(model.site_id == site_id).order_by(model.id.desc()).limit(1)
                )

            status_text = "Yet to Start"
            if latest:
                if latest.status_id in [9, 10]:
                    status_text = "Completed"
                else:
                    status_text = "In Progress"

            if key == "install_drs":
                approved_query = await db.execute(
                    select(model.sub_activity_type).where(
                        model.site_id == site_id,
                        model.is_deleted == 0,
                        func.trim(func.lower(model.sub_activity_type)).in_(
                            ["civil work", "earthing", "drs installation"]
                        ),
                        model.status_id == 9
                    ).distinct()
                )
                approved_count = len(approved_query.scalars().all())

                if approved_count == 3:
                    status_text = "Completed"
                elif approved_count > 0:
                    status_text = "In Progress"
                else:
                    status_text = "Yet to Start"

            if status_text == "Completed":
                calculated_progress += weights.get(key, 0)

            activities[key] = {
                "status_id": self._get_status_id(status_text),
                "status_name": status_text,
                "last_updated": latest.created_date if latest else None
            }

        return {
            "project": {
                "project_id": project.project_id,
                "project_name": project.project_name,
                "start_date": project.start_date,
                "target_date": project.target_date
            },
            "site": {
                "site_id": site.site_id,
                "site_name": site.site_name
            },
            "overall_site_progress": int(calculated_progress),
            "activities": activities
        }

    def _get_status_id(self, status_text: str) -> int:
        """Map status text to status ID."""
        status_map = {
            "Completed": 10,
            "In Progress": 8,
            "Rejected": 12,
            "Yet to Start": 1
        }
        return status_map.get(status_text, 1)


workflow_service = WorkflowService()
 