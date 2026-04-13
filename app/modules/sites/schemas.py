from __future__ import annotations

from datetime import date, datetime
from typing import Optional, List, Dict, Any

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.modules.comments.schemas import CommentOut
from app.modules.common.base_schemas import BaseOut, StatusInfo
from app.modules.reviews.schemas import ActivityStatus, ProjectInfo, SiteInfo

from app.modules.geoarea.schemas import GeoAreaOut, GeographicalAreaOut
from app.core.enums import UserRole
from app.modules.status.schemas import StatusOut
from app.modules.users.schemas import UserRead
from app.modules.documents.schemas import DocumentOut

# Statuses where a site is considered approved (Document Pending or later)
# APPROVED_SITE_STATUSES = [16, 17, 18, 19, 20, 22, 24, 25, 8, 9]


class CategorizedDocuments(BaseModel):
    """Structure for categorized project documents.

    Standard categories are predefined, but additional categories
    are allowed for flexibility (e.g., custom document types).
    """
    model_config = ConfigDict(from_attributes=True, extra='allow')

    rou_site_image: List[DocumentOut] = Field(default_factory=list, description="ROU Site Image documents")
    rou_clearance_report: List[DocumentOut] = Field(default_factory=list, description="ROU Clearance Report documents")
    noc_authority_approval: List[DocumentOut] = Field(default_factory=list,
                                                      description="NOC Authority Approval documents")
    material_test_certificate: List[DocumentOut] = Field(default_factory=list,
                                                         description="Material Test Certificate documents")
    welder_qualification_test: List[DocumentOut] = Field(default_factory=list,
                                                         description="Welder Qualification Test documents")
    welding_procedure_specification: List[DocumentOut] = Field(default_factory=list,
                                                               description="Welding Procedure Specification documents")
    electrode_qualification_test_report: List[DocumentOut] = Field(default_factory=list,
                                                                   description="Electrode Qualification Test Report documents")
    undertaking_by_contractor_for_destructive_testing: List[DocumentOut] = Field(default_factory=list,
                                                                                 description="Undertaking by Contractor for Destructive Testing documents")
    other: List[DocumentOut] = Field(default_factory=list, description="Other uncategorized documents")


class ProjectInSite(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: str
    project_name: str


class SupervisorUserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    full_name: str
    role: UserRole
    unique_id: str

class TpiEngineerUserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    full_name: str  # Note: the example payload used "name" here, not "full_name"
    email: str
    role: UserRole

class SupervisorPersonnelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    supervisor_unique_id: str
    full_name: str
    mobile_number: str
    email: str
    geo_area: str
    asset_types: List[str]
    user: SupervisorUserOut
    
class TpiPersonnelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    tpi_unique_id: str
    engineer_name: str
    mobile_number: str
    agency_name: str
    geo_area: str
    asset_types: List[str]
    user: TpiEngineerUserOut

class SitePersonnelGrouped(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    supervisor: Optional[SupervisorPersonnelOut] = None
    tpi_engineer: Optional[TpiPersonnelOut] = None


class SiteBase(BaseModel):
    site_name: Optional[str] = None
    geo_area_id: Optional[int] = None
    status_id: Optional[int] = None
    start_date: Optional[datetime] = None
    target_date: Optional[datetime] = None


class SiteCreate(SiteBase):
    project_id: int
    geo_area_id: Optional[int] = None
    supervisor_id: Optional[int] = None
    site_details: Dict[str, Any] = Field(default_factory=dict)
    is_final_submit: bool = False
    remarks: Optional[str] = Field(None, description="Initial submission remarks for EO review.")


# --- THE MAIN DASHBOARD SCHEMA ---
class ActivityDashboardOut(BaseModel):
    project: ProjectInfo
    site: SiteInfo
    overall_site_progress: int
    activities: Dict[str, ActivityStatus]


class LabelValuePair(BaseModel):
    label: str
    value: Any


class ActivityCard(BaseModel):
    name: str
    status: str
    last_updated: Optional[datetime] = None
    icon: Optional[str] = None


class ActivityGroup(BaseModel):
    group_name: str
    activities: List[ActivityCard]


class ActivityDashboardResponse(BaseModel):
    """
    The complete data structure for the Dynamic Activity Dashboard UI.
    Supports both Steel and MDPE based on ASSET_LAYOUTS.
    """
    project_and_site_details: List[LabelValuePair]
    overall_site_progress: int
    activity_groups: List[ActivityGroup]

# Backward compatibility alias
SteelActivityDashboardOut = ActivityDashboardResponse


class SiteUpdate(SiteBase):
    site_details: Optional[Dict[str, Any]] = None
    are_pre_construction_docs_submitted: Optional[bool] = None
    is_final_submit: bool = False
    supervisor_id: Optional[int] = None
    remarks: Optional[str] = None

class SiteOut(BaseOut, SiteBase):
    id: int
    site_id: str
    project_id: int

    site_details: Dict[str, Any] = {}

    project: Optional[ProjectInSite] = None

    # Flattened Geo Area (instead of full object)
    geo_area_id: Optional[int] = None
    geo_area_name: Optional[str] = None
    geo_area_code: Optional[str] = None

    pre_construction_docs: Dict[str, Any] = {}
    are_pre_construction_docs_submitted: bool

    personnel_grouped: SitePersonnelGrouped = Field(
        default_factory=lambda: SitePersonnelGrouped(), 
        serialization_alias="personnel"
    )

    status: Optional[StatusInfo] = Field(None, exclude=True)
    remarks: Optional[str] = None
    last_remark: Optional[str] = None
    comments: Optional[List[CommentOut]] = []
    site_documents: Optional[CategorizedDocuments] = None

    @computed_field
    @property
    def is_approved(self) -> bool:
        """
        UI Flag: True if the site has passed the initial BPCL Engineer (EO) review,
        which unlocks the Pre-construction document phase for the contractor.
        """

        eo_approved_statuses = [
            16,  # Document pending (TPI is assigned)
            17,  # Yet to Assign TPI (TPI is NOT assigned yet, but EO has approved)
            18,  # Documents Submitted to TPI
            19,  # Documents Sent for Rework
            22,  # Documents Rework Submitted
            24,  # Document Approved (Special for Trenchless)
        ]

        return self.status_id in eo_approved_statuses

    @computed_field
    @property
    def has_preconstruction_document_draft_or_uploaded(self) -> bool:
        """
        True if the site has any pre-construction documents uploaded, or if the docs
        have been officially submitted (are_pre_construction_docs_submitted is True).
        """
        # If they're submitted, then they are at least uploaded/drafted
        if getattr(self, "are_pre_construction_docs_submitted", False):
            return True
            
        docs_dict = getattr(self, "pre_construction_docs", {}) or {}
        # Checks if any category in the dictionary has a non-empty list of documents
        return any(isinstance(file_list, list) and len(file_list) > 0 for file_list in docs_dict.values())

    @computed_field
    @property
    def status_name(self) -> str:
        if self.status:
            return self.status.status_name
        return "Unknown"

    # is_approved: bool = False
# class SiteOut(BaseOut, SiteBase):
#     id: int
#     site_id: str
#     project_id: int
#
#     site_details: Dict[str, Any] = {}
#
#     project: Optional[ProjectInSite] = None
#     # status: Optional[StatusOut] = None
#     geo_area: Optional[GeographicalAreaOut] = None
#     pre_construction_docs: Dict[str, Any] = {}
#     are_pre_construction_docs_submitted: bool
#     personnel: List[SitePersonnelOut] = []
#     status: Optional[StatusInfo] = Field(None, exclude=True)
#     last_remark: Optional[str] = None
#     comments: Optional[List[CommentOut]] = []
#     site_documents: Optional[CategorizedDocuments] = None
#
#     @computed_field
#     @property
#     def status_name(self) -> str:
#         """Flattens the nested status name for easy UI access."""
#         if self.status:
#             return self.status.status_name
#         return "Unknown"
#need

class LabelValuePair(BaseModel):
    label: str
    value: Any


class SiteDisplayOut(BaseModel):
    site_details: List[LabelValuePair]
    status: str
    status_id: Optional[int] = Field(None, exclude=True)
    is_trenchless_authorized: bool = False
    # available_length_km: Optional[float] = None

    @computed_field
    @property
    def is_construction_unlocked(self) -> bool:
        """
      True ONLY when TPI has approved the pre-construction docs.
        Frontend uses this to UNLOCK the main 'Activity Dashboard' (Trenching, Welding, etc.).
        """
        # Status 8 means TPI approved the docs, and the site is officially active.
        tpi_approved_statuses = [
            8,  # In Progress
            9,  # Approved
            10  # Completed
        ]
        return self.status_id in tpi_approved_statuses



class AssignSupervisorRequest(BaseModel):
    supervisor_id: int


class AssignTpiRequest(BaseModel):
    tpi_engineer_id: int

class SiteDashboardRow(BaseOut):
    model_config = ConfigDict(from_attributes=True)

    site_id: str
    site_name: str

    # Replace full GeoArea object with lightweight fields
    geo_area_name: Optional[str] = None
    geo_area_code: Optional[str] = None

    project_start_date: Optional[date] = None
    project_target_date: Optional[date] = None

    overall_progress: int = 0
    current_activity: str = "Not Started"
    activity_status: str = "Yet to start"

    assigned_supervisor: Optional[str] = "Unassigned"
    assigned_supervisor_role: Optional[str] = None
    assigned_tpi: Optional[str] = None
    assigned_tpi_id: Optional[str] = None

    # For extracting is_approved from site_details
    site_details: Dict[str, Any] = {}

# class SiteDashboardRow(BaseOut):
#     model_config = ConfigDict(from_attributes=True)
#
#     site_id: str
#     site_name: str
#
#     geo_area: Optional[GeographicalAreaOut] = None
#
#     project_start_date: Optional[date] = None
#     project_target_date: Optional[date] = None
#
#     overall_progress: int = 0
#     current_activity: str = "Not Started"
#     activity_status: str = "Yet to start"
#     assigned_supervisor: Optional[str] = "Unassigned"

