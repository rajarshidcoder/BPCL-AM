from __future__ import annotations
from pydantic import BaseModel, Field, ConfigDict, model_validator, field_validator
from typing import Optional, List, Dict, Any, Literal
from datetime import date, datetime
from enum import Enum

from app.modules.comments.schemas import CommentOut
from app.modules.common.base_schemas import BaseOut, PaginationMetadata, StatusFilterCategory, ActivityTypeFilterCategory, UserFilterCategory



class LinearActivityBase(BaseModel):
    """
      Defines common technical attributes shared by all linear pipeline activities.
      """
    model_config = ConfigDict(extra='forbid', from_attributes=True)
    chainage_from: float = Field(..., ge=0)
    chainage_to: float = Field(..., ge=0)
    length_km: Optional[float] = Field(None, description="Auto-calculated by backend")
    diameter_inch: float
    starting_point_name: Optional[str] = Field(None, max_length=200)
    ending_point_name: Optional[str] = Field(None, max_length=200)
    laying_methodology: Literal["open-trench", "trenchless"] = "open-trench"

    @model_validator(mode='after')
    def calculate_length(self) -> 'LinearActivityBase':
        if self.chainage_from >= self.chainage_to:
            raise ValueError("Chainage From must be less than Chainage To.")
        self.length_km = round(abs(self.chainage_to - self.chainage_from), 3)
        return self

class TrenchlessMixin(BaseModel):
    """
    Reusable mixin for activities that support Trenchless (HDD/Boring) technical details.
    """
    trenchless_type: Optional[Literal["HDD", "Boring"]] = None
    terrain_type: Optional[Literal["Normal soil", "Hard rock"]] = None


    is_feasibility_profile_submission: bool = Field(
        False,
        description="If True, backend only validates the drawing upload and ignores construction metrics."
    )
class ProfileSchema(LinearActivityBase, TrenchlessMixin):
    """Schema for the feasibility phase of any trenchless activity."""
    pass

class TrenchingDetails(LinearActivityBase):
    """
    Technical payload specific to the Trenching activity.
    """
    width_meters: float = Field(..., ge=0)
    depth_meters: float = Field(..., ge=0)
    hard_rock_m3: float = Field(0, ge=0)

class StringingDetails(LinearActivityBase, TrenchlessMixin):
    """
    Technical payload for Stringing, incorporating reusable Trenchless fields.
    """
    pass

class WeldingDetails(LinearActivityBase, TrenchlessMixin):
    """
    Technical payload for Welding, combining linear data, trenchless details, and joint counts.
    """
    joints_completed: int = Field(..., ge=0)
    reweld_no: int = Field(0, ge=0)

    @model_validator(mode='after')
    def validate_reweld_count(self) -> 'WeldingDetails':
        if self.reweld_no > self.joints_completed:
            raise ValueError("Reweld count cannot exceed joints completed.")
        return self

class NDTInspectionDetails(LinearActivityBase, TrenchlessMixin):
    """
    Technical payload for NDT/RT inspection, adding radiographical
    testing metrics to the linear and trenchless bases.
    """
    rt_taken_no: int = Field(..., ge=0)
    rt_passed_no: int = Field(..., ge=0)
    rt_retaken_no: int = Field(..., ge=0)

class CoatingDetails(LinearActivityBase, TrenchlessMixin):
    """
    Technical payload for the Coating activity, adding the count of
    joints coated to the linear and trenchless bases.
    """
    joints_coated_no: int = Field(..., ge=0)


class LoweringDetails(LinearActivityBase):
    """
    Technical payload for the Lowering activity.
    Includes depth measurement and the mandatory 'Holiday testing' completion flag.
    """
    depth_meters: float = Field(..., ge=0)

    # Checkbox: "Holiday testing - Mark as completed"
    is_marked_completed: bool = False
    is_holiday_test_completed: bool = Field(
        False,
        description="Mandatory True on final submit. Enforced in service layer."
    )

class DPRSubmissionRequest(BaseModel):
    site_ids: List[int]
    start_date: date
    end_date: date
    activity_ids: List[int]

    @model_validator(mode="after")
    def validate_request(self):
        from fastapi import HTTPException
        today = date.today()

        # 1. Site not selected
        if not self.site_ids:
            raise HTTPException(status_code=400, detail="Please select a site to proceed.")

        # 2. Start ≠ End
        if self.start_date != self.end_date:
            raise HTTPException(status_code=400, detail="Submit DPR is allowed only for a single date.")

        # 3. Future date
        if self.start_date > today:
            raise HTTPException(status_code=400, detail="Future date submission is not allowed.")

        # 4. Back-dated > 7 days
        if (today - self.start_date).days > 7:
            raise HTTPException(status_code=400, detail="DPR can be back-dated only up to 7 days.")

        # 6. No activity selected
        if not self.activity_ids:
            raise HTTPException(status_code=400, detail="Select at least one activity record to submit DPR.")

        return self

class BackfillingDetails(LinearActivityBase):
    """
    Technical payload for the Backfilling activity.

    Captures the required 'Top Cover' depth in meters along the pipeline chainage.
    """
    top_cover_meters: float = Field(..., ge=0)
class PullingDetails(LinearActivityBase, TrenchlessMixin):
    """
    Technical payload for the Pulling activity (Trenchless).
    Includes multiple boolean safety checks required before pulling.
    """
    is_pre_hydro_testing_done: bool = False
    is_pre_requisites_for_pulling_done: bool = False
    is_casing_pipe_used: bool = False
    diameter_of_casing_pipe_inch: Optional[float] = Field(None, ge=0)

    @model_validator(mode='after')
    def validate_casing_pipe(self) -> 'PullingDetails':
        if self.is_casing_pipe_used and self.diameter_of_casing_pipe_inch is None:
            raise ValueError("Enter casing pipe outside diameter.")
        if not self.is_casing_pipe_used:
            self.diameter_of_casing_pipe_inch = None
        return self


class TestingActivityBase(LinearActivityBase):
    """Base schema for testing activities that aggregate multiple approved construction segments."""
    selected_segments: List[LinearActivityBase] = []
class AsBuiltDetails(TestingActivityBase):
    """Technical payload for As-Built & Pipe Book documentation."""
    pass

class FlushingDetails(TestingActivityBase):
    """Technical payload for pipeline flushing operations."""
    pass

class SwabbingDetails(TestingActivityBase):
    """Technical payload for pipeline swabbing operations."""
    pass

class HydroTestingDetails(TestingActivityBase):
    """Technical payload for Hydrostatic testing including pressure and duration metrics."""
    test_pressure_bar: float = Field(..., ge=0)
    holding_time_hrs: float = Field(..., ge=0)

class NitrogenPurgingDetails(TestingActivityBase):
    """Technical payload for Nitrogen Purging requiring valve and pneumatic test verification."""
    # Checkbox: "Valve installed & pneumatic test completed"
    is_valve_pneumatic_test_completed: bool = False


class CommissioningDetails(TestingActivityBase):
    """Final compliance payload for Commissioning with route markers and cathodic protection verification."""
    # Step 1: Compliance Checkboxes
    all_route_markers_installed: bool = False
    temp_cathodic_protection_provided: bool = False

    # Step 2: Gas Concentration (Numeric)
    oxygen_percent: float = Field(..., ge=0, le=100)
    methane_percent: float = Field(..., ge=0, le=100)
class PipeBookUploadDetails(TestingActivityBase):
    """Technical payload for pipeline pipebook operations."""
    pass
class ActivitySubmission(BaseModel):
    """
    Consolidated payload for submitting a single activity's daily work.
    """
    record_date: Optional[date] = None
    is_final_submit: bool = False
    remarks: Optional[str] = Field(None, max_length=500)
    activity_details: Dict[str, Any]
    confirm_overlap_edit: bool = Field(False,description="Frontend sends True if user clicks 'Yes' in the overlap modal")

class ActivityUpdate(BaseModel):
    """
    Payload for updating a previously saved/reworked activity.
    """
    record_date: Optional[date] = None
    is_final_submit: bool = False
    remarks: Optional[str] = None
    activity_details: Optional[Dict[str, Any]] = None
    confirm_overlap_edit: bool = Field(False, description="Frontend sends True if user clicks 'Yes' in the overlap modal")

class MasterActivityCreate(BaseModel):
    asset_id: int
    name: str

class MasterActivityOut(BaseOut):
    asset_id: int
    name: str


class ActivityOut(BaseOut):
    """
    Universal response schema returning structured technical data.
    """
    model_config = ConfigDict(from_attributes=True)
    site_id: Optional[int] = None  # PK: 390
    project_id: Optional[int] = None  # PK: 1
    master_activity_id: Optional[int] = None
    site_code: Optional[str] = None  # "GAS-KOR-DRS-001-02"
    project_code: Optional[str] = None
    activity_name: Optional[str] = None
    status_id: int
    status_name: str
    record_date: date

    # Return the structured data directly
    activity_details: Dict[str, Any]
    activity_attachments: Dict[str, List[Dict[str, Any]]] = {}
    last_remark: Optional[str] = None
    created_date: Optional[Any] = Field(default=None, exclude=True)
    updated_date: Optional[Any] = Field(default=None, exclude=True)
    creator: Optional[Any] = Field(default=None, exclude=True)
    updater: Optional[Any] = Field(default=None, exclude=True)

class DPRFilters(BaseModel):
    activity_status: StatusFilterCategory = Field(default_factory=StatusFilterCategory)
    activity_name: ActivityTypeFilterCategory = Field(default_factory=ActivityTypeFilterCategory)

class DPRPaginatedResponse(BaseModel):
    site_ids: Optional[List[int]] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    activities: Dict[str, List[ActivityOut]]
    pagination: PaginationMetadata
    filters: DPRFilters

class SiteActivityFilters(BaseModel):
    activity_status: StatusFilterCategory = Field(default_factory=StatusFilterCategory)
    activity: ActivityTypeFilterCategory = Field(default_factory=ActivityTypeFilterCategory)
    created_by: UserFilterCategory = Field(default_factory=UserFilterCategory)

class SiteActivityPaginatedResponse(BaseModel):
    items: List[ActivityDisplayOut]
    pagination: PaginationMetadata
    filters: SiteActivityFilters

from app.core.enums import EquipmentType, ValveType, TPIAction

def normalize_equipment_type_value(v: Any) -> Any:
    if isinstance(v, str):
        v_norm = v.strip().lower()
        mapping = {
            "joints": EquipmentType.JOINTS,
            "joint": EquipmentType.JOINTS,
            "bends": EquipmentType.BENDS,
            "bend": EquipmentType.BENDS,
            "valves": EquipmentType.VALVES,
            "valve": EquipmentType.VALVES,
            "tees": EquipmentType.TEES,
            "tee": EquipmentType.TEES,
            "elbow": EquipmentType.ELBOW,
            "elbows": EquipmentType.ELBOW,
            "reducer": EquipmentType.REDUCER,
            "reducers": EquipmentType.REDUCER,
            "test lead point": EquipmentType.TEST_LEAD_POINT,
            "pipeline": EquipmentType.PIPELINE
        }
        if v_norm in mapping:
            return mapping[v_norm]
    return v

def normalize_valve_type_value(v: Any) -> Any:
    if isinstance(v, str) and v:
        v_norm = v.strip().lower()
        mapping = {
            "ball valve": ValveType.BALL_VALVE,
            "ball": ValveType.BALL_VALVE,
            "globe valve": ValveType.GLOBE_VALVE,
            "globe": ValveType.GLOBE_VALVE,
            "plug valves": ValveType.PLUG_VALVE,
            "plug valve": ValveType.PLUG_VALVE,
            "plug": ValveType.PLUG_VALVE,
            "butterfly valve": ValveType.BUTTERFLY_VALVE,
            "butterfly": ValveType.BUTTERFLY_VALVE
        }
        if v_norm in mapping:
            return mapping[v_norm]
    return v

class EquipmentItem(BaseModel):
    id: Optional[str] = Field(None, description="Unique ID for this specific item instance")
    equipment_type: EquipmentType
    valve_type: Optional[ValveType] = None
    record_date: Optional[date] = Field(default_factory=date.today)
    equipment_number: Optional[str] = None
    remarks: Optional[str] = None
    status_id: int = 3
    status: Optional[str] = None
    geo_location: Optional[str] = None
    photo_file_keys: List[str] = Field(default=[], description="List of file keys for this equipment")

    @field_validator('equipment_type', mode='before')
    @classmethod
    def apply_normalize_equipment_type(cls, v: Any) -> Any:
        return normalize_equipment_type_value(v)

    @field_validator('valve_type', mode='before')
    @classmethod
    def apply_normalize_valve_type(cls, v: Any) -> Any:
        return normalize_valve_type_value(v)

    @model_validator(mode='after')
    def validate_valve_type(self) -> 'EquipmentItem':
        if self.equipment_type == EquipmentType.VALVES and not self.valve_type:
            raise ValueError("valve_type is required when equipment_type is Valves")
        return self

class LocationCoordinates(BaseModel):
    latitude: float
    longitude: float

    class Config:
        from_attributes = True

class LocationCoordinatesUpdateRequest(BaseModel):
    location_coordinates: LocationCoordinates
    remarks: str

    class Config:
        from_attributes = True

class EquipmentCaptureRequest(BaseModel):
    geo_location: Optional[str] = None
    remarks: Optional[str] = None
    photo_file_key: Optional[str] = None

    @model_validator(mode='after')
    def validate_geo_capture(self) -> 'EquipmentCaptureRequest':
        if self.geo_location and not self.remarks:
            raise ValueError("remarks is mandatory when capturing geo_location")
        if self.remarks and not self.geo_location:
            raise ValueError("geo_location is mandatory when providing remarks for capture")
        return self

class EquipmentBatchStatusUpdate(BaseModel):
    equipment_ids: List[str]
    mark_as_completed_by_supervisor: bool = False

class TPIEquipmentStatusUpdate(BaseModel):
    action: TPIAction
    equipment_ids: List[str]
    remarks: Optional[str] = None
    mark_as_completed_by_tpi: bool = False

class CreateEquipmentDetails(LinearActivityBase):
    model_config = ConfigDict(extra='allow')
    create_equipment: List[EquipmentItem] = []
    mark_as_completed_by_supervisor: bool = False

class EligibleActivityOut(BaseModel):
    id: int
    activity_name: str
    chainage_from: Optional[float] = None
    chainage_to: Optional[float] = None
    laying_methodology: Optional[str] = "Open Trench"
    record_date: Optional[date] = None
    diameter_inch: Optional[float] = 0.0

class ActivityFormState(BaseModel):
    existing_draft: Optional[ActivityOut] = None
    approved_profiles: List[Dict[str, Any]] = []
    is_tpi_drawing_approved: bool = False


class ApprovedProfileOut(BaseModel):
    """Approved trenchless profiles for frontend dropdown."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    activity_name: str
    status: str
    chainage_from: float
    chainage_to: float
    length_km: float
    diameter_inch: float
    trenchless_type: str
    terrain_type: str
    starting_point: str
    ending_point: str
    approved_date: str
    approver: str
    activity_attachments: Dict[str, List[str]] = {}
class CleanBaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int


class ActivityDisplayOut(CleanBaseOut):
    model_config = ConfigDict(from_attributes=True)

    activity_name: str
    status_id: int
    status_name: str
    record_date: date
    laying_methodology: Optional[str] = None
    site_id: Optional[int] = None  # PK: 390
    project_id: Optional[int] = None  # PK: 1
    site_code: Optional[str] = None  # "GAS-KOR-DRS-001-02"
    project_code: Optional[str] = None

    is_feasibility_approved: Optional[bool] = None

    feasibility_details: Optional[Dict[str, Any]] = None
    activity_details: Optional[Dict[str, Any]] = None

    approved_profiles: List[Dict[str, Any]] = []
    created_date: Optional[datetime] = None
    updated_date: Optional[datetime] = None
    remarks: Optional[str] = None

    last_remark: Optional[str] = None
    tpi_remarks: Optional[str] = None
    comments: Optional[List[CommentOut]] = []
# class ActivityDisplayOut(BaseOut):
#     model_config = ConfigDict(from_attributes=True)
#     activity_name: str
#     status_id: int
#     status_name: str
#     record_date: date
#
#     # Changed from Dict to Any to support the rich object (Design + TPI info)
#     feasibility_details: Optional[Any] = None
#     activity_details: Dict[str, Any] = {}
#     approved_profiles: List[Dict[str, Any]] = []
#
#     activity_attachments: Dict[str, List[Dict[str, Any]]] = {}
#     last_remark: Optional[str] = None
