from __future__ import annotations
from pydantic import BaseModel, ConfigDict, Field
from typing import List, Optional, Union, Dict, Any
from datetime import date, datetime
from app.core.enums import SubEquipmentType, GpsSource
from app.modules.common.base_schemas import BaseOut, StatusInfo, UserInfo
from app.modules.comments.schemas import CommentOut
from app.modules.documents.schemas import DocumentOut

class SubEquipmentBase(BaseModel):
    id: Optional[int] = None
    sub_equipment_number: Optional[str] = None
    sub_equipment_type: SubEquipmentType
    serial_number: Optional[str] = None
    ocr_serial_number: Optional[str] = None
    capacity_scmh: Optional[int] = None
    gauge_type: Optional[str] = None
    calibration_start_date: Optional[date] = None
    calibration_end_date: Optional[date] = None
    media_keys: Optional[Union[Dict[str, List[str]], List[Any], None]] = {}
    regulator_type: Optional[str] = None
    calibration_report_keys: Optional[Union[List[str], None]] = None
    calibration_refiling_report_keys: Optional[Union[List[str], None]] = None
    hydrotesting_report_keys: Optional[Union[List[str], None]] = None
    hydrotesting_date: Optional[date] = None
    due_date: Optional[date] = None

class SubEquipmentOut(BaseOut, SubEquipmentBase):
    model_config = ConfigDict(from_attributes=True)
    # Dict keyed by category (matching media_keys structure), e.g.
    # {"gauge": [DocumentOut, ...], "calibration": [...], "hydrotesting": [...]}
    # When media_keys is a plain list the key is "files".
    media_documents: Optional[Dict[str, List[DocumentOut]]] = {}
    calibration_report_documents: Optional[List[DocumentOut]] = {}
    calibration_refiling_report_documents: Optional[List[DocumentOut]] = {}
    hydrotesting_report_documents: Optional[List[DocumentOut]] = {}


class EquipmentUpdate(BaseModel):
    activity_date: Optional[date] = None
    drs_capacity_scmh: int
    is_meter_available: bool = True

    latitude: Optional[float] = None
    longitude: Optional[float] = None

    is_final_submit: bool = False
    remarks: Optional[str] = None
    sub_equipments: List[SubEquipmentBase] = []


class EquipmentOut(BaseOut):
    model_config = ConfigDict(from_attributes=True)
    site_id: int
    status: Optional[StatusInfo] = None
    activity_date: Optional[date]
    equipment_number: str
    drs_capacity_scmh: int
    is_meter_available: bool
    last_remark: Optional[str] = None
    remarks: Optional[str] = None  # Role-filtered remark for current user
    latitude: Optional[float] = None
    longitude: Optional[float] = None

    sub_equipments: List[SubEquipmentOut] = []
    comments: Optional[List[CommentOut]] = []


# ============================================================================
# NEW EQUIPMENT JSON STRUCTURE (Stored in SiteActivity.activity_details)
# ============================================================================

class GeoLocation(BaseModel):
    """Geographic location of equipment."""
    lat: float  # Latitude
    lon: float  # Longitude


class MeterData(BaseModel):
    """Meter sub-equipment data."""
    meter_serial_number: Optional[str] = None
    ocr_serial_number: Optional[str] = None
    sub_equipment_id: Optional[int] = None
    sub_equipment_number: Optional[str] = None
    calibration_start_date: Optional[date] = None
    calibration_end_date: Optional[date] = None
    image_urls: List[str] = Field(default_factory=list)  # Generated from activity_attachments
    image_documents: List[DocumentOut] = Field(default_factory=list)  # Document objects for display
    calibration_urls: Optional[List[str]] = None  # Generated from activity_attachments
    calibration_documents: Optional[List[DocumentOut]] = None  # Document objects for display


class RegulatorData(BaseModel):
    """Regulator sub-equipment data."""
    regulator_type: Optional[str] = None
    regulator_serial_number: Optional[str] = None
    regulator_capacity_bar: Optional[float] = None
    sub_equipment_id: Optional[int] = None
    sub_equipment_number: Optional[str] = None


class GaugeData(BaseModel):
    """Gauge sub-equipment data."""
    gauge_type: Optional[str] = None
    gauge_name: Optional[str] = None
    gauge_serial_number: Optional[str] = None
    sub_equipment_id: Optional[int] = None
    sub_equipment_number: Optional[str] = None
    calibration_start_date: Optional[date] = None
    calibration_end_date: Optional[date] = None
    image_urls: List[str] = Field(default_factory=list)  # Generated from activity_attachments
    image_documents: List[DocumentOut] = Field(default_factory=list)  # Document objects for display


class FilterData(BaseModel):
    """Filter sub-equipment data."""
    filter_make: Optional[str] = None
    filter_model: Optional[str] = None
    filter_serial_number: Optional[str] = None
    flow_rate_schm: Optional[float] = None
    sub_equipment_id: Optional[int] = None
    sub_equipment_number: Optional[str] = None
    calibration_start_date: Optional[date] = None
    calibration_end_date: Optional[date] = None
    image_urls: List[str] = Field(default_factory=list)  # Generated from activity_attachments
    image_documents: List[DocumentOut] = Field(default_factory=list)  # Document objects for display


class GDSData(BaseModel):
    """Gas Detection System (GDS) sub-equipment data."""
    gds_make: Optional[str] = None
    gds_model: Optional[str] = None
    gds_serial_number: Optional[str] = None
    calibration_start_date: Optional[date] = None
    calibration_end_date: Optional[date] = None
    image_urls: List[str] = Field(default_factory=list)  # Generated from activity_attachments
    image_documents: List[DocumentOut] = Field(default_factory=list)  # Document objects for display
    sub_equipment_id: Optional[int] = None
    sub_equipment_number: Optional[str] = None


class ConstSubEquipment(BaseModel):
    """Construction (common) sub-equipment - applies to all streams."""
    meter: Optional[MeterData] = None
    gds: Optional[GDSData] = None


class StreamEquipment(BaseModel):
    """Equipment for a specific stream (A or B)."""
    regulators: Optional[List[RegulatorData]] = None
    gauges: Optional[List[GaugeData]] = None
    filters: Optional[List[FilterData]] = None


class EquipmentDetails(BaseModel):
    """Complete equipment data structure for SiteActivity.activity_details JSON."""
    equipment_number: str  # Auto-generated: e.g., "EQ-001", "EQ-002", etc.
    drs_capacity: int  # Dry Readiness System capacity in SCMH (from project)
    geo_location: GeoLocation  # Geographic coordinates
    gps_source: GpsSource  # system_gps, arrow_device, manual
    # Common/Construction sub-equipment (applies to all streams)
    const_sub_equip: Optional[ConstSubEquipment] = None
    # Stream-specific equipment (Stream A: odd-numbered IDs, Stream B: even-numbered IDs)
    stream_a: Optional[StreamEquipment] = None
    stream_b: Optional[StreamEquipment] = None


class EquipmentActivityCreate(BaseModel):
    """Request schema for creating equipment activity (POST to /activities or /equipments)."""
    site_id: int
    master_activity_id: Optional[int] = None  # "Equipment" MasterActivity ID
    record_date: Optional[date] = None  # Defaults to today if not provided
    is_final_submit: bool = False  # false=draft(3), true=submit to TPI(5)
    status_id: Optional[int] = None  # Deprecated in create flow; backend derives status from is_final_submit
    
    # Equipment data (will be stored in activity_details JSON)
    equipment_number: Optional[str] = None  # If not provided, auto-generates
    # NOTE: drs_capacity is auto-populated from project.demand_scm - not user-editable
    geo_location: GeoLocation  # Required
    gps_source: GpsSource
    const_sub_equip: Optional[ConstSubEquipment] = None
    stream_a: Optional[StreamEquipment] = None
    stream_b: Optional[StreamEquipment] = None
    remarks: Optional[str] = None
    # File uploads (mapping field name to file blob keys)
    activity_attachments: Optional[Dict[str, List[str]]] = None


class EquipmentActivityUpdate(BaseModel):
    """Request schema for partially updating an equipment activity (PATCH)."""
    record_date: Optional[date] = None
    status_id: Optional[int] = None
    is_final_submit: bool = False
    remarks: Optional[str] = None

    # Equipment data (stored in activity_details JSON)
    equipment_number: Optional[str] = None
    geo_location: Optional[GeoLocation] = None
    gps_source: Optional[GpsSource] = None
    const_sub_equip: Optional[ConstSubEquipment] = None
    stream_a: Optional[StreamEquipment] = None
    stream_b: Optional[StreamEquipment] = None
    # File uploads (mapping field name to file blob keys)
    activity_attachments: Optional[Dict[str, List[str]]] = None


class EquipmentActivityOut(BaseModel):
    """Response schema for equipment activity."""
    model_config = ConfigDict(from_attributes=True)
    
    id: int  # SiteActivity ID
    equipment_number: str  # From activity_details
    drs_capacity: int
    geo_location: GeoLocation
    gps_source: GpsSource
    const_sub_equip: Optional[ConstSubEquipment] = None
    stream_a: Optional[StreamEquipment] = None
    stream_b: Optional[StreamEquipment] = None
    
    site_id: int
    status_id: int
    status_name: Optional[str] = None  # Human-readable status name
    record_date: date
    created_date: Optional[datetime] = None
    updated_date: Optional[datetime] = None
    created_at: Optional[date] = None
    created_by: Optional[int] = None
    creator: Optional[UserInfo] = None
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    site_name: Optional[str] = None
    start_date: Optional[date] = None
    target_date: Optional[date] = None
    project_status: Optional[str] = None
    last_remark: Optional[str] = None
    remarks: Optional[str] = None
    tpi_remarks: Optional[str] = None
    updater: Optional[UserInfo] = None
    comments: Optional[List[CommentOut]] = []

# Ensure forward references are resolved for GpsSource
EquipmentDetails.model_rebuild()
EquipmentActivityCreate.model_rebuild()
EquipmentActivityUpdate.model_rebuild()
EquipmentActivityOut.model_rebuild()
'''
are used to force Pydantic v2 to rebuild the models and resolve any forward references,
especially for types like enums or classes that may not have been fully defined at the 
time the model was first created. 
This is necessary when you use type hints that refer to classes or enums defined later in
the file or imported in a way that could cause circular references.

In your case, it ensures that the GpsSource enum is correctly recognized in all the
equipment schemas, preventing errors like "model is not fully defined."

'''