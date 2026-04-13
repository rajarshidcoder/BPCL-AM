from __future__ import annotations
from pydantic import BaseModel, ConfigDict, Field, model_validator, computed_field, field_validator
from typing import Optional, List, Union, Literal, Dict, Any
from datetime import date, datetime

from app.modules.common.base_schemas import (
    BaseOut, UserInfo,
    StatusFilterCategory, AssetTypeFilterCategory, UserFilterCategory,
    GeoAreaFilterCategory, ActivityTypeFilterCategory
)

from app.modules.geoarea.schemas import  GeoAreaMinimalOut

from app.modules.contractors.schemas import ContractorOut
from app.modules.supervisor.schemas import SupervisorOut
from app.modules.tpi_engineers.schemas import TpiEngineerOut
from app.modules.documents.schemas import DocumentOut
from app.modules.comments.schemas import CommentOut


class CategorizedDocuments(BaseModel):
    """
    Structure for categorized project documents including drawings,
    survey reports, and other miscellaneous files.
    """
    model_config = ConfigDict(from_attributes=True, extra='allow')

    drawings: List[DocumentOut] = Field(default_factory=list)
    survey_reports: List[DocumentOut] = Field(default_factory=list)
    other: List[DocumentOut] = Field(default_factory=list)


class LocationDetails(BaseModel):
    """
    Geographic coordinates and address details for pipeline start and end points.
    """
    street_address_steel_pipeline: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None


class PipelineSegment(BaseModel):
    """
    Repeatable segment definition for steel pipelines specifying physical dimensions.
    """
    diameter_inch: float
    length_km: float


class DRSProjectDetails(BaseModel):
    """
    Detailed technical and location parameters specific to DRS assets.
    """
    asset_type: Literal["DRS"] = "DRS"
    street_address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    demand_scm: Optional[float] = None
    is_peso_applicable: Optional[bool] = None
    is_peso_available: Optional[bool] = None
    peso_valid_upto: Optional[date] = None
    provisional_extended_target_date: Optional[date] = None
    planned_latitude: Optional[float] = None
    planned_longitude: Optional[float] = None
    is_already_approved_by_TM: bool = False

    # Flag: True if project is in draft after TM send for rework and not yet resubmitted
    is_tm_rework_draft_pending_submit: bool = Field(default=False)

    @field_validator('planned_latitude')
    @classmethod
    def validate_latitude(cls, v):
        if v is not None and not (-90.0 <= v <= 90.0):
            raise ValueError('planned_latitude must be between -90 and 90')
        return v

    @field_validator('planned_longitude')
    @classmethod
    def validate_longitude(cls, v):
        if v is not None and not (-180.0 <= v <= 180.0):
            raise ValueError('planned_longitude must be between -180 and 180')
        return v

    @field_validator('demand_scm', mode='before')
    @classmethod
    def normalize_demand_scm(cls, v):
        if v is None or v == "":
            return None
        try:
            return int(float(v))
        except (TypeError, ValueError):
            raise ValueError('demand_scm must be a numeric value')


class SteelPipelineProjectDetails(BaseModel):
    """
    Detailed technical and route parameters specific to Steel Pipeline assets.
    """
    asset_type: Literal["STEEL_PIPELINE"] = "STEEL_PIPELINE"
    start_location: Optional[LocationDetails] = None
    end_location: Optional[LocationDetails] = None
    pipeline_segments: List[PipelineSegment] = []
    total_target_length: Optional[float] = None
    is_peso_applicable: Optional[bool] = None
    is_peso_available: Optional[bool] = None
    peso_valid_upto: Optional[date] = None
    # is_already_approved_by_TM: bool = False


class ProjectBase(BaseModel):
    """
    Core project attributes and validation logic shared across all project actions.
    """
    project_name: Optional[str] = None
    asset_id: Optional[int] = None
    ga_area_code: Optional[int] = None
    start_date: Optional[date] = None
    target_date: Optional[date] = None

    @model_validator(mode='after')
    def validate_dates(self):
        """
        Ensures the scheduled target date and provisional extended target date
        do not occur before the start date.
        Also ensures provisional extended target date is after target date.
        """
        if self.start_date and self.target_date:
            if self.target_date < self.start_date:
                raise ValueError(
                    f"Target date ({self.target_date}) cannot be earlier than start date ({self.start_date})"
                )
        provisional = getattr(self, 'provisional_extended_target_date', None)
        if self.start_date and provisional:
            if provisional < self.start_date:
                raise ValueError(
                    f"Provisional extended target date ({provisional}) cannot be earlier than start date ({self.start_date})"
                )
        # Ensure provisional extended target date is always greater than target date
        if self.target_date and provisional:
            if provisional <= self.target_date:
                raise ValueError(
                    f"Provisional extended target date ({provisional}) must be greater than target date ({self.target_date})"
                )
        return self


class ProjectCreate(ProjectBase):
    """
    Payload for initiating a new project with support for dynamic asset-specific details.
    """
    project_name: str
    asset_id: int
    geo_area_id: int
    is_final_submit: bool = False
    street_address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    demand_scm: Optional[float] = None
    provisional_extended_target_date: Optional[date] = None
    contractor_id: Optional[int] = None
    supervisor_id: Optional[int] = None
    tpi_engineer_id: Optional[int] = None
    is_peso_applicable: Optional[bool] = None
    is_peso_available: Optional[bool] = None
    peso_valid_upto: Optional[date] = None
    area_name: Optional[str] = None
    remarks: Optional[str] = None
    project_details: Dict[str, Any] = Field(default_factory=dict)
    planned_latitude: Optional[float] = None
    planned_longitude: Optional[float] = None


    @field_validator('demand_scm', mode='before')
    @classmethod
    def normalize_demand_scm(cls, v):
        if v is None or v == "":
            return None
        try:
            return int(float(v))
        except (TypeError, ValueError):
            raise ValueError('demand_scm must be a numeric value')

class ProjectUpdate(ProjectBase):
    """
    Payload for modifying existing projects, allowing for draft saves or final submissions.
    """
    is_final_submit: bool = False
    geo_area_id: Optional[int] = None
    street_address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    demand_scm: Optional[float] = None
    provisional_extended_target_date: Optional[date] = None
    is_peso_applicable: Optional[bool] = None
    is_peso_available: Optional[bool] = None
    peso_valid_upto: Optional[date] = None
    project_details: Optional[Dict[str, Any]] = None
    contractor_id: Optional[int] = None
    supervisor_id: Optional[int] = None
    tpi_engineer_id: Optional[int] = None
    remarks: Optional[str] = None
    area_name: Optional[str] = None
    planned_latitude: Optional[float] = None
    planned_longitude: Optional[float] = None


    @field_validator('demand_scm', mode='before')
    @classmethod
    def normalize_demand_scm(cls, v):
        if v is None or v == "":
            return None
        try:
            return int(float(v))
        except (TypeError, ValueError):
            raise ValueError('demand_scm must be a numeric value')


class ProjectOut(BaseOut):
    """
    Comprehensive project data representation for API responses including personnel and progress.
    """
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: str
    project_name: str
    asset_id: int
    geo_area_id: int
    asset_name: Optional[str] = None
    status_id: int
    status_name: Optional[str] = None
    progress_percent: int = 0
    current_activity: Optional[str] = "Project Initiated"
    activity_status: Optional[str] = "Yet to start"
    geo_area: Optional[GeoAreaMinimalOut] = None
    start_date: Optional[date] = None
    target_date: Optional[date] = None
    provisional_extended_target_date: Optional[date] = None
    is_peso_applicable: Optional[bool] = None
    is_peso_available: Optional[bool] = None
    peso_valid_upto: Optional[date] = None
    contractor: Optional[ContractorOut] = None
    tpi_engineer: Optional[TpiEngineerOut] = None
    supervisor: Optional[SupervisorOut] = None
    area_name: Optional[str] = None
    last_remark: Optional[str] = None
    remarks: Optional[str] = None
    tm_remark: Optional[str] = None
    comments: Optional[List[CommentOut]] = []
    project_details: Optional[Union[DRSProjectDetails, SteelPipelineProjectDetails]] = None
    peso_document: Optional[DocumentOut] = None
    project_documents: Optional[CategorizedDocuments] = None
    assigned_by: Optional[UserInfo] = None
    assigned_by_contractor: Optional[UserInfo] = None
    is_editable: bool = False


    # Flag: True if project is in draft after TM send for rework and not yet resubmitted
    is_tm_rework_draft_pending_submit: bool = Field(default=False)

    @model_validator(mode="after")
    def set_tm_rework_flag_from_details(self):
        # If project_details is DRSProjectDetails and has the flag, use it
        details = self.project_details
        if isinstance(details, dict):
            # If deserialized as dict
            self.is_tm_rework_draft_pending_submit = bool(details.get("is_tm_rework_draft_pending_submit", False))
        elif hasattr(details, "is_tm_rework_draft_pending_submit"):
            self.is_tm_rework_draft_pending_submit = bool(getattr(details, "is_tm_rework_draft_pending_submit", False))
        return self

    @computed_field
    def is_final_submit(self) -> bool:
        """
        Identifies if the project has moved past the initial draft state.
        """
        return self.status_id != 3


class LabelValuePair(BaseModel):
    """
    Generic utility for mapping labels to values for dynamic frontend display.
    """
    label: str
    value: Any


class ProjectDisplayOut(BaseModel):
    """
    Formatted project summary optimized for key-value pair display in the UI.
    """
    project_details: List[LabelValuePair]
    status: str


class ProjectDisplayGeoArea(BaseModel):
    """Geo-area details used by the project display card response."""
    area: Optional[str] = None
    city: Optional[str] = None
    geo_area_name: Optional[str] = None


class ProjectDisplayProject(BaseModel):
    """Project block used by the project display card response."""
    id: int
    project_id: str
    project_name: str
    demand_scm: Optional[Union[int, float]] = None
    area_name: Optional[str] = None
    geo_area: ProjectDisplayGeoArea
    start_date: Optional[date] = None
    target_date: Optional[date] = None
    status_name: Optional[str] = None
    is_peso_applicable: Optional[bool] = None
    is_peso_available: Optional[bool] = None
    peso_valid_upto: Optional[date] = None
    peso_document: Optional[DocumentOut] = None


class ProjectDisplaySite(BaseModel):
    """Primary site block used by the project display card response."""
    id: Optional[int] = None
    site_id: Optional[str] = None
    site_name: Optional[str] = None
    current_activity: Optional[str] = None
    activity_status: Optional[str] = None


class ProjectDisplayResponse(BaseModel):
    """Project display API response shape."""
    project: ProjectDisplayProject
    site: ProjectDisplaySite
    overall_site_progress: int = 0
    enable_install_drs: bool = False


class SiteInProject(BaseModel):
    """
    Condensed site representation used for nested list views within a project context.
    """
    model_config = ConfigDict(from_attributes=True)
    id: int
    site_id: str
    site_name: str
    status_id: int


class ProjectWithSites(ProjectOut):
    """
    Extension of project data that includes a list of all associated child sites.
    """
    sites: List[SiteInProject] = []


class AssignContractorRequest(BaseModel):
    """Request payload for assigning a primary contractor to a project."""
    contractor_id: int


class AssignTpiRequest(BaseModel):
    """Request payload for assigning a TPI engineer to a project."""
    tpi_engineer_id: int


class AssignSupervisorRequest(BaseModel):
    """Request payload for assigning a supervisor to a project."""
    supervisor_id: int


class ActivityDashboardCounts(BaseModel):
    """Summary of completion counts for various project activity milestones."""
    install_drs: int
    equipment: int
    pneumatic_test: int
    nitrogen_purging: int
    commissioning: int


class ActivityItem(BaseModel):
    """Individual activity log entry for dashboard tracking."""
    activity: str
    activity_status: str
    site_name: str
    site_id: str


class ProjectDashboardResponse(BaseModel):
    """Consolidated response for dashboard widgets including counts and recent logs."""
    counts: ActivityDashboardCounts
    activities: List[ActivityItem]


class ProjectEditHistoryOut(BaseModel):
    """Chronological project field change event for EO edit-history view."""

    id: int
    history_type: str = "project"
    field_name: str
    previous_value: Optional[str] = None
    updated_value: Optional[str] = None
    previous_validity: Optional[str] = None
    new_validity: Optional[str] = None
    previous_document_path: Optional[str] = None
    updated_document_path: Optional[str] = None
    view_document: Optional[str] = None
    updated_by: Optional[str] = None
    updated_by_id: int
    updated_by_role: Optional[str] = None
    updated_by_unique_id: Optional[str] = None
    created_date: datetime
    # Unique IDs for contractor (previous and updated)
    previous_contractor_unique_id: Optional[str] = None
    contractor_unique_id: Optional[str] = None
    # Unique IDs for TPI (previous and updated)
    previous_tpi_unique_id: Optional[str] = None
    tpi_unique_id: Optional[str] = None
    # Unique IDs for Supervisor (previous and updated)
    previous_supervisor_unique_id: Optional[str] = None
    supervisor_unique_id: Optional[str] = None
    previous_document_id: Optional[str] = None
    updated_document_id: Optional[str] = None


class ProjectEditHistoryPaginatedResponse(BaseModel):
    """Paginated container for project edit history records."""
    model_config = ConfigDict(from_attributes=True)

    items: List[ProjectEditHistoryOut]
    pagination: Any


class ProjectStatusCount(BaseModel):
    """Aggregated metrics of project quantities categorized by workflow state."""
    pending_count: int = Field(default=0)
    inprogress_count: int = Field(default=0)
    net_inprogress_count: int = Field(default=0)
    complete_count: int = Field(default=0)
    remaining_count: int = Field(default=0)
    total_project_count: int = Field(default=0)


class StatusItem(BaseModel):
    """Minimal status representation used for dashboard filter dropdowns."""
    id: int
    status_name: str


from app.modules.common.base_schemas import (
    AssetTypeFilterCategory,
    StatusFilterCategory,
    UserFilterCategory,
    GeoAreaFilterCategory,
    ActivityTypeFilterCategory,
    ActivityStatusFilterCategory
)

class ProjectFilters(BaseModel):
    """Dynamic wrapper for project filters. Excludes unpopulated fields in response."""
    model_config = ConfigDict(populate_by_name=True)

    asset_type: Optional[AssetTypeFilterCategory] = None
    project_status: Optional[StatusFilterCategory] = None
    created_by: Optional[UserFilterCategory] = None
    area: Optional[GeoAreaFilterCategory] = None
    assigned_by: Optional[UserFilterCategory] = None
    activity_type: Optional[ActivityTypeFilterCategory] = None
    activity_status: Optional[ActivityStatusFilterCategory] = None
    assigned_to: Optional[UserFilterCategory] = None

    def model_dump(self, *args, **kwargs):
        kwargs.setdefault('exclude_none', True)
        return super().model_dump(*args, **kwargs)


class ProjectPaginatedResponse(BaseModel):
    """Standard paginated container for project lists including status-based analytics."""
    model_config = ConfigDict(from_attributes=True)

    items: List[ProjectOut]
    pagination: Any
    project_status_count: ProjectStatusCount
    filters: ProjectFilters = Field(default_factory=ProjectFilters, description="Metadata for UI filter dropdowns")


class ProjectSummaryDetails(BaseModel):
    """
    Detailed technical and management attributes for project summary.
    """
    model_config = ConfigDict(from_attributes=True, exclude_none=True)

    id: Optional[int] = None
    project_id: str
    project_name: str
    area: Optional[str] = None
    total_target_length: Optional[float] = None
    status: str
    start_date: Optional[date] = None
    target_date: Optional[date] = None
    #just for testing

class ProjectSummaryOut(BaseModel):
    """
    Condensed project representation for summary views.
    """
    model_config = ConfigDict(from_attributes=True, exclude_none=True)

    project_details: ProjectSummaryDetails
    available_length: Optional[Dict[str, float]] = None