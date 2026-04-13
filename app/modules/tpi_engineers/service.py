from __future__ import annotations
import logging
from typing import List

from sqlalchemy import select, Select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, joinedload

from app.modules.common.base_service import BaseService
from app.core.config import settings
from app.core.enums import UserRole
from app.modules.users.schemas import UserCreate
from app.modules.users.service import user_service
from .models import TpiEngineer
from .schemas import TpiEngineerCreate, TpiEngineerUpdate
from ..projects.models import Project
from ..users.models import User

logger = logging.getLogger(__name__)


class TpiEngineerService(BaseService[TpiEngineer, TpiEngineerCreate, TpiEngineerUpdate]):

    def _apply_eager_loading(self, query: Select) -> Select:
        query = super()._apply_eager_loading(query)
        return query.options(
            selectinload(self.model.projects),
            joinedload(self.model.geo_area),
            joinedload(self.model.user),
            joinedload(self.model.user).selectinload(User.specialized_assets)
        )

    async def create_tpi_with_user(
            self, db: AsyncSession, *, obj_in: TpiEngineerCreate, actor_id: int
    ) -> TpiEngineer:
        logger.info(f"--- ATOMIC TPI CREATE (Email: {obj_in.user.email}) ---")
        try:
            # 1. Check if user already exists with this email
            existing_user = await user_service.get_by_email(db, email=obj_in.user.email)

            if existing_user:
                # Update existing user
                logger.info(f"User with email {obj_in.user.email} already exists (id={existing_user.id}). Updating...")
                existing_user.full_name = obj_in.engineer_name
                existing_user.role = UserRole.TPI_ENGINEER
                existing_user.updated_by = actor_id
                # Don't update password if user exists
                await db.flush()
                new_user = existing_user
            else:
                # Create new user
                logger.info(f"Creating new user with email {obj_in.user.email}")
                new_user = await user_service.create(
                    db,
                    obj_in=UserCreate(
                        email=obj_in.user.email,
                        password=obj_in.user.password,
                        full_name=obj_in.engineer_name,
                        role=UserRole.TPI_ENGINEER
                    ),
                    actor_id=actor_id,
                    commit=False
                )

            # 2. Create TPI Engineer with placeholder ID
            new_tpi = TpiEngineer(
                tpi_unique_id="PENDING",  # Placeholder to satisfy NOT NULL
                engineer_name=obj_in.engineer_name,
                mobile_number=obj_in.mobile_number,
                agency_name=obj_in.agency_name,
                geo_area_id=obj_in.geo_area_id,
                user_id=new_user.id,
                created_by=actor_id
            )
            db.add(new_tpi)
            await db.flush()  # Flush to get the primary key (new_tpi.id)

            # 3. Auto-generate the real unique ID
            new_tpi.tpi_unique_id = f"TPI-{str(new_tpi.id).zfill(3)}"

            # 4. Final Commit
            await db.commit()
            logger.info(f"--- SUCCESS: TPI {new_tpi.tpi_unique_id} committed ---")

            return await self.get(db, pk_id=new_tpi.id, with_relations=True)

        except Exception as e:
            await db.rollback()
            raise e

    async def get_multi(self, db: AsyncSession, *, skip: int = 0, limit: int = 100, with_relations: bool = False) -> \
            List[TpiEngineer]:
        """
        Overrides the base get_multi to compute Asset Type tags for TPI Engineers.
        """
        try:
            # 1. Fetch TPIs with their Projects and the Assets linked to those projects
            query = select(self.model).options(
                joinedload(self.model.user),
                joinedload(self.model.geo_area),
                selectinload(self.model.projects).selectinload(Project.asset)
            ).where(self.model.is_deleted == 0).offset(skip).limit(limit)

            result = await db.execute(query)
            engineers = result.unique().scalars().all()

            # 2. Calculate the unique 'Asset Types' for each TPI Engineer
            for engineer in engineers:
                unique_assets = {
                    p.asset.asset_name
                    for p in engineer.projects
                    if p.asset and p.is_deleted == 0
                }
                engineer.asset_types = list(unique_assets)

            return engineers
        except Exception as e:
            logger.error(f"Error in get_multi: {str(e)}", exc_info=True)
            raise e

    async def _get_asset_types_for_tpi(self, db: AsyncSession, tpi_id: int) -> List[str]:
        """
        Computes the unique asset types for a specific TPI engineer.
        Returns a list of asset type names.
        """
        query = select(Project.asset_id).where(
            Project.tpi_engineer_id == tpi_id,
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

    async def upsert_from_sync(self, db: AsyncSession, data: dict) -> TpiEngineer:
        """
        Production-grade TPI sync: Manages Identity, Profile, and Asset Specialization.
        """
        email = data.get("email")
        logger.info(f"SYNC_START: Processing TPI Engineer sync for {email}")

        try:
            # 1. Resolve internal GeographicalArea PK
            from app.modules.geoarea.models import GeographicalArea
            geo_code = str(data.get("geo_area_code"))
            ga_id = await db.scalar(select(GeographicalArea.id).where(GeographicalArea.ga_area_code == geo_code))

            if not ga_id:
                logger.warning(f"SYNC_DATA_ISSUE: GeoArea code '{geo_code}' not found in master data for TPI {email}.")

            # 2. Sync User Identity (Auth Layer)
            user = await user_service.get_by_email(db, email=email)
            if user:
                logger.info(f"SYNC_USER: Updating existing User ID {user.id} for TPI {email}")
                user.full_name = data.get("full_name")
                user.role = UserRole.TPI_ENGINEER
                user.updated_by = 1
            else:
                logger.info(f"SYNC_USER: Creating new TPI User identity for {email}")
                user = await user_service.create(
                    db, obj_in=UserCreate(
                        email=email, password=settings.EXTERNAL_SYNC_DEFAULT_PASSWORD,
                        full_name=data.get("full_name"), role=UserRole.TPI_ENGINEER
                    ), actor_id=1, commit=False
                )
            await db.flush()

            # 3. Sync Asset Specialization (Bridge Table)
            # This allows the TPI to be assigned to specific asset types like 'Steel Pipeline'
            if "asset_types" in data and data["asset_types"]:
                from app.modules.assets.models import Asset
                incoming_names = data.get("asset_types", [])

                # 1. Fetch matching assets
                asset_res = await db.execute(select(Asset).where(Asset.asset_name.in_(incoming_names)))
                found_assets = asset_res.scalars().all()
                found_names = [a.asset_name for a in found_assets]

                # 2. THE SENIOR CHECK: Identify what is missing
                missing_assets = set(incoming_names) - set(found_names)
                if missing_assets:
                    # We log a warning so the Admin knows to add these new Assets to the Master Table
                    logger.warning(f"SYNC_GAP: User {email} has unknown assets: {missing_assets}. "
                                   f"These were skipped. Please add them to the Assets table.")

                # 3. Link only the found ones
                user.specialized_assets = list(found_assets)
                logger.info(f"SYNC_ASSETS: Linked {len(found_assets)} assets to User {user.id}")

            # 4. Sync TPI Profile Table
            query = select(self.model).where(self.model.user_id == user.id)
            tpi = await db.scalar(query)

            if tpi:
                logger.info(f"SYNC_PROFILE: Updating TPI Profile ID {tpi.id}")
                tpi.engineer_name = data.get("full_name")
                tpi.agency_name = data.get("agency_name")
                tpi.mobile_number = data.get("mobile_number")
                tpi.geo_area_id = ga_id
                tpi.updated_by = 1
            else:
                logger.info(f"SYNC_PROFILE: Creating new TPI Profile for User {user.id}")
                tpi = TpiEngineer(
                    user_id=user.id,
                    engineer_name=data.get("full_name"),
                    agency_name=data.get("agency_name") or "External Sync",
                    mobile_number=data.get("mobile_number"),
                    geo_area_id=ga_id,
                    tpi_unique_id="GENERATING...",  # Placeholder for NOT NULL constraint
                    created_by=1
                )
                db.add(tpi)
                await db.flush()

                # Assign final system-formatted ID
                tpi.tpi_unique_id = f"TPI-{str(tpi.id).zfill(3)}"
                logger.info(f"SYNC_COMPLETE: Generated ID {tpi.tpi_unique_id}")

            await db.flush()
            return tpi

        except Exception as e:
            logger.error(f"SYNC_ERROR: TPI sync failed for {email}. Detail: {str(e)}")
            raise e
    # async def upsert_from_sync(self, db: AsyncSession, data: dict) -> TpiEngineer:
    #     """
    #     Sync Logic: Finds or creates a TPI Engineer by email.
    #     Payload expects: email, full_name, mobile_number, agency_name, geo_area_code...
    #     """
    #     email = data.get("email")
    #     if not email:
    #         raise ValueError("Sync failed: email is missing in payload.")
    #
    #     # 1. Resolve internal GeoArea ID from the Sync Code
    #     from ..geoarea.models import GeoArea
    #     ga_id = await db.scalar(select(GeoArea.id).where(GeoArea.geo_area_code == data.get("geo_area_code")))
    #
    #     # 2. Find or Create User Identity
    #     user = await user_service.get_by_email(db, email=email)
    #     if user:
    #         logger.info(f"SYNC: Updating User account for TPI: {email}")
    #         user.full_name = data.get("full_name")
    #         user.updated_by = 1  # System Admin
    #     else:
    #         logger.info(f"SYNC: Creating New User account for TPI: {email}")
    #         user = await user_service.create(
    #             db, obj_in=UserCreate(
    #                 email=email, password=settings.EXTERNAL_SYNC_DEFAULT_PASSWORD,
    #                 full_name=data.get("full_name"), role=UserRole.TPI_ENGINEER
    #             ), actor_id=1, commit=False  # Atomic: let worker handle commit
    #         )
    #     await db.flush()
    #
    #     # 3. Find or Create TPI Profile
    #     query = select(self.model).where(self.model.user_id == user.id)
    #     tpi = await db.scalar(query)
    #
    #     if tpi:
    #         logger.info(f"SYNC: Updating TPI Profile: {email}")
    #         tpi.engineer_name = data.get("full_name")
    #         tpi.mobile_number = data.get("mobile_number")
    #         tpi.agency_name = data.get("agency_name")
    #         tpi.geo_area_id = ga_id
    #         tpi.updated_by = 1
    #     else:
    #         logger.info(f"SYNC: Creating New TPI Profile: {email}")
    #         # --- THE AUTO-ID LOGIC (Placeholder Pattern) ---
    #         tpi = TpiEngineer(
    #             engineer_name=data.get("full_name"),
    #             mobile_number=data.get("mobile_number"),
    #             agency_name=data.get("agency_name"),
    #             user_id=user.id,
    #             geo_area_id=ga_id,
    #             tpi_unique_id="GENERATING...",  # Placeholder to satisfy NOT NULL
    #             created_by=1
    #         )
    #         db.add(tpi)
    #
    #         # This flush tells Postgres to generate the Primary Key 'id'
    #         await db.flush()
    #
    #         # Now generate and assign the real TPI-XXX ID
    #         tpi.tpi_unique_id = f"TPI-{str(tpi.id).zfill(3)}"
    #         logger.info(f"SYNC: Generated Auto-ID: {tpi.tpi_unique_id}")
    #
    #     await db.flush()
    #     return tpi

service = TpiEngineerService(TpiEngineer)