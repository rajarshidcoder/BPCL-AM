"""
Equipment validation and error handling for create/update operations.

This module centralizes all validation logic, authorization checks, and
structured error responses for equipment management endpoints.
"""
from __future__ import annotations

import logging
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.modules.sites.models import Site
from app.modules.projects.models import Project

logger = logging.getLogger(__name__)

_ALNUM_RE = re.compile(r"^[A-Za-z0-9\s\-_/]+$")
_ALLOWED_UPLOAD_EXTS = (".pdf", ".jpg", ".jpeg", ".png")
_METER_IMAGE_ONLY_EXTS = (".jpg", ".jpeg", ".png")
_SUB_EQUIPMENT_NUMBER_PREFIX = {
    "meter": "MTR",
    "gds": "GDS",
    "regulator": "REG",
    "gauge": "GGE",
    "filter": "FTR",
}
_REGULATOR_TYPES = {
    "active",
    "slam shut",
    "monitor",
    "monitor cum slam shut",
    "creep relief valve",
}
_GAUGE_TYPES = {"pressure", "temperature", "others"}

MANDATORY_FIELDS_MESSAGE = "Enter all mandatory fields to proceed."
INVALID_FILE_FORMAT_MESSAGE = "Enter Supported formats only"
GEO_LOCATION_REQUIRED_MESSAGE = "Please capture geo-location before submitting."


# ============================================================================
# FIELD DISPLAY NAMES
# ============================================================================

_FIELD_DISPLAY_NAMES: dict[str, str] = {
    "site_id": "Site ID",
    "equipment_number": "Equipment Number",
    "drs_capacity": "DRS Capacity",
    "geo_location": "Geographic Location",
    "const_sub_equip": "Construction Sub-Equipment",
    "stream_a": "Stream A Equipment",
    "stream_b": "Stream B Equipment",
    "record_date": "Record Date",
    "status_id": "Status",
}


def _field_display_name(field_key: str) -> str:
    """Get human-readable field name for error messages."""
    return _FIELD_DISPLAY_NAMES.get(field_key, field_key.replace("_", " ").title())


# ============================================================================
# SITE & PROJECT VALIDATION
# ============================================================================

async def validate_site_exists(
    db: AsyncSession,
    site_id: int,
) -> Site:
    """
    Fetch and validate that a site exists.
    
    Raises:
        HTTPException(404): Site not found
    
    Returns:
        Site object with project and geo_area preloaded
    """
    site_query = select(Site).options(
        joinedload(Site.project).selectinload(Project.asset),
        joinedload(Site.geo_area)
    ).where(Site.id == site_id)
    
    site_res = await db.execute(site_query)
    site_obj = site_res.scalar_one_or_none()
    
    if not site_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "not_found",
                "message": "Site not found",
                "site_id": site_id
            }
        )
    
    return site_obj


async def validate_project_exists(
    site_id: int,
    project: Optional[Project],
) -> Project:
    """
    Validate that a project is linked to the site.
    
    Raises:
        HTTPException(404): Project not found
    
    Returns:
        Project object
    """
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "not_found",
                "message": "Project not found for this site",
                "site_id": site_id
            }
        )
    
    return project


# ============================================================================
# DATE VALIDATION
# ============================================================================

def _get_effective_project_end_date(project: Project) -> Optional[date]:
    """Prefer provisional extended target date; fallback to target date."""
    details = getattr(project, "project_details", None) or {}

    provisional_raw = details.get("provisional_extended_target_date")
    if provisional_raw is None:
        provisional_raw = getattr(project, "provisional_extended_target_date", None)

    if isinstance(provisional_raw, date):
        return provisional_raw
    if isinstance(provisional_raw, str) and provisional_raw:
        try:
            return date.fromisoformat(provisional_raw)
        except ValueError:
            pass

    return getattr(project, "target_date", None)


def resolve_record_date(
    record_date: date | str | None,
    project: Project,
) -> date:
    """Resolve missing date to today and validate against project timeline."""
    resolved_date = record_date or date.today()
    if isinstance(resolved_date, str):
        try:
            resolved_date = date.fromisoformat(resolved_date)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "invalid_date",
                    "message": "Invalid date format. Use YYYY-MM-DD",
                    "record_date": resolved_date,
                    "field": "record_date",
                },
            )
    return resolved_date

def validate_record_date(
    record_date: date | str | None,
    project: Project,
) -> date:
    """
    Validate that record_date falls within project timeline.
    
    Raises:
        HTTPException(400): Date validation failed
    """
    record_date = resolve_record_date(record_date, project)

    if record_date > date.today():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_date",
                "message": "Future date is not allowed",
                "record_date": record_date.isoformat(),
                "field": "record_date"
            }
        )
    
    # Check start date
    if project.start_date and record_date < project.start_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_date",
                "message": "Record date cannot be before the project start date",
                "record_date": record_date.isoformat(),
                "project_start_date": project.start_date.isoformat(),
                "field": "record_date"
            }
        )
    
    effective_end_date = _get_effective_project_end_date(project)
    if effective_end_date and record_date > effective_end_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_date",
                "message": "Record date cannot be after the project end date",
                "record_date": record_date.isoformat(),
                "project_end_date": effective_end_date.isoformat(),
                "field": "record_date",
            }
        )

    return record_date


def validate_activity_date(
    activity_date: date,
    project: Project,
) -> None:
    """
    Validate that activity_date falls within project timeline.
    
    Raises:
        HTTPException(400): Date validation failed
    """
    if not activity_date:
        return
    
    # Check start date
    if project.start_date and activity_date < project.start_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_date",
                "message": "Activity date cannot be before the project start date",
                "activity_date": activity_date.isoformat(),
                "project_start_date": project.start_date.isoformat(),
                "field": "activity_date"
            }
        )
    
    # End-date and workflow checks are enforced centrally via
    # assert_project_activity_write_allowed in equipment service layer.


# ============================================================================
# EQUIPMENT STATUS VALIDATION
# ============================================================================

def validate_equipment_status_allows_edit(
    current_status_id: int,
    is_final_submit: bool = False,
) -> None:
    """
    Validate that equipment status allows modifications.
    
    Raises:
        HTTPException(400): Status doesn't allow operation
    """
    # Status 9 = Approved, 10 = Rejected (locked)
    if current_status_id in {9, 10}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_state",
                "message": "This record has already been approved and cannot be edited",
                "current_status_id": current_status_id,
                "field": "status_id"
            }
        )
    
    # Status 5 = Submitted, 7 = Resubmitted (under review)
    if current_status_id in {5, 7} and is_final_submit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_state",
                "message": "Record is under review. Please wait for TPI to send it back before resubmitting",
                "current_status_id": current_status_id,
                "field": "status_id"
            }
        )
    
    # Status 5 = Submitted, 7 = Resubmitted (can't move back to draft)
    if current_status_id in {5, 7} and not is_final_submit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_state",
                "message": "Record is currently under review and cannot be moved back to draft",
                "current_status_id": current_status_id,
                "field": "status_id"
            }
        )


# ============================================================================
# GEO LOCATION VALIDATION
# ============================================================================

def validate_geo_location(
    lat: Optional[float],
    lon: Optional[float],
) -> None:
    """
    Validate geographic location coordinates.
    
    Raises:
        HTTPException(400): Invalid coordinates
    """
    if lat is None or lon is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "validation_error",
                "message": GEO_LOCATION_REQUIRED_MESSAGE,
                "field": "geo_location"
            }
        )
    
    # Validate latitude range: -90 to 90
    if not (-90 <= lat <= 90):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "validation_error",
                "message": "Latitude must be between -90 and 90",
                "field": "geo_location.lat",
                "value": lat,
                "valid_range": "-90 to 90"
            }
        )
    
    # Validate longitude range: -180 to 180
    if not (-180 <= lon <= 180):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "validation_error",
                "message": "Longitude must be between -180 and 180",
                "field": "geo_location.lon",
                "value": lon,
                "valid_range": "-180 to 180"
            }
        )


# ============================================================================
# DRS CAPACITY VALIDATION
# ============================================================================

def validate_drs_capacity(
    drs_capacity: Optional[int],
    field_name: str = "drs_capacity",
) -> None:
    """
    Validate DRS capacity value.
    
    Raises:
        HTTPException(400): Invalid capacity
    """
    if drs_capacity is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "validation_error",
                "message": "DRS capacity is required",
                "field": field_name
            }
        )
    
    if drs_capacity <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "validation_error",
                "message": "DRS capacity must be greater than zero",
                "field": field_name,
                "value": drs_capacity,
                "minimum": 1
            }
        )


# ============================================================================
# ATTACHMENT KEYS VALIDATION
# ============================================================================

def validate_common_equipment_attachments(
    activity_attachments: dict,
) -> None:
    """
    Validate that common equipment (meter, gds) have only 1 image each.
    
    Common equipment applies to all streams, so only 1 image per type is allowed.
    Stream-specific equipment (regulator, gauge, filter) can have images per stream.
    
    Raises:
        HTTPException(400): Invalid attachment configuration
    """
    if not activity_attachments:
        return
    
    # Common equipment should have only 1 image key (e.g., "meter_001", not "meter_001" and "meter_002")
    common_equipment_types = ["meter", "gds"]
    
    for equipment_type in common_equipment_types:
        # Find all keys matching this equipment type (meter_001, meter_002, etc.)
        matching_keys = [
            key for key in activity_attachments.keys()
            if key.startswith(equipment_type + "_")
        ]
        
        if len(matching_keys) > 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "validation_error",
                    "message": f"Common equipment '{equipment_type}' can only have 1 image. Found {len(matching_keys)}: {', '.join(matching_keys)}",
                    "field": "activity_attachments",
                    "equipment_type": equipment_type,
                    "max_images": 1,
                    "found_images": matching_keys
                }
            )


def _validate_alnum_max_50(value: Optional[str], field_name: str, required: bool = False) -> None:
    if required and (value is None or not str(value).strip()):
        raise HTTPException(400, MANDATORY_FIELDS_MESSAGE)
    if value is None:
        return
    text = str(value).strip()
    if len(text) > 50:
        raise HTTPException(400, f"{field_name} must be <= 50 characters.")
    if text and not _ALNUM_RE.match(text):
        raise HTTPException(400, f"{field_name} must be alphanumeric.")


def validate_activity_attachment_file_rules(activity_attachments: dict) -> None:
    """Validate file key lists and allowed formats for create equipment payload."""
    if not activity_attachments:
        return

    for field_name, keys in activity_attachments.items():
        if field_name.lower().startswith(("fex", "fire_extinguisher")):
            raise HTTPException(400, "Fire extinguisher is not supported in create equipment flow.")

        if not isinstance(keys, list):
            raise HTTPException(400, f"{field_name} must be a list of file keys.")

        if len(keys) > 1:
            raise HTTPException(400, f"Only one file is allowed for {field_name}.")

        for file_key in keys:
            lower_key = str(file_key).lower()
            if not lower_key.endswith(_ALLOWED_UPLOAD_EXTS):
                raise HTTPException(400, INVALID_FILE_FORMAT_MESSAGE)
            if field_name.lower().startswith("meter") and "image" in field_name.lower():
                if not lower_key.endswith(_METER_IMAGE_ONLY_EXTS):
                    raise HTTPException(400, INVALID_FILE_FORMAT_MESSAGE)


def validate_sub_equipment_number_format(
    equipment_type: str,
    sub_equipment_number: Optional[str],
) -> None:
    """Validate strict sub-equipment number format by equipment type."""
    if not sub_equipment_number:
        return

    prefix = _SUB_EQUIPMENT_NUMBER_PREFIX.get((equipment_type or "").lower())
    if not prefix:
        raise HTTPException(400, f"Unsupported equipment type: {equipment_type}")

    value = str(sub_equipment_number).strip().upper()
    pattern = rf"^{prefix}-\d{{3}}-\d{{3}}$"
    if not re.match(pattern, value):
        raise HTTPException(
            400,
            (
                f"Invalid sub_equipment_number '{sub_equipment_number}' for {equipment_type}. "
                f"Expected format: {prefix}-001-001"
            ),
        )


def validate_sub_equipment_id_for_edit(
    equipment_type: str,
    incoming_sub_equipment_id: Optional[int],
    existing_item: Optional[dict],
    used_ids: set[int],
) -> None:
    """Prevent selecting another sub-equipment ID while editing a fixed slot."""
    if incoming_sub_equipment_id is None:
        return

    existing_id = None
    if isinstance(existing_item, dict):
        raw_existing_id = existing_item.get("sub_equipment_id")
        if raw_existing_id is not None:
            try:
                existing_id = int(raw_existing_id)
            except (TypeError, ValueError):
                existing_id = None

    if existing_id is not None and incoming_sub_equipment_id != existing_id:
        raise HTTPException(
            400,
            (
                f"Invalid sub_equipment_id for {equipment_type}. "
                f"Expected ID {existing_id}, got {incoming_sub_equipment_id}."
            ),
        )

    if existing_id is None and incoming_sub_equipment_id in used_ids:
        raise HTTPException(
            400,
            (
                f"sub_equipment_id {incoming_sub_equipment_id} belongs to a different sub-equipment. "
                "Please use the correct ID for this field."
            ),
        )


def _validate_date_pair(start_date: Optional[date], end_date: Optional[date], field_name: str) -> None:
    if start_date and end_date and end_date < start_date:
        raise HTTPException(400, f"{field_name} end date cannot be before start date.")


def _validate_regulator_capacity_bar(value: Optional[float], field_name: str) -> None:
    if value is None:
        return
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise HTTPException(400, f"{field_name} must be a valid numeric value.")
    if dec < 0 or dec >= 100:
        raise HTTPException(400, f"{field_name} must be less than 100.")
    if abs(dec.as_tuple().exponent) > 2:
        raise HTTPException(400, f"{field_name} supports up to 2 decimal places.")


def validate_equipment_activity_payload(
    *,
    activity_details: dict,
    is_final_submit: bool,
) -> None:
    """Validate business-critical payload rules for create equipment flow."""
    geo = activity_details.get("geo_location") or {}
    lat = geo.get("lat")
    lon = geo.get("lon")
    validate_geo_location(lat, lon)

    if not is_final_submit:
        return

    const_sub = activity_details.get("const_sub_equip") or {}
    stream_a = activity_details.get("stream_a") or {}
    stream_b = activity_details.get("stream_b") or {}

    meter = const_sub.get("meter")
    gds = const_sub.get("gds")
    if not meter:
        raise HTTPException(400, MANDATORY_FIELDS_MESSAGE)
    if not gds:
        raise HTTPException(400, MANDATORY_FIELDS_MESSAGE)

    for stream_name, stream_obj in (("Stream A", stream_a), ("Stream B", stream_b)):
        if not stream_obj:
            raise HTTPException(400, MANDATORY_FIELDS_MESSAGE)
        for key in ("regulators", "gauges", "filters"):
            items = stream_obj.get(key)
            if not items or not isinstance(items, list) or len(items) == 0:
                raise HTTPException(400, MANDATORY_FIELDS_MESSAGE)

    # Meter validation
    _validate_alnum_max_50(
        meter.get("meter_serial_number") or meter.get("meter_serial"),
        "Meter serial number",
        required=True,
    )
    _validate_alnum_max_50(meter.get("ocr_serial_number"), "Meter OCR serial number")
    _validate_date_pair(meter.get("calibration_start_date"), meter.get("calibration_end_date"), "Meter calibration")

    # GDS validation
    _validate_alnum_max_50(gds.get("gds_make"), "GDS make", required=True)
    _validate_alnum_max_50(
        gds.get("gds_serial_number") or gds.get("gds_serial"),
        "GDS serial number",
        required=True,
    )
    _validate_alnum_max_50(gds.get("gds_model"), "GDS model number")
    _validate_date_pair(gds.get("calibration_start_date"), gds.get("calibration_end_date"), "GDS calibration")

    for stream_name, stream_obj in (("Stream A", stream_a), ("Stream B", stream_b)):
        for key, equip_type, type_label in [
            ("regulators", "regulator", "Regulator"),
            ("gauges", "gauge", "Gauge"),
            ("filters", "filter", "Filter"),
        ]:
            items = stream_obj.get(key) or []
            for idx, item in enumerate(items):
                label = f"{stream_name} {type_label} #{idx+1}"
                if equip_type == "regulator":
                    _validate_alnum_max_50(
                        item.get("regulator_serial_number") or item.get("regulator_serial"),
                        f"{label} serial",
                        required=True,
                    )
                    regulator_type = (item.get("regulator_type") or "").strip().lower()
                    if not regulator_type:
                        raise HTTPException(400, MANDATORY_FIELDS_MESSAGE)
                    if regulator_type not in _REGULATOR_TYPES:
                        raise HTTPException(400, f"Invalid {label} type.")
                    _validate_regulator_capacity_bar(item.get("regulator_capacity_bar"), f"{label} capacity (BAR)")
                elif equip_type == "gauge":
                    _validate_alnum_max_50(
                        item.get("gauge_serial_number") or item.get("gauge_serial"),
                        f"{label} serial",
                        required=True,
                    )
                    gauge_type = (item.get("gauge_type") or "").strip().lower()
                    if gauge_type not in _GAUGE_TYPES:
                        raise HTTPException(400, f"Invalid {label} type.")
                    _validate_date_pair(item.get("calibration_start_date"), item.get("calibration_end_date"), f"{label} calibration")
                elif equip_type == "filter":
                    _validate_alnum_max_50(item.get("filter_make"), f"{label} make", required=True)
                    _validate_alnum_max_50(
                        item.get("filter_serial_number") or item.get("filter_serial"),
                        f"{label} serial",
                        required=True,
                    )
                    _validate_alnum_max_50(item.get("filter_model"), f"{label} model")
                    _validate_date_pair(item.get("calibration_start_date"), item.get("calibration_end_date"), f"{label} calibration")
                    flow_rate = item.get("flow_rate_schm")
                    if flow_rate is not None and (flow_rate < 0 or flow_rate > 9999):
                        raise HTTPException(400, f"{label} flow rate must be up to 4 digits.")
