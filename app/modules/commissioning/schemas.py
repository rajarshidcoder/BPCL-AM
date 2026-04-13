from __future__ import annotations
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing import Any, List, Optional, Union, Dict
from datetime import date
from app.modules.common.base_schemas import BaseOut, StatusInfo
from app.modules.comments.schemas import CommentOut
from app.modules.documents.schemas import DocumentOut


class CommissioningBase(BaseModel):
    activity_date: date
    hookup_date: Optional[date] = None

    # Checkbox / Boolean Fields
    is_hookup_steel_pipeline: bool = False
    is_ij_installed: bool = False
    is_valve_above_ground: bool = False
    is_tf_installed: bool = False
    is_safety_signage_board_installed: bool = False
    is_boundary_wall_fencing_complete: bool = False
    is_review_from_onm_done: bool = False

    # Selector: True = Stream A, False = Stream B
    active_stream: bool = True

    # --- STREAM A DETAILS ---
    lel_percent: Optional[float] = None
    inlet_pressure_bar: Optional[float] = None
    outlet_pressure_bar: Optional[float] = None
    pressure_safety_valve_bar: Optional[float] = None
    active_regulator_bar: Optional[float] = None
    monitor_regulator_bar: Optional[float] = None

    # --- STREAM B DETAILS ---
    stream_b_lel_percent: Optional[float] = None
    stream_b_inlet_pressure_bar: Optional[float] = None
    stream_b_outlet_pressure_bar: Optional[float] = None
    stream_b_psv_bar: Optional[float] = None
    stream_b_active_regulator_bar: Optional[float] = None
    stream_b_monitor_regulator_bar: Optional[float] = None

    # --- General Parameters ---
    methane_percent: Optional[float] = None
    oxygen_percent: Optional[float] = None

    # --- Meter Details ---
    meter_serial_number: Optional[str] = None
    initial_meter_reading: Optional[float] = None
    ocr_initial_meter_reading: Optional[float] = None

    # --- Media Keys (Files) ---
    # We use Dict[str, List[str]] to match your _extract_keys logic
    image_keys: Union[Dict[str, List[str]], List[Any], None] = {}
    meter_image_keys: Union[Dict[str, List[str]], List[Any], None] = {}
    report_keys: Union[Dict[str, List[str]], List[Any], None] = {}

    oem_vendor_radio: bool = False
    oem_vendor_name: Optional[str] = None
    is_peso_approved: Optional[bool] = None


class CommissioningUpdate(CommissioningBase):
    """Update payload for creating/editing commissioning records."""
    is_final_submit: bool = False
    remarks: Optional[str] = None

    @model_validator(mode="after")
    def validate_final_submission(self) -> "CommissioningUpdate":
        """
        Logic shifted from Service to Schema.
        If is_final_submit is True, we check all mandatory fields.
        """
        if not self.is_final_submit:
            return self

        # 1. Define mandatory fields for final submission
        mandatory_checks = {
            "lel_percent": "Stream A LEL (%)",
            "inlet_pressure_bar": "Stream A Inlet Pressure",
            "outlet_pressure_bar": "Stream A Outlet Pressure",
            "pressure_safety_valve_bar": "Stream A PSV",
            "active_regulator_bar": "Stream A Active Regulator",
            "monitor_regulator_bar": "Stream A Monitor Regulator",
            "stream_b_lel_percent": "Stream B LEL (%)",
            "stream_b_inlet_pressure_bar": "Stream B Inlet Pressure",
            "stream_b_outlet_pressure_bar": "Stream B Outlet Pressure",
            "stream_b_psv_bar": "Stream B PSV",
            "stream_b_active_regulator_bar": "Stream B Active Regulator",
            "stream_b_monitor_regulator_bar": "Stream B Monitor Regulator",
            "meter_serial_number": "Meter Serial Number",
            "initial_meter_reading": "Initial Meter Reading"
        }

        # 2. Loop and check for None or empty values
        for field, label in mandatory_checks.items():
            val = getattr(self, field)
            if val is None:
                raise ValueError(f"{label} is mandatory for final submission.")

            # Field validations
            if "inlet" in field and not (0 < val <= 49):
                raise HTTPException(status_code=400, detail=f"{label,field,val, (0 < val <= 49), not(0 < val <= 49)} should be between 0 to 49 BAR for safety reasons.")
            if "outlet" in field and not (0 < val <= 6):
                raise HTTPException(status_code=400, detail=f"{label,field,val, (0 < val <= 6), not(0 < val <= 6)} should be between 0 to 6 BAR for safety reasons.")
            if "lel_percent" in field and val != 100:
                raise HTTPException(status_code=400, detail=f"{label,field,val} should be 100%")

        # 3. Check OEM logic
        if self.oem_vendor_radio and not self.oem_vendor_name:
            raise HTTPException(status_code=400, detail="OEM Vendor Name is required when OEM Vendor is selected.")

        return self


class CommissioningOut(BaseOut, CommissioningBase):
    """API response schema with full relation hydration."""
    model_config = ConfigDict(from_attributes=True)

    site_id: int
    status: Optional[StatusInfo] = None
    last_remark: Optional[str] = None
    remarks: Optional[str] = None
    comments: Optional[List[CommentOut]] = []

    # Categorized document lists for the UI (hydrated in service)
    image_documents: List[DocumentOut] = {}  # Work photos
    meter_image_documents: List[DocumentOut] = {}  # Meter photos
    report_documents: List[DocumentOut] = {}  # Commissioning reports