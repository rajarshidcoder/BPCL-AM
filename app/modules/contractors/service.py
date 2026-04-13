from __future__ import annotations
import logging
from typing import List

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, joinedload

from app.modules.common.base_service import BaseService
from app.core.config import settings
from app.core.enums import UserRole
from app.modules.users.schemas import UserCreate
from app.modules.users.service import user_service
from .models import Contractor
from .schemas import ContractorCreate, ContractorUpdate
from ..projects.models import Project
from ..users.models import User

logger = logging.getLogger(__name__)


class ContractorService(BaseService[Contractor, ContractorCreate, ContractorUpdate]):

    def _apply_eager_loading(self, query: Select) -> Select:
        query = super()._apply_eager_loading(query)
        return query.options(
            selectinload(self.model.projects),
            selectinload(self.model.supervisors),
            joinedload(self.model.geo_area),
            joinedload(self.model.user),
            joinedload(self.model.user).selectinload(User.specialized_assets)

        )

    async def get_multi(self, db: AsyncSession, *, skip: int = 0, limit: int = 100, with_relations: bool = False) -> \
    List[Contractor]:
        """
        Overrides the base get_multi to include Asset Type calculation for the UI.
        """
        try:
            # 1. Fetch data using eager loading for Assets
            query = select(self.model).options(
                joinedload(self.model.user),
                joinedload(self.model.geo_area),
                selectinload(self.model.projects).selectinload(Project.asset)
            ).where(self.model.is_deleted == 0).offset(skip).limit(limit)

            result = await db.execute(query)
            contractors = result.unique().scalars().all()

            # 2. Calculate the 'Asset Types' tags for the Figma UI
            for contractor in contractors:
                unique_assets = {
                    p.asset.asset_name
                    for p in contractor.projects
                    if p.asset and p.is_deleted == 0
                }
                contractor.asset_types = list(unique_assets)

            return contractors
        except Exception as e:
            logger.error(f"Error fetching contractors list: {str(e)}", exc_info=True)
            raise e

    async def create_contractor_with_user(
            self, db: AsyncSession, *, obj_in: ContractorCreate, actor_id: int
    ) -> Contractor:
        logger.info(f"--- ATOMIC CONTRACTOR CREATE (Email: {obj_in.user.email}) ---")

        try:
            # 1. Check if user already exists with this email
            existing_user = await user_service.get_by_email(db, email=obj_in.user.email)

            if existing_user:
                # Update existing user
                logger.info(f"User with email {obj_in.user.email} already exists (id={existing_user.id}). Updating...")
                existing_user.full_name = obj_in.contractor_name
                existing_user.role = UserRole.CONTRACTOR
                existing_user.updated_by = actor_id
                # Don't update password if user exists
                await db.flush()
                user = existing_user
            else:
                # Create new user
                logger.info(f"Creating new user with email {obj_in.user.email}")
                user = await user_service.create(
                    db,
                    obj_in=UserCreate(
                        email=obj_in.user.email,
                        password=obj_in.user.password,
                        full_name=obj_in.contractor_name,
                        role=UserRole.CONTRACTOR,
                    ),
                    actor_id=actor_id,
                    commit=False,
                )

            # 2. Create Contractor with placeholder ID
            new_contractor = Contractor(
                contractor_unique_id="PENDING",  # Placeholder to satisfy NOT NULL
                contractor_name=obj_in.contractor_name,
                agency_name=obj_in.agency_name,  # <-- ADDED
                mobile_number=obj_in.mobile_number,
                address=obj_in.address,
                city=obj_in.city,
                state=obj_in.state,
                pincode=obj_in.pincode,
                geo_area_id=obj_in.geo_area_id,
                user_id=user.id,
                created_by=actor_id,
            )
            db.add(new_contractor)
            await db.flush()  # Flush to get the primary key (new_contractor.id)

            # 3. Auto-generate the real unique ID
            new_contractor.contractor_unique_id = f"CON-{str(new_contractor.id).zfill(3)}"

            # 4. Final Commit
            await db.commit()
            logger.info(f"--- SUCCESS: Contractor {new_contractor.contractor_unique_id} committed ---")

            return await self.get(db, pk_id=new_contractor.id, with_relations=True)

        except Exception as e:
            await db.rollback()
            raise e
    async def upsert_from_sync(self, db: AsyncSession, data: dict) -> Contractor:
        email = data.get("email")
        logger.info(f"--- SYNC START: {email} ---")

        try:
            # 1. Resolve Geographical Area
            from app.modules.geoarea.models import GeographicalArea
            geo_code = str(data.get("geo_area_code") or data.get("ga_area_code"))
            ga_id = await db.scalar(select(GeographicalArea.id).where(GeographicalArea.ga_area_code == geo_code))

            # 2. Sync User Identity
            user = await user_service.get_by_email(db, email=email)
            if user:
                user.full_name = data.get("full_name")
                user.role = UserRole.CONTRACTOR
            else:
                user = await user_service.create(
                    db, obj_in=UserCreate(
                        email=email, password=settings.EXTERNAL_SYNC_DEFAULT_PASSWORD, 
                        full_name=data.get("full_name"), role=UserRole.CONTRACTOR
                    ), actor_id=1, commit=False
                )
            await db.flush()

            # 3. --- THE FUZZY ASSET SYNC (SENIOR LOGIC) ---
            if "asset_types" in data and data["asset_types"]:
                from app.modules.assets.models import Asset
                from app.modules.users.models import user_asset_association
                from sqlalchemy import or_, delete, insert, literal, func

                incoming_raw_names = data.get("asset_types", [])
                asset_ids_to_link = set()

                for raw_name in incoming_raw_names:
                    search_term = raw_name.strip()

                    # Logic: Find Asset if:
                    # A) DB Name is inside the Payload string (e.g. DB has 'DRS', Payload has 'DRS Construction')
                    # B) Payload string is inside the DB Name (e.g. DB has 'Steel Pipeline', Payload has 'Steel')
                    query = select(Asset.id).where(or_(
                        Asset.asset_name.ilike(f"%{search_term}%"),
                        literal(search_term).ilike(func.concat('%', Asset.asset_name, '%'))
                    ))

                    res = await db.execute(query)
                    found_ids = res.scalars().all()
                    for aid in found_ids:
                        asset_ids_to_link.add(aid)

                logger.info(f"FUZZY_MATCH_RESULT: Input {incoming_raw_names} matched DB IDs: {list(asset_ids_to_link)}")

                # Update the Bridge Table
                await db.execute(delete(user_asset_association).where(user_asset_association.c.user_id == user.id))
                if asset_ids_to_link:
                    for a_id in asset_ids_to_link:
                        await db.execute(insert(user_asset_association).values(user_id=user.id, asset_id=a_id))

            # 4. Sync Contractor Profile
            query = select(self.model).where(self.model.user_id == user.id)
            contractor = await db.scalar(query)

            if contractor:
                contractor.contractor_name = data.get("full_name")
                contractor.agency_name = data.get("agency_name")
                contractor.mobile_number = data.get("mobile_number")
                contractor.geo_area_id = ga_id
            else:
                contractor = self.model(
                    user_id=user.id,
                    contractor_name=data.get("full_name"),
                    agency_name=data.get("agency_name"),
                    mobile_number=data.get("mobile_number"),
                    geo_area_id=ga_id,
                    contractor_unique_id="GENERATING...", 
                    created_by=1
                )
                db.add(contractor)
                await db.flush()
                contractor.contractor_unique_id = f"CON-{str(contractor.id).zfill(3)}"

            await db.flush()
            logger.info(f"--- SYNC SUCCESS: {email} processed ---")
            return contractor

        except Exception as e:
            logger.error(f"--- SYNC FAILED: {email} | Error: {str(e)} ---")
            raise e
 
 
    # async def upsert_from_sync(self, db: AsyncSession, data: dict) -> Contractor:
    #     """
    #     Production-grade sync: Handles User, Contractor, and Asset Association.
    #     """
    #     email = data.get("email")
    #     logger.info(f"SYNC_START: Processing Contractor sync for {email}")

    #     try:
    #         # 1. Resolve Geographical Area
    #         from app.modules.geoarea.models import GeographicalArea
    #         geo_code = str(data.get("geo_area_code"))
    #         ga_id = await db.scalar(select(GeographicalArea.id).where(GeographicalArea.ga_area_code == geo_code))

    #         if not ga_id:
    #             logger.warning(
    #                 f"SYNC_DATA_ISSUE: GeoArea code '{geo_code}' not found for {email}. Proceeding with NULL.")

    #         # 2. Sync User Identity Table
    #         user = await user_service.get_by_email(db, email=email)
    #         if user:
    #             logger.info(f"SYNC_USER: Updating existing User ID {user.id} for {email}")
    #             user.full_name = data.get("full_name")
    #             user.role = UserRole.CONTRACTOR
    #             user.updated_by = 1
    #         else:
    #             logger.info(f"SYNC_USER: Creating new User identity for {email}")
    #             user = await user_service.create(
    #                 db, obj_in=UserCreate(
    #                     email=email, password="EXTERNAL_SYNC_USER",
    #                     full_name=data.get("full_name"), role=UserRole.CONTRACTOR
    #                 ), actor_id=1, commit=False
    #             )
    #         await db.flush()

    #         # 3. Sync Asset Specialization (Many-to-Many Bridge Table)
    #         if "asset_types" in data and data["asset_types"]:
    #             from app.modules.assets.models import Asset
    #             incoming_names = data.get("asset_types", [])

    #             # 1. Fetch matching assets
    #             asset_res = await db.execute(select(Asset).where(Asset.asset_name.in_(incoming_names)))
    #             found_assets = asset_res.scalars().all()
    #             found_names = [a.asset_name for a in found_assets]

    #             # 2. THE SENIOR CHECK: Identify what is missing
    #             missing_assets = set(incoming_names) - set(found_names)
    #             if missing_assets:
    #                 # We log a warning so the Admin knows to add these new Assets to the Master Table
    #                 logger.warning(f"SYNC_GAP: User {email} has unknown assets: {missing_assets}. "
    #                                f"These were skipped. Please add them to the Assets table.")

    #             # 3. Link only the found ones
    #             user.specialized_assets = list(found_assets)
    #             logger.info(f"SYNC_ASSETS: Linked {len(found_assets)} assets to User {user.id}")

    #         # 4. Sync Contractor Profile Table
    #         query = select(self.model).where(self.model.user_id == user.id)
    #         contractor = await db.scalar(query)

    #         if contractor:
    #             logger.info(f"SYNC_PROFILE: Updating Contractor Profile ID {contractor.id}")
    #             contractor.contractor_name = data.get("full_name")
    #             contractor.agency_name = data.get("agency_name")
    #             contractor.mobile_number = data.get("mobile_number")
    #             contractor.geo_area_id = ga_id
    #             contractor.updated_by = 1
    #         else:
    #             logger.info(f"SYNC_PROFILE: Creating new Contractor Profile for User {user.id}")
    #             contractor = self.model(
    #                 user_id=user.id,
    #                 contractor_name=data.get("full_name"),
    #                 agency_name=data.get("agency_name"),
    #                 mobile_number=data.get("mobile_number"),
    #                 geo_area_id=ga_id,
    #                 contractor_unique_id="GENERATING...",
    #                 created_by=1
    #             )
    #             db.add(contractor)
    #             await db.flush()

    #             # Generate unique formatted ID
    #             contractor.contractor_unique_id = f"CON-{str(contractor.id).zfill(3)}"
    #             logger.info(f"SYNC_COMPLETE: Created Contractor {contractor.contractor_unique_id}")

    #         await db.flush()
    #         return contractor

    #     except Exception as e:
    #         logger.error(f"SYNC_ERROR: Failed to sync contractor {email}. Error: {str(e)}")
    #         raise e
    # async def upsert_from_sync(self, db: AsyncSession, data: dict) -> Contractor:
    #     email = data.get("email")
    #     mobile_number = data.get("mobile_number")
    #
    #     # 1. User Identity Sync
    #     user = await user_service.get_by_email(db, email=email)
    #     if not user:
    #         user = await user_service.create(
    #             db,
    #             obj_in=UserCreate(
    #                 email=email, password=settings.EXTERNAL_SYNC_DEFAULT_PASSWORD,
    #                 full_name=data.get("full_name"), role=UserRole.CONTRACTOR
    #             ),
    #             actor_id=1, commit=False
    #         )
    #         await db.flush()
    #
    #     # 2. Contractor Profile Sync (prefer user match, fall back to mobile)
    #     contractor = await db.scalar(select(self.model).where(self.model.user_id == user.id))
    #     if not contractor and mobile_number:
    #         contractor = await db.scalar(select(self.model).where(self.model.mobile_number == mobile_number))
    #
    #     if contractor:
    #         logger.info(f"SYNC: Updating Contractor: {email}")
    #         contractor.contractor_name = data.get("full_name")
    #         contractor.agency_name = data.get("agency_name")
    #         contractor.mobile_number = data.get("mobile_number")
    #         if contractor.user_id is None:
    #             contractor.user_id = user.id
    #         elif contractor.user_id != user.id:
    #             logger.warning(
    #                 "SYNC: Existing contractor mobile matches but user differs; leaving user_id unchanged."
    #             )
    #     else:
    #         logger.info(f"SYNC: Creating New Contractor: {email}")
    #         # --- THE AUTO-GEN LOGIC ---
    #         contractor = self.model(
    #             user_id=user.id,
    #             contractor_name=data.get("full_name"),
    #             agency_name=data.get("agency_name"),
    #             mobile_number=data.get("mobile_number"),
    #             # We use a placeholder to bypass the database 'NOT NULL' check
    #             contractor_unique_id="GENERATING...",
    #             created_by=1
    #         )
    #         db.add(contractor)
    #         # This flush tells the DB to give us the next Primary Key 'id'
    #         await db.flush()
    #
    #         # Now we use that ID to create the real formatted ID
    #         contractor.contractor_unique_id = f"CON-{str(contractor.id).zfill(3)}"
    #         logger.info(f"SYNC: Generated Auto-ID: {contractor.contractor_unique_id}")
    #
    #     await db.flush()
    #     return contractor

service = ContractorService(Contractor)

 