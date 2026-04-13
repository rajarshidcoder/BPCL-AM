from pydantic import BaseModel, ConfigDict, model_validator, Field
from typing import Optional, Any, Generic, TypeVar, List
from datetime import datetime
from collections.abc import Sequence

from sqlalchemy import inspect


class UserInfo(BaseModel):
    """A minimal, public-facing representation of a User for nested responses."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: Optional[str] = None
    full_name: Optional[str] = None
    role: Optional[str] = None
    unique_id: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def populate_unique_id(cls, data: Any) -> Any:

       
        # Case 1: Already a dict
       
        if isinstance(data, dict):
            user_data = dict(data)

            role = user_data.get("role")

            if role == "CONTRACTOR":
                contractor = user_data.get("contractor")
                if contractor:
                    user_data["unique_id"] = contractor.get("contractor_unique_id")

            elif role == "SUPERVISOR":
                supervisor = user_data.get("supervisor")
                if supervisor:
                    user_data["unique_id"] = supervisor.get("supervisor_unique_id")

            elif role == "TPI_ENGINEER":
                tpi = user_data.get("tpi_engineer")
                if tpi:
                    user_data["unique_id"] = tpi.get("tpi_unique_id")

            elif role in {"EO", "BPCL_ENGINEER"}:
                if role == "BPCL_ENGINEER":
                    user_data["role"] = "EO"
                user_data["unique_id"] = user_data.get("unique_id") or "EO"

            return user_data

       
        # Case 2: ORM object
       
        user_data = {}

        for field in cls.model_fields:
            try:
                user_data[field] = getattr(data, field, None)
            except Exception:
                user_data[field] = None

        role = user_data.get("role")

        insp = inspect(data)

        def safe_get_relation(attr_name: str):
            # Do NOT trigger lazy loading
            if attr_name in insp.unloaded:
                return None
            return getattr(data, attr_name, None)

        if role == "CONTRACTOR":
            contractor = safe_get_relation("contractor")
            if contractor:
                user_data["unique_id"] = getattr(contractor, "contractor_unique_id", None)

        elif role == "SUPERVISOR":
            supervisor = safe_get_relation("supervisor")
            if supervisor:
                user_data["unique_id"] = getattr(supervisor, "supervisor_unique_id", None)

        elif role == "TPI_ENGINEER":
            tpi = safe_get_relation("tpi_engineer")
            if tpi:
                user_data["unique_id"] = getattr(tpi, "tpi_unique_id", None)

        elif role in {"EO", "BPCL_ENGINEER"}:
            if role == "BPCL_ENGINEER":
                user_data["role"] = "EO"
            user_data["unique_id"] = user_data.get("unique_id") or "EO"

        return user_data


class StatusInfo(BaseModel):
    """A minimal representation of a Status for nested responses."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    status_name: Optional[str] = None


class ContractorInfo(BaseModel):
    """A minimal, public-facing representation of a Contractor for nested responses."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    contractor_name: Optional[str] = None
    contractor_unique_id: Optional[str] = None


class SupervisorInfo(BaseModel):
    """A minimal, public-facing representation of a Supervisor for nested responses."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: Optional[str] = None
    supervisor_unique_id: Optional[str] = None


class TpiInfo(BaseModel):
    """A minimal, public-facing representation of a TPI Engineer for nested responses."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    engineer_name: Optional[str] = None
    tpi_unique_id: Optional[str] = None


class BaseOut(BaseModel):
    """
    The standard base schema for all API output models.
    It includes all common audit fields and is configured to read from ORM models.
    """
    model_config = ConfigDict(from_attributes=True)

    id: int


    # These fields are now correctly typed as 'datetime' to match the database model.
    created_date: Optional[datetime] = None
    updated_date: Optional[datetime] = None

    # The nested creator and updater objects are optional because the underlying
    # created_by/updated_by foreign keys can be NULL.
    creator: Optional[UserInfo] = None
    updater: Optional[UserInfo] = None

    @model_validator(mode='before')
    @classmethod
    def check_nullable_relationships(cls, data: Any) -> Any:
        """
        This validator runs before any other validation. It checks if a relationship
        loaded by SQLAlchemy is all-NULLs (due to a LEFT JOIN on a NULL foreign key)
        and converts it to a proper None.
        """
        keys = set()
        try:
            keys.update(cls.model_fields.keys())
        except Exception:
            pass

        result: dict[str, Any] = {}
        insp = None
        try:
            insp = inspect(data)
        except Exception:
            insp = None
        for key in keys:
            if key in ('creator', 'updater'):
                # Avoid triggering async lazy-load during validation
                if insp is not None and key in getattr(insp, "unloaded", set()):
                    result[key] = None
                    continue
                try:
                    val = getattr(data, key)
                except Exception:
                    val = None
                # Normalize empty collections or placeholder objects without ids
                if val is None:
                    result[key] = None
                elif isinstance(val, Sequence) and len(val) == 0:
                    result[key] = None
                elif getattr(val, 'id', None) is None:
                    result[key] = None
                else:
                    result[key] = val
            else:
                try:
                    val = getattr(data, key)
                except Exception:
                    val = None
                result[key] = val

        return result


# Type variable for generic pagination
T = TypeVar('T')


class PaginationMetadata(BaseModel):
    """Metadata for paginated responses"""
    model_config = ConfigDict(from_attributes=True)

    total_count: int = Field(..., description="Total number of items across all pages")
    page: int = Field(..., description="Current page number (1-indexed)", ge=1)
    per_page: int = Field(..., description="Number of items per page", ge=1, le=1000)
    total_pages: int = Field(..., description="Total number of pages")
    has_next: bool = Field(..., description="Whether there is a next page")
    has_previous: bool = Field(..., description="Whether there is a previous page")


class FilterOption(BaseModel):
    """Base for a filter option with a count."""
    count: int = 0

class StatusFilterOption(StatusInfo, FilterOption):
    """Status info with a count."""
    pass

class UserFilterOption(UserInfo, FilterOption):
    """User info with a count."""
    pass

class SiteStatusFilterOption(StatusInfo, FilterOption):
    """Site status info with a count."""
    pass

class AssetTypeFilterOption(FilterOption):
    """Asset type string with a count."""
    value: str

class SubActivityTypeFilterOption(FilterOption):
    """Sub-activity type string with a count."""
    value: str

class GeoAreaFilterOption(FilterOption):
    """Geographical Area string with a count."""
    value: str

class ActivityTypeFilterOption(FilterOption):
    """Activity type string with a count."""
    value: str

class ActivityStatusFilterOption(FilterOption):
    """Activity status string with a count."""
    value: str

class StatusFilterCategory(BaseModel):
    selected: List[int] = Field(default_factory=list)
    options: List[StatusFilterOption] = Field(default_factory=list)

class SiteStatusFilterCategory(BaseModel):
    selected: List[int] = Field(default_factory=list)
    options: List[SiteStatusFilterOption] = Field(default_factory=list)

class AssetTypeFilterCategory(BaseModel):
    selected: List[str] = Field(default_factory=list)
    options: List[AssetTypeFilterOption] = Field(default_factory=list)

class SubActivityTypeFilterCategory(BaseModel):
    selected: List[str] = Field(default_factory=list)
    options: List[SubActivityTypeFilterOption] = Field(default_factory=list)

class GeoAreaFilterCategory(BaseModel):
    selected: List[str] = Field(default_factory=list)
    options: List[GeoAreaFilterOption] = Field(default_factory=list)

class ActivityTypeFilterCategory(BaseModel):
    selected: List[str] = Field(default_factory=list)
    options: List[ActivityTypeFilterOption] = Field(default_factory=list)

class ActivityStatusFilterCategory(BaseModel):
    selected: List[str] = Field(default_factory=list)
    options: List[ActivityStatusFilterOption] = Field(default_factory=list)

class UserFilterCategory(BaseModel):
    selected: List[int] = Field(default_factory=list)
    options: List[UserFilterOption] = Field(default_factory=list)

class Filters(BaseModel):
    """Container for cascading filter metadata with counts."""
    model_config = ConfigDict(from_attributes=True)

    activity_status: StatusFilterCategory = Field(default_factory=StatusFilterCategory)
    site_status: SiteStatusFilterCategory = Field(default_factory=SiteStatusFilterCategory)
    activity: ActivityTypeFilterCategory = Field(default_factory=ActivityTypeFilterCategory)
    asset_type: AssetTypeFilterCategory = Field(default_factory=AssetTypeFilterCategory)
    sub_activity_type: SubActivityTypeFilterCategory = Field(default_factory=SubActivityTypeFilterCategory)
    created_by: UserFilterCategory = Field(default_factory=UserFilterCategory)


class PaginatedResponse(BaseModel, Generic[T]):
    """Generic paginated response wrapper for list endpoints"""
    model_config = ConfigDict(from_attributes=True)

    items: List[T] = Field(..., description="List of items for current page")
    pagination: PaginationMetadata = Field(..., description="Pagination metadata")
    filters: Filters = Field(default_factory=Filters, description="Metadata for UI filter dropdowns")
