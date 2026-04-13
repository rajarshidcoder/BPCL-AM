from __future__ import annotations
from typing import Type, TypeVar, Generic, List, Any, Optional, Tuple, Dict, Callable
from enum import Enum

from sqlalchemy import select, Select, func, Column, desc, asc, or_, and_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from pydantic import BaseModel

from app.core.database import Base

ModelType = TypeVar("ModelType", bound=Base)
CreateSchemaType = TypeVar("CreateSchemaType", bound=BaseModel)
UpdateSchemaType = TypeVar("UpdateSchemaType", bound=BaseModel)


class SortOrder(str, Enum):
    """Enum for sort order direction."""
    ASC = "asc"
    DESC = "desc"


async def get_available_statuses_with_counts(
    db: AsyncSession,
    base_query: Select,
    model: Type,
) -> List[tuple]:
    """Returns (id, name, count) for statuses in base_query."""
    from app.modules.status.models import Status
    
    subq = base_query.with_only_columns(model.id, model.status_id).subquery()
    avail_q = (
        select(Status.id, Status.status_name, func.count(subq.c.id))
        .join(subq, Status.id == subq.c.status_id)
        .where(Status.is_deleted == 0)
        .group_by(Status.id, Status.status_name)
        .order_by(Status.id)
    )
    result = await db.execute(avail_q)
    return result.all()


async def get_available_asset_types_with_counts(
    db: AsyncSession,
    base_query: Select,
    model: Type,
) -> List[tuple]:
    """Returns (asset_name, count) for assets in base_query."""
    from app.modules.assets.models import Asset
    
    subq = base_query.with_only_columns(model.id, model.asset_id).subquery()
    avail_q = (
        select(Asset.asset_name, func.count(subq.c.id))
        .join(subq, Asset.id == subq.c.asset_id)
        .where(Asset.is_deleted == 0)
        .group_by(Asset.asset_name)
        .order_by(Asset.asset_name)
    )
    result = await db.execute(avail_q)
    return result.all()

async def get_available_sub_activity_types_with_counts(
    db: AsyncSession,
    base_query: Select,
    model: Type,
) -> List[tuple]:
    """Returns (value, count) for sub_activity_types in base_query."""
    if not hasattr(model, 'sub_activity_type'):
         return []
         
    subq = base_query.with_only_columns(model.id, model.sub_activity_type).subquery()
    avail_q = (
        select(subq.c.sub_activity_type, func.count(subq.c.id))
        .group_by(subq.c.sub_activity_type)
        .order_by(subq.c.sub_activity_type)
    )
    result = await db.execute(avail_q)
    return result.all()


async def get_available_creators_with_counts(
    db: AsyncSession,
    base_query: Select,
    model: Type,
) -> List[tuple]:
    """Returns (id, email, full_name, role, count) for creators in base_query."""
    from app.modules.users.models import User
    
    subq = base_query.with_only_columns(model.id, model.created_by).subquery()
    avail_q = (
        select(User.id, User.email, User.full_name, User.role, func.count(subq.c.id))
        .join(subq, User.id == subq.c.created_by)
        .where(User.is_deleted == 0)
        .group_by(User.id, User.email, User.full_name, User.role)
        .order_by(User.full_name)
    )
    result = await db.execute(avail_q)
    return result.all()


async def get_available_geo_areas_with_counts(
    db: AsyncSession,
    base_query: Select,
    model: Type,
) -> List[tuple]:
    """Returns (id, name, count) for geographical areas in base_query."""
    from app.modules.geoarea.models import GeographicalArea
    
    subq = base_query.with_only_columns(model.id, model.geo_area_id).subquery()
    avail_q = (
        select(GeographicalArea.id, GeographicalArea.ga_area_name, func.count(subq.c.id))
        .join(subq, GeographicalArea.id == subq.c.geo_area_id)
        .where(GeographicalArea.is_deleted == 0)
        .group_by(GeographicalArea.id, GeographicalArea.ga_area_name)
        .order_by(GeographicalArea.ga_area_name)
    )
    result = await db.execute(avail_q)
    return result.all()


async def get_available_statuses(
    db: AsyncSession,
    base_query: Select,
    model: Type,
) -> List:
    """Returns distinct Status objects present in the base_query."""
    from app.modules.status.models import Status
    from app.modules.common.base_schemas import StatusInfo

    avail_q = (
        select(Status.id, Status.status_name)
        .where(
            Status.id.in_(base_query.with_only_columns(model.status_id)),
            Status.is_deleted == 0
        )
        .distinct()
        .order_by(Status.id)
    )
    result = await db.execute(avail_q)
    return [StatusInfo(id=row.id, status_name=row.status_name) for row in result.all()]


async def get_available_asset_types(
    db: AsyncSession,
    base_query: Select,
    model: Type,
) -> List[str]:
    """Returns distinct asset names present in the base_query."""
    from app.modules.assets.models import Asset

    avail_q = (
        select(Asset.asset_name)
        .where(
            Asset.id.in_(base_query.with_only_columns(model.asset_id)),
            Asset.is_deleted == 0
        )
        .distinct()
        .order_by(Asset.asset_name)
    )
    result = await db.execute(avail_q)
    return [row.asset_name for row in result.all()]


async def get_available_creators(
    db: AsyncSession,
    base_query: Select,
    model: Type,
) -> List:
    """Returns distinct UserInfo objects (creators) present in the base_query."""
    from app.modules.users.models import User
    from app.modules.common.base_schemas import UserInfo

    avail_q = (
        select(User.id, User.email, User.full_name, User.role)
        .where(
            User.id.in_(base_query.with_only_columns(model.created_by)),
            User.is_deleted == 0
        )
        .distinct()
        .order_by(User.full_name)
    )
    result = await db.execute(avail_q)
    return [UserInfo(id=row.id, email=row.email, full_name=row.full_name, role=row.role) for row in result.all()]


class BaseService(Generic[ModelType, CreateSchemaType, UpdateSchemaType]):
    """Generic async CRUD service without transaction ownership."""

    def __init__(self, model: Type[ModelType]):
        self.model = model

    def _apply_eager_loading(self, query: Select) -> Select:
        if hasattr(self.model, "creator"):
            query = query.options(joinedload(self.model.creator))
        if hasattr(self.model, "updater"):
            query = query.options(joinedload(self.model.updater))
        return query

    def _apply_sorting(
        self,
        query: Select,
        sort_by: Optional[str] = None,
        order: SortOrder = SortOrder.DESC
    ) -> Select:
        """
        Apply sorting to a query.
        
        Args:
            query: SQLAlchemy select query
            sort_by: Field name to sort by (defaults to 'id' if not provided)
            order: Sort order (ASC or DESC)
            
        Returns:
            Query with sorting applied
        """
        if sort_by:
            # Validate that the field exists on the model
            if hasattr(self.model, sort_by):
                sort_column = getattr(self.model, sort_by)
                if order == SortOrder.ASC:
                    query = query.order_by(asc(sort_column))
                else:
                    query = query.order_by(desc(sort_column))
            else:
                # If field doesn't exist, default to id
                if order == SortOrder.ASC:
                    query = query.order_by(asc(self.model.id))
                else:
                    query = query.order_by(desc(self.model.id))
        else:
            # Default sorting by id descending
            query = query.order_by(desc(self.model.id))
        
        return query

    def _apply_search(
        self,
        query: Select,
        search: Optional[str] = None,
        search_fields: Optional[List[str]] = None
    ) -> Select:
        """
        Apply search functionality to a query.
        
        Args:
            query: SQLAlchemy select query
            search: Search term to look for
            search_fields: List of field names to search across. If None, will search common text fields.
                          Supported field types: String columns only
            
        Returns:
            Query with search conditions applied (using OR across all fields)
            
        Example:
            # Search across default fields
            query = service._apply_search(query, search="DRS")
            
            # Search specific fields
            query = service._apply_search(
                query, 
                search="Mumbai", 
                search_fields=["project_name", "city", "project_id"]
            )
        """
        if not search or not search.strip():
            return query
        
        search_term = search.strip()
        
        # Determine which fields to search
        if search_fields:
            # Use explicitly provided search fields
            fields_to_search = search_fields
        else:
            # Auto-detect common searchable fields
            fields_to_search = []
            common_search_fields = [
                # Text-based names and identifiers
                'project_name', 'project_id', 'site_name', 'site_id',
                'asset_name', 'asset_description',
                'sub_activity_type', 
                'name', 'email', 'phone', 'designation',
                'company_name', 'contact_person',
                'status_name',
                # General fields
                'street_address', 'city', 'state', 'pincode',
                'description', 'remarks', 'notes'
            ]
            
            # Check which fields exist on the model
            for field_name in common_search_fields:
                if hasattr(self.model, field_name):
                    fields_to_search.append(field_name)
        
        # Build search conditions (OR logic across all fields)
        search_conditions = []
        from sqlalchemy import String, Text
        
        for field_name in fields_to_search:
            if hasattr(self.model, field_name):
                # Use SQLAlchemy inspection to check if the column is a string type
                try:
                    from sqlalchemy import inspect
                    column = getattr(self.model, field_name)
                    
                    # Ensure we are dealing with a column/attribute that supports ilike
                    # and that it's actually a string/text type in the DB
                    if hasattr(column, "property") and hasattr(column.property, "columns"):
                        col_type = column.property.columns[0].type
                        if not isinstance(col_type, (String, Text)):
                            continue
                    
                    search_conditions.append(column.ilike(f"%{search_term}%"))
                except Exception:
                    # Fallback or skip if inspection fails
                    continue
        
        # Apply OR condition if we have any valid search conditions
        if search_conditions:
            query = query.where(or_(*search_conditions))
        
        return query

    def _apply_filters(
        self,
        query: Select,
        filters: Optional[Dict[str, Any]] = None
    ) -> Select:
        """
        Apply filters to a query.
        
        Args:
            query: SQLAlchemy select query
            filters: Dictionary of field_name -> value filters
                    Supports special filter types:
                    - Exact match: {"field": value}
                    - ILIKE search: {"field__ilike": "pattern"}
                    - IN clause: {"field__in": [value1, value2]}
                    - Range: {"field__gte": value, "field__lte": value}
                    - Asset filter: {"asset_id": value} (works across projects, sites, activities)
                    
        Returns:
            Query with filters applied
        """
        if not filters:
            return query
        
        from sqlalchemy import and_
        from app.modules.sites.models import Site
        from app.modules.projects.models import Project
        
        conditions = []
        join_models = set()
        
        for key, value in filters.items():
            if value is None:
                continue
            
            # Parse filter key for operator and field name
            if "__" in key:
                field_name, operator = key.rsplit("__", 1)
            else:
                field_name, operator = key, "eq"
            
            column = None
            
            # Special handling for asset_id filter across related models
            if field_name == "asset_id" and not hasattr(self.model, "asset_id"):
                # Model doesn't have direct asset_id, need to join through relationships
                table_name = self.model.__tablename__
                
                # Check if this is a Site model (joins through project)
                if hasattr(self.model, "project_id") and table_name == "sites":
                    if Project not in join_models:
                        query = query.join(Project, self.model.project_id == Project.id)
                        join_models.add(Project)
                    column = Project.asset_id
                
                # Check if this is an Activity model (joins through site -> project)
                elif hasattr(self.model, "site_id"):
                    if Site not in join_models:
                        query = query.join(Site, self.model.site_id == Site.id)
                        join_models.add(Site)
                    if Project not in join_models:
                        query = query.join(Project, Site.project_id == Project.id)
                        join_models.add(Project)
                    column = Project.asset_id
            
            # Handle related model filters (site_id, project_id, etc.)
            elif field_name in ["site_id", "project_id"] and not hasattr(self.model, field_name):
                # The target attribute name on the related model
                target_attr = "id" if field_name in ["project_id", "site_id"] else field_name
                
                # CASE: Model -> Site -> Project
                if hasattr(self.model, "site_id"):
                    if Site not in join_models:
                        query = query.join(Site, self.model.site_id == Site.id)
                        join_models.add(Site)
                    
                    if field_name == "site_id":
                        column = Site.id
                    else:
                        if Project not in join_models:
                            query = query.join(Project, Site.project_id == Project.id)
                            join_models.add(Project)
                        column = getattr(Project, target_attr)
                            
                # CASE: Model (Site) -> Project
                elif hasattr(self.model, "project_id") and self.model.__tablename__ == "sites":
                    if Project not in join_models:
                        query = query.join(Project, self.model.project_id == Project.id)
                        join_models.add(Project)
                    column = getattr(Project, target_attr)
            
            # Handle direct model attributes
            elif hasattr(self.model, field_name):
                column = getattr(self.model, field_name)
            
            # Apply the resolved operator to the resolved column
            if column is not None:
                if operator == "eq":
                    conditions.append(column == value)
                elif operator == "ilike":
                    conditions.append(column.ilike(f"%{value}%"))
                elif operator == "in":
                    if isinstance(value, list) and value:
                        conditions.append(column.in_(value))
                elif operator == "gte":
                    conditions.append(column >= value)
                elif operator == "lte":
                    conditions.append(column <= value)
                elif operator == "gt":
                    conditions.append(column > value)
                elif operator == "lt":
                    conditions.append(column < value)
                elif operator == "ne":
                    conditions.append(column != value)
        
        if conditions:
            query = query.where(and_(*conditions))
        
        return query

    async def get(
        self,
        db: AsyncSession,
        *,
        pk_id: Any,
        with_relations: bool = False
    ) -> ModelType | None:
        query = select(self.model).where(self.model.id == pk_id)

        if hasattr(self.model, "is_deleted"):
            query = query.where(self.model.is_deleted == 0)

        if with_relations:
            query = self._apply_eager_loading(query)

        result = await db.execute(query)
        
        # Only use unique() when we don't have joined collections
        if with_relations:
            return result.scalar_one_or_none()
        else:
            return result.unique().scalar_one_or_none()

    async def get_multi(
        self,
        db: AsyncSession,
        *,
        skip: int = 0,
        limit: int = 100,
        with_relations: bool = False
    ) -> List[ModelType]:
        query = select(self.model)

        if hasattr(self.model, "is_deleted"):
            query = query.where(self.model.is_deleted == 0)

        if with_relations:
            query = self._apply_eager_loading(query)

        query = query.offset(skip).limit(limit)
        result = await db.execute(query)
        
        # Only use unique() when we don't have joined collections
        if with_relations:
            return result.scalars().all()
        else:
            return result.unique().scalars().all()

    async def get_multi_paginated(
        self,
        db: AsyncSession,
        *,
        page: int = 1,
        per_page: int = 10,
        with_relations: bool = False,
        sort_by: Optional[str] = None,
        order: SortOrder = SortOrder.DESC,
        filters: Optional[Dict[str, Any]] = None,
        search: Optional[str] = None,
        search_fields: Optional[List[str]] = None
    ) -> Tuple[List[ModelType], int]:
        """
        Get paginated results with total count, sorting, filtering, and search.
        
        Args:
            db: Database session
            page: Page number (1-indexed)
            per_page: Items per page (max 1000)
            with_relations: Whether to eager load relationships
            sort_by: Field name to sort by (defaults to 'id')
            order: Sort order (ASC or DESC)
            filters: Dictionary of filters to apply
            search: Search term to look for across searchable fields
            search_fields: Optional list of specific fields to search. If None, searches common text fields.
            
        Returns:
            Tuple of (items, total_count)
        """
        # Build base query for counting
        count_query = select(func.count()).select_from(self.model)
        if hasattr(self.model, "is_deleted"):
            count_query = count_query.where(self.model.is_deleted == 0)
        
        # Apply filters to count query
        if filters:
            count_query = self._apply_filters(count_query, filters)
        
        # Apply search to count query
        if search:
            count_query = self._apply_search(count_query, search, search_fields)
        
        # Execute count query
        count_result = await db.execute(count_query)
        total_count = count_result.scalar_one()
        
        # Build data query
        skip = (page - 1) * per_page
        query = select(self.model)
        
        if hasattr(self.model, "is_deleted"):
            query = query.where(self.model.is_deleted == 0)
        
        # Apply filters
        if filters:
            query = self._apply_filters(query, filters)
        
        # Apply search
        if search:
            query = self._apply_search(query, search, search_fields)
        
        # Apply sorting
        query = self._apply_sorting(query, sort_by, order)
        
        if with_relations:
            query = self._apply_eager_loading(query)
        
        query = query.offset(skip).limit(per_page)
        
        # Execute data query
        result = await db.execute(query)
        
        # Only use unique() when we don't have joined collections
        if with_relations:
            items = result.scalars().all()
        else:
            items = result.unique().scalars().all()
        
        return items, total_count

    async def create(self, db: AsyncSession, *, obj_in: CreateSchemaType, actor_id: Optional[int], commit: bool = True) -> ModelType:
        """
        [SIMPLIFIED FOR DEBUGGING] Creates a new record and returns the basic instance.
        This version avoids re-fetching to isolate the "instant delete" bug.
        """
        try:
            db_obj_data = obj_in.model_dump()
            db_obj_data['created_by'] = actor_id

            db_obj = self.model(**db_obj_data)
            db.add(db_obj)
            await db.flush()
            if commit:
                await db.commit()  # Use a direct commit when requested
            await db.refresh(db_obj)  # Refresh the object with DB defaults

            return db_obj
        except IntegrityError:
            await db.rollback()
            raise

    async def update(
            self,
            db: AsyncSession,
            *,
            db_obj: ModelType,
            obj_in: UpdateSchemaType,
            actor_id: Optional[int]
    ) -> ModelType:
        # model_dump(exclude_unset=True) ensures we only update fields the user SENT,
        # not the ones that are just empty in the schema.
        update_data = obj_in.model_dump(exclude_unset=True)
        update_data["updated_by"] = actor_id

        for field, value in update_data.items():
            if hasattr(db_obj, field):
                setattr(db_obj, field, value)

        await db.flush()  # Send to DB memory
        return db_obj
    # async def update(
    #     self,
    #     db: AsyncSession,
    #     *,
    #     db_obj: ModelType,
    #     obj_in: UpdateSchemaType,
    #     actor_id: Optional[int]
    # ) -> ModelType:
    #     data = obj_in.model_dump(exclude_unset=True)
    #     data["updated_by"] = actor_id
    #
    #     for field, value in data.items():
    #         setattr(db_obj, field, value)
    #
    #     await db.flush()
    #     await db.refresh(db_obj)
    #
    #     return db_obj

    async def delete(
        self,
        db: AsyncSession,
        *,
        pk_id: Any,
        actor_id: Optional[int]
    ) -> ModelType | None:
        db_obj = await self.get(db, pk_id=pk_id)
        if not db_obj:
            return None

        setattr(db_obj, "is_deleted", 1)
        setattr(db_obj, "is_active", 0)
        setattr(db_obj, "updated_by", actor_id)

        await db.flush()
        await db.commit()
        return db_obj