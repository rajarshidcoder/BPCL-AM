from __future__ import annotations

import logging
import re
from datetime import date
from typing import Optional

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from starlette import status

from app.modules.contractors.models import Contractor
from app.modules.projects.models import Project
from app.modules.projects import schemas
from app.modules.tpi_engineers.models import TpiEngineer
from app.modules.users.models import User


logger = logging.getLogger(__name__)


def _find_missing_required_fields(required_fields: dict[str, object]) -> list[str]:
    """Return keys with missing/blank values for validation diagnostics."""
    missing: list[str] = []
    for key, value in required_fields.items():
        if value is None:
            missing.append(key)
            continue
        if isinstance(value, str) and not value.strip():
            missing.append(key)
    return missing


_FIELD_DISPLAY_NAMES: dict[str, str] = {
    "project_name": "Project Name",
    "asset_id": "Asset",
    "geo_area_id": "Geographical Area",
    "area_name": "Area Name",
    "start_date": "Start Date",
    "target_date": "Target Date",
    "street_address": "Street Address",
    "city": "City",
    "state": "State",
    "pincode": "PIN Code",
    "demand_scm": "DRS Capacity (SCMH)",
    "planned_latitude": "Planned Latitude",
    "planned_longitude": "Planned Longitude",
    "contractor_id": "Contractor",
    "tpi_engineer_id": "TPI Engineer",
    "remarks": "Remarks",
}


def _field_display_name(field_key: str) -> str:
    return _FIELD_DISPLAY_NAMES.get(field_key, field_key.replace("_", " ").title())


def extract_provisional_from_details(details: Optional[dict]) -> Optional[date]:
    data = details or {}
    raw = data.get("provisional_extended_target_date")
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str) and raw:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    return None


def has_peso_file(files_by_label: dict[str, list[UploadFile]]) -> bool:
    return bool(files_by_label.get("peso_doc_path"))


def coerce_bool(value, *, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"false", "0", "no", "n", "off"}:
            return False
        if normalized in {"true", "1", "yes", "y", "on"}:
            return True
    return default


def extract_peso_from_details(
    details: Optional[dict],
    *,
    fallback_available: bool = False,
) -> tuple[bool, bool, Optional[date]]:
    data = details or {}
    is_peso = coerce_bool(data.get("is_peso_applicable", True), default=True)
    is_peso_available = coerce_bool(
        data.get("is_peso_available", fallback_available),
        default=fallback_available,
    )

    valid_upto_raw = data.get("peso_valid_upto")
    valid_upto: Optional[date] = None
    if isinstance(valid_upto_raw, date):
        valid_upto = valid_upto_raw
    elif isinstance(valid_upto_raw, str) and valid_upto_raw:
        try:
            valid_upto = date.fromisoformat(valid_upto_raw)
        except ValueError:
            valid_upto = None

    if not is_peso:
        return False, False, None
    if not is_peso_available:
        return True, False, None
    return is_peso, is_peso_available, valid_upto


def apply_peso_to_details(
    details: Optional[dict],
    *,
    is_peso_applicable: Optional[bool],
    is_peso_available: Optional[bool],
    peso_valid_upto: Optional[date],
    clear_valid_upto_if_none: bool = False,
) -> dict:
    out = (details or {}).copy()
    if is_peso_applicable is not None:
        out["is_peso_applicable"] = is_peso_applicable
        if not is_peso_applicable:
            out["is_peso_available"] = False
            out["peso_valid_upto"] = None
            return out

    if is_peso_available is not None:
        out["is_peso_available"] = is_peso_available
        # Auto-enable is_peso_applicable if is_peso_available is being set to True
        if is_peso_available and is_peso_applicable is None:
            out["is_peso_applicable"] = True

    effective_is_peso_available = coerce_bool(
        out.get("is_peso_available", False),
        default=False,
    )
    if not effective_is_peso_available:
        out["peso_valid_upto"] = None
        return out

    if peso_valid_upto is not None:
        out["peso_valid_upto"] = peso_valid_upto.isoformat()
    elif clear_valid_upto_if_none:
        out["peso_valid_upto"] = None

    return out


def resolve_create_peso_state(payload: schemas.ProjectCreate) -> tuple[bool, bool, Optional[date]]:
    details_is_peso, details_is_peso_available, details_valid_upto = extract_peso_from_details(payload.project_details)
    effective_is_peso = payload.is_peso_applicable if payload.is_peso_applicable is not None else details_is_peso
    effective_is_peso_available = (
        payload.is_peso_available if payload.is_peso_available is not None else details_is_peso_available
    )
    effective_valid_upto = payload.peso_valid_upto if payload.peso_valid_upto is not None else details_valid_upto

    if not effective_is_peso:
        return False, False, None
    if not effective_is_peso_available:
        return True, False, None
    return True, True, effective_valid_upto


def resolve_update_peso_state(
    db_obj: Project,
    payload: schemas.ProjectUpdate,
) -> tuple[bool, bool, Optional[date]]:
    existing_is_peso, existing_is_peso_available, existing_valid_upto = extract_peso_from_details(
        db_obj.project_details,
        fallback_available=bool(db_obj.peso_doc_path),
    )
    incoming_is_peso, incoming_is_peso_available, incoming_valid_upto = extract_peso_from_details(
        payload.project_details,
    )

    effective_is_peso = (
        payload.is_peso_applicable
        if payload.is_peso_applicable is not None
        else incoming_is_peso
        if payload.project_details is not None and "is_peso_applicable" in payload.project_details
        else existing_is_peso
    )
    effective_is_peso_available = (
        payload.is_peso_available
        if payload.is_peso_available is not None
        else incoming_is_peso_available
        if payload.project_details is not None and "is_peso_available" in payload.project_details
        else existing_is_peso_available
    )
    effective_valid_upto = (
        payload.peso_valid_upto
        if payload.peso_valid_upto is not None
        else incoming_valid_upto
        if payload.project_details is not None and "peso_valid_upto" in payload.project_details
        else existing_valid_upto
    )

    if not effective_is_peso:
        return False, False, None
    if not effective_is_peso_available:
        return True, False, None
    return True, True, effective_valid_upto


def validate_steel_project_details(details: Optional[dict]) -> schemas.SteelPipelineProjectDetails:
    try:
        return schemas.SteelPipelineProjectDetails(**(details or {}))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Invalid Steel project details: {exc}")


def validate_drs_project_details(details: Optional[dict]) -> schemas.DRSProjectDetails:
    try:
        return schemas.DRSProjectDetails(**(details or {}))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Invalid DRS project details: {exc}")


def normalize_doc_label(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (label or "").strip().lower()).strip("_")


def count_category_files(files_by_label: dict[str, list[UploadFile]], category: str) -> int:
    target = normalize_doc_label(category)
    total = 0
    for raw_label, files in (files_by_label or {}).items():
        if normalize_doc_label(raw_label) == target:
            total += len(files or [])
    return total


def count_existing_category_paths(db_obj: Project, category: str) -> int:
    project_paths = db_obj.project_document_paths or {}
    if isinstance(project_paths, list):
        project_paths = {"other": project_paths}

    normalized = normalize_doc_label(category)
    raw = project_paths.get(category)
    if raw is None:
        for key, value in project_paths.items():
            if normalize_doc_label(str(key)) == normalized:
                raw = value
                break

    if isinstance(raw, list):
        return len(raw)
    return 0


def validate_pincode(pincode: Optional[str]) -> None:
    if pincode is None:
        return
    if not re.fullmatch(r"[1-9][0-9]{5}", str(pincode).strip()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid PIN code. PIN must be 6 digits, numeric, and cannot start with 0.",
        )


def validate_demand_scm(demand_scm: Optional[float]) -> None:
    if demand_scm is None:
        return
    if int(demand_scm) != demand_scm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="DRS Capacity (SCMH) must be a whole number with no decimals.",
        )
    if demand_scm <= 0 or demand_scm > 9999:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="DRS Capacity (SCMH) must be between 1 and 9999.",
        )


def validate_extended_target_date(provisional_extended_target_date: Optional[date]) -> None:
    if provisional_extended_target_date is None:
        return
    if provisional_extended_target_date < date.today():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Extended target date cannot be a past date.",
        )


def validate_project_name(project_name: Optional[str]) -> None:
    if project_name is None:
        return
    if len(project_name) > 200:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Project Name must be at most 200 characters.",
        )


def validate_area_name(area_name: Optional[str]) -> None:
    if area_name is None:
        return
    if len(area_name) > 200:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Area must be at most 200 characters.",
        )


def validate_remarks_for_submit(remarks: Optional[str]) -> None:
    if remarks is None or not str(remarks).strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Remarks are mandatory while submitting form to TM.",
        )
    if len(str(remarks)) > 500:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Remarks must be at most 500 characters.",
        )


def validate_peso_file_type(files_by_label: dict[str, list[UploadFile]]) -> None:
    for file_obj in files_by_label.get("peso_doc_path", []):
        filename = (file_obj.filename or "").lower()
        if not filename.endswith(".pdf"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Supported formats only: PDF for PESO document.",
            )


async def validate_vendor_assignment_rules(
    db: AsyncSession,
    *,
    geo_area_id: int,
    asset_id: int,
    contractor_id: int,
    tpi_engineer_id: int,
) -> None:
    await validate_contractor_assignment_rules(
        db,
        geo_area_id=geo_area_id,
        asset_id=asset_id,
        contractor_id=contractor_id,
    )
    await validate_tpi_assignment_rules(
        db,
        geo_area_id=geo_area_id,
        asset_id=asset_id,
        tpi_engineer_id=tpi_engineer_id,
    )


async def validate_contractor_assignment_rules(
    db: AsyncSession,
    *,
    geo_area_id: int,
    asset_id: int,
    contractor_id: int,
) -> None:
    logger.debug(
        "PROJECT_VALIDATION_CONTRACTOR_CHECK | geo_area_id=%s asset_id=%s contractor_id=%s",
        geo_area_id,
        asset_id,
        contractor_id,
    )

    contractor = await db.scalar(
        select(Contractor)
        .where(
            Contractor.id == contractor_id,
            Contractor.is_deleted == 0,
            Contractor.is_active == 1,
        )
        .options(joinedload(Contractor.user).selectinload(User.specialized_assets))
    )
    if not contractor:
        logger.warning(
            "PROJECT_VALIDATION_VENDOR_FAIL | reason=inactive_or_missing_contractor contractor_id=%s",
            contractor_id,
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Assigned contractor is not active.")

    if contractor.geo_area_id != geo_area_id:
        logger.warning(
            "PROJECT_VALIDATION_VENDOR_FAIL | reason=contractor_geo_area_mismatch selected_geo_area_id=%s contractor_geo_area_id=%s",
            geo_area_id,
            contractor.geo_area_id,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Assigned contractor must belong to the selected geographical area.",
        )

    contractor_assets = {asset.id for asset in (contractor.user.specialized_assets if contractor.user else [])}
    if asset_id not in contractor_assets:
        logger.warning(
            "PROJECT_VALIDATION_VENDOR_FAIL | reason=contractor_asset_tag_mismatch asset_id=%s contractor_assets=%s",
            asset_id,
            sorted(contractor_assets),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Assigned contractor must be tagged for the selected asset type.",
        )


async def validate_tpi_assignment_rules(
    db: AsyncSession,
    *,
    geo_area_id: int,
    asset_id: int,
    tpi_engineer_id: int,
) -> None:
    logger.debug(
        "PROJECT_VALIDATION_TPI_CHECK | geo_area_id=%s asset_id=%s tpi_engineer_id=%s",
        geo_area_id,
        asset_id,
        tpi_engineer_id,
    )

    tpi = await db.scalar(
        select(TpiEngineer)
        .where(
            TpiEngineer.id == tpi_engineer_id,
            TpiEngineer.is_deleted == 0,
            TpiEngineer.is_active == 1,
        )
        .options(joinedload(TpiEngineer.user).selectinload(User.specialized_assets))
    )
    if not tpi:
        logger.warning(
            "PROJECT_VALIDATION_VENDOR_FAIL | reason=inactive_or_missing_tpi tpi_engineer_id=%s",
            tpi_engineer_id,
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Assigned TPI is not active.")

    if tpi.geo_area_id != geo_area_id:
        logger.warning(
            "PROJECT_VALIDATION_VENDOR_FAIL | reason=tpi_geo_area_mismatch selected_geo_area_id=%s tpi_geo_area_id=%s",
            geo_area_id,
            tpi.geo_area_id,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Assigned TPI must belong to the selected geographical area.",
        )

    tpi_assets = {asset.id for asset in (tpi.user.specialized_assets if tpi.user else [])}
    if asset_id not in tpi_assets:
        logger.warning(
            "PROJECT_VALIDATION_VENDOR_FAIL | reason=tpi_asset_tag_mismatch asset_id=%s tpi_assets=%s",
            asset_id,
            sorted(tpi_assets),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Assigned TPI must be tagged for the selected asset type.",
        )


async def validate_create_submission_requirements(
    db: AsyncSession,
    *,
    payload: schemas.ProjectCreate,
    files_by_label: dict[str, list[UploadFile]],
    asset_name: str,
) -> None:
    logger.debug(
        "PROJECT_CREATE_VALIDATION_START | final_submit=%s asset_name=%s file_labels=%s",
        payload.is_final_submit,
        asset_name,
        sorted((files_by_label or {}).keys()),
    )

    validate_project_name(payload.project_name)
    validate_area_name(payload.area_name)
    validate_pincode(payload.pincode)
    validate_demand_scm(payload.demand_scm)
    validate_peso_file_type(files_by_label)
    validate_extended_target_date(payload.provisional_extended_target_date)

    if payload.contractor_id is not None:
        await validate_contractor_assignment_rules(
            db,
            geo_area_id=payload.geo_area_id,
            asset_id=payload.asset_id,
            contractor_id=payload.contractor_id,
        )

    if payload.tpi_engineer_id is not None:
        await validate_tpi_assignment_rules(
            db,
            geo_area_id=payload.geo_area_id,
            asset_id=payload.asset_id,
            tpi_engineer_id=payload.tpi_engineer_id,
        )

    if not payload.is_final_submit:
        return

    validate_remarks_for_submit(payload.remarks)

    if "DRS" not in (asset_name or "").upper():
        return

    details = (payload.project_details or {}).copy()
    street = payload.street_address or details.get("street_address")
    city = payload.city or details.get("city")
    state_value = payload.state or details.get("state")
    pincode = payload.pincode or details.get("pincode")
    demand = payload.demand_scm if payload.demand_scm is not None else details.get("demand_scm")
    latitude = payload.planned_latitude if payload.planned_latitude is not None else details.get("planned_latitude")
    longitude = payload.planned_longitude if payload.planned_longitude is not None else details.get("planned_longitude")

    required_fields = {
        "project_name": payload.project_name,
        "asset_id": payload.asset_id,
        "geo_area_id": payload.geo_area_id,
        "area_name": payload.area_name,
        "start_date": payload.start_date,
        "target_date": payload.target_date,
        "street_address": street,
        "city": city,
        "state": state_value,
        "pincode": pincode,
    }
    missing_required = _find_missing_required_fields(required_fields)
    if missing_required:
        logger.warning(
            "PROJECT_CREATE_VALIDATION_FAIL | reason=missing_mandatory_fields missing=%s required_snapshot=%s",
            missing_required,
            required_fields,
        )
        field_key = missing_required[0]
        field_label = _field_display_name(field_key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"field": field_key, "message": f"{field_label} is required."},
        )

    validate_pincode(str(pincode) if pincode is not None else None)
    if demand is None:
        logger.warning(
            "PROJECT_CREATE_VALIDATION_FAIL | reason=missing_demand_scm payload_demand=%s details_demand=%s",
            payload.demand_scm,
            details.get("demand_scm"),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"field": "demand_scm", "message": "DRS Capacity (SCMH) is required."},
        )
    validate_demand_scm(float(demand) if demand is not None else None)

    if latitude is None or longitude is None:
        logger.warning(
            "PROJECT_CREATE_VALIDATION_FAIL | reason=missing_coordinates latitude=%s longitude=%s",
            latitude,
            longitude,
        )
        coord_key = "planned_latitude" if latitude is None else "planned_longitude"
        coord_label = _field_display_name(coord_key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"field": coord_key, "message": f"{coord_label} is required."},
        )

    if payload.contractor_id is None or payload.tpi_engineer_id is None:
        missing_vendor = "contractor_id" if payload.contractor_id is None else "tpi_engineer_id"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"field": missing_vendor, "message": f"{_field_display_name(missing_vendor)} is required."},
        )

    await validate_vendor_assignment_rules(
        db,
        geo_area_id=payload.geo_area_id,
        asset_id=payload.asset_id,
        contractor_id=payload.contractor_id,
        tpi_engineer_id=payload.tpi_engineer_id,
    )

    drawings_count = count_category_files(files_by_label, "drawings")
    if drawings_count <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload required project documents to proceed.",
        )
    if drawings_count > 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload Drawings allows up to 3 files.",
        )

    survey_count = count_category_files(files_by_label, "survey_reports")
    if survey_count > 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload Survey Report allows up to 3 files.",
        )


_POST_APPROVAL_STATUSES = {8, 9, 11}

_POST_APPROVAL_ALLOWED_FIELDS = {
    # TM-reapproval trigger fields
    "target_date",
    "provisional_extended_target_date",
    "demand_scm",
    "contractor_id",
    "tpi_engineer_id",
    "supervisor_id",
    # Additional tracked edit fields
    "planned_latitude",
    "planned_longitude",
    "is_peso_applicable",
    "is_peso_available",
    "peso_valid_upto",
    # Always-allowed meta fields
    "remarks",
    "is_final_submit",
    "project_details",
}


async def validate_update_submission_requirements(
    db: AsyncSession,
    *,
    db_obj: Project,
    payload: schemas.ProjectUpdate,
    files_by_label: dict[str, list[UploadFile]],
    asset_name: str,
) -> None:
    logger.debug(
        "PROJECT_UPDATE_VALIDATION_START | project_id=%s final_submit=%s asset_name=%s file_labels=%s",
        db_obj.id,
        payload.is_final_submit,
        asset_name,
        sorted((files_by_label or {}).keys()),
    )

    # After TM approval, restrict editable fields to those that either trigger
    # re-approval or are tracked in edit history. For locked fields, only error if value actually changed.
    if db_obj.status_id in _POST_APPROVAL_STATUSES:
        disallowed = payload.model_fields_set - _POST_APPROVAL_ALLOWED_FIELDS
        if disallowed:
            # Define fields that may be in project_details
            details_fields = {"street_address", "city", "state", "pincode", "planned_latitude", "planned_longitude"}
            existing_details = db_obj.project_details or {}
            incoming_details = payload.project_details or {}
            
            # Check each disallowed field: only error if it actually changed
            for field in sorted(disallowed):
                incoming_value = getattr(payload, field, None)
                
                # Get DB value - check project_details first for certain fields
                if field in details_fields:
                    db_value = incoming_details.get(field) or existing_details.get(field) or getattr(db_obj, field, None)
                else:
                    db_value = getattr(db_obj, field, None)
                
                # Allow if values are the same (frontend sending same data)
                if incoming_value == db_value:
                    continue
                
                # Error only if values differ
                field_label = _field_display_name(field)
                logger.warning(
                    "PROJECT_UPDATE_VALIDATION_FAIL | reason=locked_post_approval_field_changed "
                    "project_id=%s status_id=%s field=%s old=%s new=%s",
                    db_obj.id,
                    db_obj.status_id,
                    field,
                    db_value,
                    incoming_value,
                )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "field": field,
                        "message": f"{field_label} cannot be edited after TM approval.",
                    },
                )

    validate_project_name(payload.project_name)
    validate_area_name(payload.area_name)
    validate_pincode(payload.pincode)
    validate_demand_scm(payload.demand_scm)
    validate_peso_file_type(files_by_label)

    incoming = payload.project_details or {}
    existing = db_obj.project_details or {}
    effective_asset_id = payload.asset_id if payload.asset_id is not None else db_obj.asset_id
    effective_geo_area_id = payload.geo_area_id if payload.geo_area_id is not None else db_obj.geo_area_id
    effective_contractor = payload.contractor_id if payload.contractor_id is not None else db_obj.contractor_id
    effective_tpi = payload.tpi_engineer_id if payload.tpi_engineer_id is not None else db_obj.tpi_engineer_id

    should_validate_contractor = "contractor_id" in payload.model_fields_set and effective_contractor is not None
    if should_validate_contractor:
        await validate_contractor_assignment_rules(
            db,
            geo_area_id=effective_geo_area_id,
            asset_id=effective_asset_id,
            contractor_id=effective_contractor,
        )

    should_validate_tpi = "tpi_engineer_id" in payload.model_fields_set and effective_tpi is not None
    if should_validate_tpi:
        await validate_tpi_assignment_rules(
            db,
            geo_area_id=effective_geo_area_id,
            asset_id=effective_asset_id,
            tpi_engineer_id=effective_tpi,
        )

    top_level_provisional = payload.provisional_extended_target_date
    effective_provisional = top_level_provisional if top_level_provisional is not None else extract_provisional_from_details(
        incoming if "provisional_extended_target_date" in incoming else existing
    )
    validate_extended_target_date(effective_provisional)

    if not payload.is_final_submit:
        return

    validate_remarks_for_submit(payload.remarks)

    if "DRS" not in (asset_name or "").upper():
        return

    effective_street = payload.street_address if payload.street_address is not None else (incoming.get("street_address") or existing.get("street_address") or db_obj.street_address)
    effective_city = payload.city if payload.city is not None else (incoming.get("city") or existing.get("city") or db_obj.city)
    effective_state = payload.state if payload.state is not None else (incoming.get("state") or existing.get("state") or db_obj.state)
    effective_pincode = payload.pincode if payload.pincode is not None else (incoming.get("pincode") or existing.get("pincode") or db_obj.pincode)
    effective_demand = payload.demand_scm if payload.demand_scm is not None else (incoming.get("demand_scm") or existing.get("demand_scm") or db_obj.demand_scm)
    effective_latitude = payload.planned_latitude if payload.planned_latitude is not None else (incoming.get("planned_latitude") or existing.get("planned_latitude"))
    effective_longitude = payload.planned_longitude if payload.planned_longitude is not None else (incoming.get("planned_longitude") or existing.get("planned_longitude"))
    effective_area = payload.area_name if payload.area_name is not None else db_obj.area_name
    effective_start_date = payload.start_date if payload.start_date is not None else db_obj.start_date
    effective_target_date = payload.target_date if payload.target_date is not None else db_obj.target_date

    required_fields = {
        "project_name": db_obj.project_name,
        "asset_id": db_obj.asset_id,
        "geo_area_id": db_obj.geo_area_id,
        "area_name": effective_area,
        "start_date": effective_start_date,
        "target_date": effective_target_date,
        "street_address": effective_street,
        "city": effective_city,
        "state": effective_state,
        "pincode": effective_pincode,
    }
    missing_required = _find_missing_required_fields(required_fields)
    if missing_required:
        logger.warning(
            "PROJECT_UPDATE_VALIDATION_FAIL | reason=missing_mandatory_fields project_id=%s missing=%s required_snapshot=%s",
            db_obj.id,
            missing_required,
            required_fields,
        )
        field_key = missing_required[0]
        field_label = _field_display_name(field_key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"field": field_key, "message": f"{field_label} is required."},
        )

    validate_pincode(str(effective_pincode) if effective_pincode is not None else None)
    if effective_demand is None:
        logger.warning(
            "PROJECT_UPDATE_VALIDATION_FAIL | reason=missing_demand_scm project_id=%s",
            db_obj.id,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"field": "demand_scm", "message": "DRS Capacity (SCMH) is required."},
        )
    validate_demand_scm(float(effective_demand) if effective_demand is not None else None)

    if effective_latitude is None or effective_longitude is None:
        logger.warning(
            "PROJECT_UPDATE_VALIDATION_FAIL | reason=missing_coordinates project_id=%s latitude=%s longitude=%s",
            db_obj.id,
            effective_latitude,
            effective_longitude,
        )
        coord_key = "planned_latitude" if effective_latitude is None else "planned_longitude"
        coord_label = _field_display_name(coord_key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"field": coord_key, "message": f"{coord_label} is required."},
        )

    if effective_contractor is None or effective_tpi is None:
        missing_vendor = "contractor_id" if effective_contractor is None else "tpi_engineer_id"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"field": missing_vendor, "message": f"{_field_display_name(missing_vendor)} is required."},
        )

    await validate_vendor_assignment_rules(
        db,
        geo_area_id=effective_geo_area_id,
        asset_id=effective_asset_id,
        contractor_id=effective_contractor,
        tpi_engineer_id=effective_tpi,
    )

    existing_drawings = count_existing_category_paths(db_obj, "drawings")
    new_drawings = count_category_files(files_by_label, "drawings")
    if existing_drawings + new_drawings <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload required project documents to proceed.",
        )
    if existing_drawings + new_drawings > 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload Drawings allows up to 3 files.",
        )

    existing_survey = count_existing_category_paths(db_obj, "survey_reports")
    new_survey = count_category_files(files_by_label, "survey_reports")
    if existing_survey + new_survey > 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload Survey Report allows up to 3 files.",
        )


def validate_create_peso_requirements(
    *,
    payload: schemas.ProjectCreate,
    files_by_label: dict[str, list[UploadFile]],
) -> None:
    effective_is_peso, effective_is_peso_available, effective_valid_upto = resolve_create_peso_state(payload)

    if not effective_is_peso:
        payload.is_peso_available = False
        payload.peso_valid_upto = None
        payload.project_details = apply_peso_to_details(
            payload.project_details,
            is_peso_applicable=False,
            is_peso_available=False,
            peso_valid_upto=None,
        )
        return

    if not effective_is_peso_available:
        payload.peso_valid_upto = None
        payload.project_details = apply_peso_to_details(
            payload.project_details,
            is_peso_applicable=True,
            is_peso_available=False,
            peso_valid_upto=None,
        )
        return

    today = date.today()

    if effective_valid_upto is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PESO valid up to date is required when PESO is available.",
        )

    if not has_peso_file(files_by_label):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PESO document is required when PESO is marked available.",
        )

    if effective_valid_upto < today and not has_peso_file(files_by_label):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PESO document has expired. Please upload a new PESO document along with an updated validity date.",
        )

    if payload.is_final_submit:
        if effective_valid_upto is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PESO valid up to date is required when PESO is applicable.",
            )
        if not has_peso_file(files_by_label):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PESO document is required for final submit when PESO is applicable.",
            )

    payload.project_details = apply_peso_to_details(
        payload.project_details,
        is_peso_applicable=effective_is_peso,
        is_peso_available=effective_is_peso_available,
        peso_valid_upto=effective_valid_upto,
    )


def validate_update_peso_requirements(
    *,
    db_obj: Project,
    payload: schemas.ProjectUpdate,
    files_by_label: dict[str, list[UploadFile]],
) -> None:
    effective_is_peso_applicable, effective_is_peso_available, effective_peso_valid_upto = resolve_update_peso_state(
        db_obj,
        payload,
    )

    if not effective_is_peso_applicable:
        if payload.is_peso_applicable is False:
            payload.is_peso_available = False
            payload.peso_valid_upto = None
        payload.project_details = apply_peso_to_details(
            payload.project_details,
            is_peso_applicable=False,
            is_peso_available=False,
            peso_valid_upto=None,
            clear_valid_upto_if_none=True,
        )
        return

    if not effective_is_peso_available:
        if payload.is_peso_available is False:
            payload.peso_valid_upto = None
        payload.project_details = apply_peso_to_details(
            payload.project_details,
            is_peso_applicable=True,
            is_peso_available=False,
            peso_valid_upto=None,
            clear_valid_upto_if_none=True,
        )
        return

    today = date.today()
    has_new_peso = has_peso_file(files_by_label)
    has_existing_peso = bool(db_obj.peso_doc_path)

    if effective_peso_valid_upto is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PESO valid up to date is required when PESO is available.",
        )

    if not has_existing_peso and not has_new_peso:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PESO document is required when PESO is marked available.",
        )

    if effective_peso_valid_upto < today:
        if not has_new_peso:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PESO document has expired. Please upload a new PESO document along with an updated validity date.",
            )
        if payload.peso_valid_upto is not None and payload.peso_valid_upto < today:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PESO valid up to date must be a future date when uploading a renewed PESO document.",
            )

    if payload.is_final_submit and not has_existing_peso and not has_new_peso:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PESO document is required when PESO is marked available.",
        )

    payload.project_details = apply_peso_to_details(
        payload.project_details,
        is_peso_applicable=effective_is_peso_applicable,
        is_peso_available=effective_is_peso_available,
        peso_valid_upto=effective_peso_valid_upto,
        clear_valid_upto_if_none=(payload.peso_valid_upto is None),
    )