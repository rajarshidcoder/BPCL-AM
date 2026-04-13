import logging
from typing import List

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from fastapi import HTTPException

from app.modules.common.base_service import BaseService
from app.core.security import hash_password
from .models import User
from .schemas import UserCreate, UserUpdate
from app.modules.projects.models import Project
from app.modules.assets.models import Asset
from sqlalchemy import distinct

from ..contractors.models import Contractor
from ..supervisor.models import Supervisor
from ..tpi_engineers.models import TpiEngineer
from ...core.enums import UserRole

logger = logging.getLogger(__name__)


class UserService(BaseService[User, UserCreate, UserUpdate]):
    """User service without transaction ownership."""

    async def create(
        self,
        db: AsyncSession,
        *,
        obj_in: UserCreate,
        actor_id: int | None,
        commit: bool = True,
    ) -> User:
        """Creates a user and commits the transaction explicitly."""
        try:
            logger.debug("[UserService] create start: email=%s commit=%s", obj_in.email, commit)

            user = User(
                email=obj_in.email,
                full_name=obj_in.full_name,
                role=obj_in.role,
                hashed_password=hash_password(obj_in.password),
                created_by=actor_id,
            )

            db.add(user)
            await db.flush()
            logger.info("[UserService] user flushed id=%s email=%s", getattr(user, "id", None), user.email)
            if commit:
                await db.commit()
                logger.debug("[UserService] committed user creation for email=%s", obj_in.email)
            await db.refresh(user)

            return user

        except Exception:
            logger.exception("[UserService] error creating user email=%s", obj_in.email)
            await db.rollback()
            raise

    async def get_by_email(
        self,
        db: AsyncSession,
        *,
        email: str
    ) -> User | None:
        try:
            result = await db.execute(
                select(self.model).where(self.model.email == email)
            )
            return result.scalar_one_or_none()
        except Exception as e:
            logger.error(f"Error fetching user by email {email}: {str(e)}", exc_info=True)
            raise e

    async def get_or_create_by_external_data(
    self,
    db: AsyncSession,
    *,
    external_user_data: dict
) -> User:
        """
        JIT provisioning from PNG external auth.
        Creates or syncs user using admin_id + email.
        """
    
        try:
            admin_id = external_user_data.get("admin_id")
            email = external_user_data.get("email")
    
            if not admin_id:
                raise ValueError("external_user_data must contain 'admin_id'")
            if not email:
                raise ValueError("external_user_data must contain 'email'")

            external_role = external_user_data.get("user_role", "").upper()
    
            role_mapping = {
                "CONTRACTOR": UserRole.CONTRACTOR,
                "TPI_ENGINEER": UserRole.TPI_ENGINEER,
                "TPI-ENGINEER": UserRole.TPI_ENGINEER,
                "SUPERVISOR": UserRole.SUPERVISOR,
                "BPCL_ENGINEER": UserRole.BPCL_ENGINEER,
                "BPCL-ENGINEER": UserRole.BPCL_ENGINEER,
                "ASSET-SUPERVISOR": UserRole.SUPERVISOR,
                "ASSET-CONTRACTOR": UserRole.CONTRACTOR,
                "ASSET-SUB-ADMIN": UserRole.BPCL_ENGINEER,
                "BPCL_ADMIN": UserRole.TM,
                "BPCL-ADMIN": UserRole.TM,
                "BPCL-SUB-ADMIN": UserRole.BPCL_ENGINEER,
                "ENGINEER": UserRole.TPI_ENGINEER,
            }
    
            mapped_role = role_mapping.get(external_role)
    
            if mapped_role is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"User role '{external_role}' not mapped in system."
                )
    
            existing_user = await self.get_by_email(db, email=email)

            if existing_user:
                updated = False
    
                if existing_user.admin_id != admin_id:
                    existing_user.admin_id = admin_id
                    updated = True
    
                if existing_user.role != mapped_role:
                    existing_user.role = mapped_role
                    updated = True
    
                is_active = external_user_data.get("is_active", True)
                if existing_user.is_active != is_active:
                    existing_user.is_active = is_active
                    updated = True
    
                if updated:
                    db.add(existing_user)
                    await db.commit()
                    await db.refresh(existing_user)
    
                logger.info(
                    f"Synced existing user id={existing_user.id}, admin_id={admin_id}"
                )
    
                return existing_user

            first_name = external_user_data.get("first_name", "")
            last_name = external_user_data.get("last_name", "")
            full_name = f"{first_name} {last_name}".strip() or "External User"
    
            new_user = User(
                email=email,
                full_name=full_name,
                admin_id=admin_id,
                hashed_password=None,   
                role=mapped_role,
                is_active=external_user_data.get("is_active", True),
            )
    
            db.add(new_user)
            await db.commit()
            await db.refresh(new_user)
    
            logger.info(
                f"Created new external user id={new_user.id}, admin_id={admin_id}"
            )
    
            return new_user
    
        except Exception as e:
            logger.error(
                f"Error in get_or_create_by_external_data: {str(e)}",
                exc_info=True
            )
            await db.rollback()
            raise

    async def update(
        self,
        db: AsyncSession,
        *,
        db_obj: User,
        obj_in: UserUpdate,
        actor_id: int
    ) -> User:
        """Updates user with any provided fields."""
        try:
            update_data = obj_in.model_dump(exclude_unset=True)
            
            for field, value in update_data.items():
                if hasattr(db_obj, field):
                    setattr(db_obj, field, value)
            
            db_obj.updated_by = actor_id
            await db.commit()
            await db.refresh(db_obj)
            
            logger.info(f"Updated user id={db_obj.id}")
            return db_obj
        except Exception as e:
            logger.error(f"Error updating user {db_obj.id}: {str(e)}", exc_info=True)
            await db.rollback()
            raise e

    async def delete_user(
        self,
        db: AsyncSession,
        *,
        pk_id: int,
        actor_id: int
    ) -> User:
        """Soft delete user by setting is_deleted=1 and is_active=0."""
        try:
            user = await self.get(db, pk_id=pk_id)
            if not user:
                raise HTTPException(status_code=404, detail="User not found")
            
            user.is_deleted = 1
            user.is_active = False
            user.updated_by = actor_id
            
            await db.commit()
            await db.refresh(user)
            
            logger.info(f"Soft deleted user id={pk_id}")
            return user
        except Exception as e:
            logger.error(f"Error deleting user {pk_id}: {str(e)}", exc_info=True)
            await db.rollback()
            raise e

    async def get_assigned_asset_types_for_user(self, db: AsyncSession, *, user: User) -> List[Asset]:
        """
        Performs a complex query to find all unique asset types a user is involved with.
        """
        try:
            # 1. Start a query on the Asset model.
            # 2. Use distinct() to ensure we only get each asset type once (e.g., one "DRS", not five).
            query = select(Asset).distinct(Asset.id)

            # 3. Join from Asset to Project.
            query = query.join(Project, Asset.id == Project.asset_id)

            # 4. Apply the exact same role-based filtering logic from the ProjectService.
            #    This is the crucial part that filters the projects.
            if user.role == UserRole.BPCL_ENGINEER:
                query = query.where(Project.created_by == user.id)
            elif user.role == UserRole.CONTRACTOR:
                query = query.join(Contractor, Project.contractor_id == Contractor.id).where(Contractor.user_id == user.id)
            elif user.role == UserRole.TPI_ENGINEER:
                query = query.join(TpiEngineer, Project.tpi_engineer_id == TpiEngineer.id).where(
                    TpiEngineer.user_id == user.id)
            elif user.role == UserRole.SUPERVISOR:
                query = query.join(Supervisor, Project.supervisor_id == Supervisor.id).where(Supervisor.user_id == user.id)
            elif user.role in [UserRole.ADMIN, UserRole.TM]:
                # Admins and TMs see all asset types. We don't need an extra filter.
                pass
            else:
                return []  # Other roles see nothing.

            result = await db.execute(query)
            return result.scalars().all()
        except Exception as e:
            logger.error(f"Error fetching assigned asset types for user {user.id}: {str(e)}", exc_info=True)
            raise e


user_service = UserService(User)
