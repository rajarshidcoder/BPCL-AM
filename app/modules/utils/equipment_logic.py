import logging
import uuid
from typing import Dict, Any, List, Optional
from datetime import date
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException
from sqlalchemy import select, func

from app.modules.activities.models import SiteActivity

logger = logging.getLogger(__name__)

def parse_chainage_value(value: Any) -> float:
    import re
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    val_str = str(value).strip().lower().replace("km", "").strip()
    val_str = re.sub(r"[^0-9.\-]", "", val_str)
    return float(val_str) if val_str else 0.0

async def get_status_id_by_name(db: AsyncSession, status_name: str) -> int:
    """Get status ID by status name (case-insensitive)."""
    from app.modules.status.models import Status
    result = await db.execute(
        select(Status.id).where(func.lower(Status.status_name) == status_name.lower())
    )
    status_id = result.scalar_one_or_none()
    if not status_id:
        raise HTTPException(404, f"Status '{status_name}' not found")
    return status_id

async def get_next_equipment_number(db: AsyncSession, activity_id: int, prefix: str) -> str:
    """Calculates the next available equipment number for a given prefix within a specific activity."""
    activity = await db.get(SiteActivity, activity_id)
    if not activity or not activity.activity_details:
        return f"{prefix}-0001"
    
    details = activity.activity_details
    equipments = list(details.get("equipments", []))
    
    max_num = 0
    for item in equipments:
        eq_num = item.get("equipment_no") or item.get("equipment_number")
        if eq_num and eq_num.startswith(f"{prefix}-"):
            try:
                num_part = int(eq_num.split("-")[1])
                if num_part > max_num:
                    max_num = num_part
            except (IndexError, ValueError):
                continue
    
    return f"{prefix}-{str(max_num + 1).zfill(4)}"

def generate_equipment_id(activity_id: int, list_index: int) -> int:
    """Generates a simple sequential index as equipment ID."""
    return list_index

async def process_create_equipment_details(
    db: AsyncSession, 
    activity_id: int,
    data: Dict[str, Any], 
    record_date: date
) -> Dict[str, Any]:
    """Processes the equipment request and structures the activity details payload."""
    
    # Normalize laying method
    raw_method = data.get("laying_methodology")
    laying_methodology = "open-trench" # Default
    if raw_method:
        raw_norm = str(raw_method).strip().lower()
        if raw_norm in ("open trench", "open-trench"):
            laying_methodology = "open-trench"
        elif raw_norm in ("trenchless", "trenchless (hdd / boring)"):
            laying_methodology = "trenchless"

    chainage_from = parse_chainage_value(data.get("chainage_from", 0))
    chainage_to = parse_chainage_value(data.get("chainage_to", 0))
    
    equipment_items = []
    if data.get("equipments"):
        index = 0
        for equipment_request in data.get("equipments", []):
            equipment_type = equipment_request.get("equipment_type")
            valve_type = equipment_request.get("valve_type")
            valve_chamber = equipment_request.get("valve_chamber", False)
            pipeline_diameter = equipment_request.get("pipeline_diameter")
            count = int(equipment_request.get("count", 0) or 0)

            # --- Server-side validations ---
            if not equipment_type:
                raise HTTPException(400, "Equipment type is mandatory.")
            
            eq_type_lower = str(equipment_type).strip().lower()
            
            if eq_type_lower in ("valves", "valve") and not valve_type:
                raise HTTPException(400, "Valve type is mandatory when equipment type is Valves.")
            
            if eq_type_lower == "pipeline" and not pipeline_diameter:
                raise HTTPException(400, "Pipeline diameter is mandatory when equipment type is Pipeline.")
            
            if count <= 0:
                raise HTTPException(400, "Number of equipments must be greater than zero.")

            for i in range(count):
                index += 1
                equipment_id = generate_equipment_id(activity_id, index)
                
                equipment_item = {
                    "id": equipment_id,
                    "record_date": str(record_date),
                    "equipment_type": equipment_type,
                    "equipment_no": None,
                    "remarks": None,
                    "status_id": None,
                    "location_coordinates": None
                }
                
                if valve_type:
                    equipment_item["valve_type"] = valve_type
                    equipment_item["valve_chamber"] = bool(valve_chamber)
                
                if pipeline_diameter:
                    equipment_item["pipeline_diameter"] = int(pipeline_diameter)
                    
                equipment_items.append(equipment_item)

                # Auto-create Valve Chamber item if valve_chamber is True
                if eq_type_lower in ("valves", "valve") and valve_chamber:
                    index += 1
                    chamber_id = generate_equipment_id(activity_id, index)
                    chamber_item = {
                        "id": chamber_id,
                        "record_date": str(record_date),
                        "equipment_type": "Valve Chamber",
                        "parent_valve_id": equipment_id,
                        "equipment_no": None,
                        "remarks": None,
                        "status_id": None,
                        "location_coordinates": None
                    }
                    if valve_type:
                        chamber_item["valve_type"] = valve_type
                    equipment_items.append(chamber_item)

    return {
        "laying_methodology": laying_methodology,
        "chainage_from": float(chainage_from) if chainage_from else 0.0,
        "chainage_to": float(chainage_to) if chainage_to else 0.0,
        "equipments": equipment_items,
        "mark_as_completed_by_supervisor": False,
        "mark_as_completed_by_tpi": False
    }

async def capture_equipment_coordinates(
    db: AsyncSession,
    activity: SiteActivity,
    equipment_id: str,
    location_coordinates: Dict[str, float],
    remarks: Optional[str] = None
) -> bool:
    """Updates coordinates for a specific equipment item. Returns True if updated."""
    details = activity.activity_details or {}
    equipments = details.get("equipments", [])
    
    equipment_found = False
    captured_valve_id = None  # Track if we captured a valve (for chamber inheritance)
    
    for equipment in equipments:
        if str(equipment.get("id")) == str(equipment_id):
            equipment_type = equipment.get("equipment_type", "")
            
            # Block direct coordinate capture for Valve Chamber
            if equipment_type.lower() == "valve chamber":
                raise HTTPException(
                    400, 
                    "Cannot directly capture coordinates for a Valve Chamber. Please capture coordinates for its parent Valve instead."
                )
                
            equipment_found = True
            
            if not equipment.get("equipment_no"):
                prefix_map = {
                    "joint": "JNT", "joints": "JNT",
                    "valve": "VAL", "valves": "VAL", 
                    "bend": "BND", "bends": "BND",
                    "tee": "TEE", "tees": "TEE",
                    "elbow": "ELB", "elbows": "ELB",
                    "reducer": "RED", "reducers": "RED",
                    "test lead point": "TLP",
                    "pipeline": "PLN",
                    "valve chamber": "VCH"
                }
                prefix = prefix_map.get(equipment_type.lower(), "EXT")
                equipment_number = await get_next_equipment_number(db, activity.id, prefix)
                equipment["equipment_no"] = equipment_number
            
            equipment["location_coordinates"] = location_coordinates
            
            if remarks:
                equipment["remarks"] = remarks
            
            captured_status_id = await get_status_id_by_name(db, "Captured")
            equipment["status_id"] = captured_status_id
            
            # If this is a valve, track its ID for chamber coordinate inheritance
            if equipment.get("equipment_type", "").lower() in ("valve", "valves"):
                captured_valve_id = equipment.get("id")
            
            break
    
    # Auto-copy coordinates to linked Valve Chamber
    if captured_valve_id is not None:
        captured_status_id = await get_status_id_by_name(db, "Captured")
        for equipment in equipments:
            if (equipment.get("equipment_type") == "Valve Chamber" 
                and equipment.get("parent_valve_id") == captured_valve_id):
                equipment["location_coordinates"] = location_coordinates
                equipment["status_id"] = captured_status_id
                if not equipment.get("equipment_no"):
                    equipment_number = await get_next_equipment_number(db, activity.id, "VCH")
                    equipment["equipment_no"] = equipment_number
                break
            
    if equipment_found:
        details["equipments"] = equipments
        activity.activity_details = details
        return True
    return False

async def update_equipment_batch_status(
    db: AsyncSession,
    activity: SiteActivity,
    equipment_ids: List[str],
    target_status_name: str,
    tpi_remarks: Optional[str] = None,
    clear_tpi_remarks: bool = False
) -> bool:
    """Updates status for a batch of equipment items. Returns True if any were updated."""
    target_status_id = await get_status_id_by_name(db, target_status_name)
    details = dict(activity.activity_details) if activity.activity_details else {}
    equipment_list = list(details.get("equipments", []))
        
    updated_any = False
    updated_valve_ids = set()
    
    for equipment in equipment_list:
        eid = str(equipment.get("id"))
        if eid in [str(x) for x in equipment_ids]:
            # For rework re-submission, we only update if currently 'Sent for rework'
            if target_status_name == "Rework submitted":
                sent_for_rework_status_id = await get_status_id_by_name(db, "Sent for rework")
                if equipment.get("status_id") == sent_for_rework_status_id:
                    equipment["status_id"] = target_status_id
                    if clear_tpi_remarks and "tpi_remarks" in equipment:
                        del equipment["tpi_remarks"]
                    updated_any = True
                    if equipment.get("equipment_type", "").lower() in ("valve", "valves"):
                        updated_valve_ids.add(eid)
            else:
                equipment["status_id"] = target_status_id
                if tpi_remarks:
                    equipment["tpi_remarks"] = tpi_remarks
                updated_any = True
                if equipment.get("equipment_type", "").lower() in ("valve", "valves"):
                    updated_valve_ids.add(eid)
                    
    # Auto-apply the same status/remarks to linked Valve Chambers
    if updated_valve_ids:
        for equipment in equipment_list:
            if (equipment.get("equipment_type") == "Valve Chamber" 
                and str(equipment.get("parent_valve_id")) in updated_valve_ids):
                equipment["status_id"] = target_status_id
                if target_status_name == "Rework submitted" and clear_tpi_remarks and "tpi_remarks" in equipment:
                    del equipment["tpi_remarks"]
                elif target_status_name != "Rework submitted" and tpi_remarks:
                    equipment["tpi_remarks"] = tpi_remarks
                
    if updated_any:
        details["equipments"] = equipment_list
            
        activity.activity_details = details
        
    return updated_any

def are_all_equipment_approved(activity: SiteActivity, approved_status_id: int) -> bool:
    """Checks if all equipment items in the activity have the approved status."""
    details = activity.activity_details or {}
    equipment_list = details.get("equipments", [])
        
    if not equipment_list:
        return False
        
    for equipment in equipment_list:
        if equipment.get("equipment_type") == "Valve Chamber":
            continue # Inherits from parent valve, skip independent check
        if equipment.get("status_id") != approved_status_id:
            return False
            
    return True

def are_all_equipment_captured(activity: SiteActivity, captured_status_id: int) -> bool:
    """Checks if all equipment items have been captured (have coordinates and status >= captured)."""
    details = activity.activity_details or {}
    equipment_list = details.get("equipments", [])
        
    if not equipment_list:
        return False
        
    for equipment in equipment_list:
        if equipment.get("equipment_type") == "Valve Chamber":
            continue # Inherits from parent valve, skip independent check
        if not equipment.get("location_coordinates"):
            return False
        if not equipment.get("status_id"):
            return False
            
    return True
