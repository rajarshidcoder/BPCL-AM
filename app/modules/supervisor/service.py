from __future__ import annotations
import logging
from typing import List

from sqlalchemy import Select, select

from sqlalchemy.orm import selectinload, joinedload
from sqlalchemy.ext.asyncio import AsyncSession
from app.modules.common.base_service import BaseService
from app.core.config import settings
from app.core.enums import UserRole
from app.modules.users.schemas import UserCreate
from app.modules.users.service import user_service
from .models import Supervisor
from .schemas import SupervisorCreate, SupervisorUpdate
from ..projects.models import Project
from ..users.models import User

logger = logging.getLogger(__name__)


class SupervisorService(BaseService[Supervisor, SupervisorCreate, SupervisorUpdate]):

    def _apply_eager_loading(self, query: Select) -> Select:
        query = super()._apply_eager_loading(query)
        return query.options(
            selectinload(self.model.projects),
            # selectinload(self.model.supervisors),
            joinedload(self.model.geo_area),
            joinedload(self.model.status),
            joinedload(self.model.user),
            joinedload(self.model.contractor),
            joinedload(self.model.user).selectinload(User.specialized_assets)
        )

    async def create_supervisor_with_user(self, db: AsyncSession, *, obj_in: SupervisorCreate,
                                          actor_id: int) -> Supervisor:
        logger.info(f"ATOMIC_CREATE: Starting for {obj_in.email}")
        try:
            # Check if user already exists with this email
            existing_user = await user_service.get_by_email(db, email=obj_in.email)

            if existing_user:
                # Update existing user
                logger.info(f"User with email {obj_in.email} already exists (id={existing_user.id}). Updating...")
                existing_user.full_name = obj_in.full_name
                existing_user.role = UserRole.SUPERVISOR
                existing_user.updated_by = actor_id
                # Don't update password if user exists
                await db.flush()
                user = existing_user
            else:
                # Create new user
                logger.info(f"Creating new user with email {obj_in.email}")
                user = await user_service.create(
                    db,
                    obj_in=UserCreate(
                        email=obj_in.email,
                        password=obj_in.password,
                        full_name=obj_in.full_name,
                        role=UserRole.SUPERVISOR,
                    ),
                    actor_id=actor_id,
                    commit=False
                )
            logger.info(f"STEP 1: User Login {user.id} created")

            supervisor = Supervisor(
                full_name=obj_in.full_name,
                mobile_number=obj_in.mobile_number,
                supervisor_unique_id="TEMP",  # Placeholder
                user_id=user.id,
                contractor_id=obj_in.contractor_id,
                geo_area_id=obj_in.geo_area_id,
                status_id=obj_in.status_id,
                created_by=actor_id,
                is_deleted=0
            )
            db.add(supervisor)
            await db.flush()
            logger.info(f"STEP 2: Supervisor ID {supervisor.id} flushed")

            real_uid = f"SUP-{str(supervisor.id).zfill(3)}"
            supervisor.supervisor_unique_id = real_uid

            await db.commit()
            logger.info(f"STEP 3: Atomic Commit Success for {real_uid}")

            return await self.get(db, pk_id=supervisor.id, with_relations=True)

        except Exception as e:
            logger.error(f"ATOMIC_ERROR: {str(e)}")
            await db.rollback()
            raise e

    async def get_supervisors_for_assignment(self, db: AsyncSession) -> List[Supervisor]:
        """
        Fetches supervisors and computes the asset types they are assigned to.
        This is a specialized query for the 'Assign Supervisor' UI.
        """
        try:
            # 1. Fetch all supervisors with their assigned projects and assets
            query = self._apply_eager_loading(
                select(self.model).options(
                    selectinload(self.model.projects).selectinload(Project.asset)
                )
            ).where(self.model.is_deleted == 0)

            result = await db.execute(query)
            supervisors = result.unique().scalars().all()

            # 2. Compute the asset types for each supervisor
            for supervisor in supervisors:
                # Using a set to avoid duplicate asset names (e.g., DRS, DRS)
                unique_asset_names = {
                    project.asset.asset_name
                    for project in supervisor.projects
                    if project.asset
                }
                supervisor.asset_types = list(unique_asset_names)
                supervisor.agency_name = supervisor.agency_name
                supervisor.geo_area = supervisor.geo_area.ga_area_name if supervisor.geo_area else None

            return supervisors
        except Exception as e:
            logger.error(f"Error in get_supervisors_for_assignment: {str(e)}", exc_info=True)
            raise e

    async def _get_asset_types_for_supervisor(self, db: AsyncSession, supervisor_id: int) -> List[str]:
        """
        Computes the unique asset types for a specific supervisor.
        Returns a list of asset type names.
        """
        query = select(Project.asset_id).where(
            Project.supervisor_id == supervisor_id,
            Project.is_deleted == 0
        ).distinct()

        result = await db.execute(query)
        asset_ids = result.scalars().all()

        if not asset_ids:
            return []

        from ..assets.models import Asset
        asset_query = select(Asset.asset_name).where(Asset.id.in_(asset_ids))
        asset_result = await db.execute(asset_query)
        asset_names = asset_result.scalars().all()

        return list(asset_names)

    async def upsert_from_sync(self, db: AsyncSession, data: dict) -> Supervisor:
        """
        Production-grade Supervisor sync with Fuzzy Asset Matching.
        """
        email = data.get("email")
        logger.info(f"--- SUPERVISOR SYNC START: {email} ---")

        try:
            # 1. Resolve Geographical Area
            from app.modules.geoarea.models import GeographicalArea
            geo_code = str(data.get("geo_area_code") or data.get("ga_area_code"))
            ga_id = await db.scalar(select(GeographicalArea.id).where(GeographicalArea.ga_area_code == geo_code))

            if not ga_id:
                logger.warning(f"SYNC_DATA_ISSUE: GeoArea code '{geo_code}' not found for Supervisor {email}.")

            # 2. Sync User Identity
            user = await user_service.get_by_email(db, email=email)
            if user:
                user.full_name = data.get("full_name")
                user.role = UserRole.SUPERVISOR
                user.updated_by = 1
            else:
                user = await user_service.create(
                    db, obj_in=UserCreate(
                        email=email, password=settings.EXTERNAL_SYNC_DEFAULT_PASSWORD, 
                        full_name=data.get("full_name"), role=UserRole.SUPERVISOR
                    ), actor_id=1, commit=False
                )
            await db.flush()

            # 3. --- FUZZY ASSET SYNC ---
            if "asset_types" in data and data["asset_types"]:
                from app.modules.assets.models import Asset
                from app.modules.users.models import user_asset_association
                from sqlalchemy import or_, delete, insert, literal, func

                incoming_raw_names = data.get("asset_types", [])
                asset_ids_to_link = set()

                for raw_name in incoming_raw_names:
                    search_term = raw_name.strip()
                    query = select(Asset.id).where(or_(
                        Asset.asset_name.ilike(f"%{search_term}%"),
                        literal(search_term).ilike(func.concat('%', Asset.asset_name, '%'))
                    ))
                    res = await db.execute(query)
                    for aid in res.scalars().all():
                        asset_ids_to_link.add(aid)

                logger.info(f"SUP_FUZZY_MATCH: Input {incoming_raw_names} matched DB IDs: {list(asset_ids_to_link)}")

                await db.execute(delete(user_asset_association).where(user_asset_association.c.user_id == user.id))
                for a_id in asset_ids_to_link:
                    await db.execute(insert(user_asset_association).values(user_id=user.id, asset_id=a_id))

            # 4. Sync Supervisor Profile
            supervisor = await db.scalar(select(self.model).where(self.model.user_id == user.id))

            if supervisor:
                logger.info(f"SYNC_PROFILE: Updating Supervisor ID {supervisor.id}")
                supervisor.full_name = data.get("full_name")
                supervisor.mobile_number = data.get("mobile_number")
                supervisor.geo_area_id = ga_id
                supervisor.updated_by = 1
            else:
                logger.info(f"SYNC_PROFILE: Creating new Supervisor Profile for {email}")
                supervisor = Supervisor(
                    user_id=user.id,
                    full_name=data.get("full_name"),
                    mobile_number=data.get("mobile_number"),
                    geo_area_id=ga_id,
                    supervisor_unique_id="GENERATING...", 
                    created_by=1
                )
                db.add(supervisor)
                await db.flush()
                supervisor.supervisor_unique_id = f"SUP-{str(supervisor.id).zfill(3)}"

            await db.flush()
            logger.info(f"--- SUPERVISOR SYNC SUCCESS: {email} ---")
            return supervisor

        except Exception as e:
            logger.error(f"--- SUPERVISOR SYNC FAILED: {email} | Error: {str(e)} ---")
            raise e
    # async def upsert_from_sync(self, db: AsyncSession, data: dict) -> Supervisor:
    #     email = data.get("email")
    #
    #     # 1. User Identity Sync
    #     user = await user_service.get_by_email(db, email=email)
    #     if not user:
    #         user = await user_service.create(
    #             db, obj_in=UserCreate(
    #                 email=email, password=settings.EXTERNAL_SYNC_DEFAULT_PASSWORD,
    #                 full_name=data.get("full_name"), role=UserRole.SUPERVISOR
    #             ), actor_id=1, commit=False
    #         )
    #         await db.flush()
    #
    #     # 2. Supervisor Profile Sync
    #     supervisor = await db.scalar(select(self.model).where(self.model.user_id == user.id))
    #
    #     if supervisor:
    #         supervisor.full_name = data.get("full_name")
    #         supervisor.mobile_number = data.get("mobile_number")
    #     else:
    #         # --- THE AUTO-GEN LOGIC ---
    #         supervisor = self.model(
    #             user_id=user.id,
    #             full_name=data.get("full_name"),
    #             mobile_number=data.get("mobile_number"),
    #             supervisor_unique_id="GENERATING...",
    #             created_by=1
    #         )
    #         db.add(supervisor)
    #         await db.flush()
    #         supervisor.supervisor_unique_id = f"SUP-{str(supervisor.id).zfill(3)}"
    #
    #     await db.flush()
    #     return supervisor

service = SupervisorService(Supervisor)