"""
Equipment-specific image documents handler.

This module provides equipment-type-specific wrappers around the generic
image documents functions from app.modules.common.image_documents.

It handles equipment-specific serial field mappings and bulk operations
for the standard equipment types (meter, gds, regulator, gauge, filter).
"""
import logging
from typing import Dict, Optional, List

from app.modules.documents.schemas import DocumentOut
from app.modules.common.image_documents import (
    resolve_image_urls,
    populate_object_documents,
)

logger = logging.getLogger(__name__)

# Standard equipment serial field mappings
EQUIPMENT_SERIAL_FIELDS = {
    "meter": "meter_serial_number",
    "gds": "gds_serial_number",
    "regulator": "regulator_serial_number",
    "gauge": "gauge_serial_number",
    "filter": "filter_serial_number",
}


def populate_equipment_documents(
    equipment_obj: Dict,
    equipment_type: str,
    activity_attachment_urls: Dict,
    documents_by_id: Dict[int, DocumentOut],
    serial_field_map: Optional[Dict[str, str]] = None,
    document_field: str = "image_documents",
    key_type: str = "both"
) -> None:
    """
    Equipment-specific wrapper to populate image_documents or calibration_documents.
    """
    if serial_field_map is None:
        serial_field_map = EQUIPMENT_SERIAL_FIELDS

    serial_field = serial_field_map.get(equipment_type)

    populate_object_documents(
        equipment_obj,
        equipment_type,
        activity_attachment_urls,
        documents_by_id,
        serial_field=serial_field,
        document_field=document_field,
        key_type=key_type,
    )



def popul_multiple_equipment_documents(
    equipment_data: Dict,
    activity_attachment_urls: Dict,
    documents_by_id: Dict[int, DocumentOut],
    equipment_types: Optional[List[str]] = None,
    serial_field_map: Optional[Dict[str, str]] = None
) -> None:
    """
    Bulk populate image_documents for multiple equipment objects in a structure.
    
    Commonly used with const_sub_equip, stream_a, stream_b structures.
    
    Args:
        equipment_data: Dict with nested structure (const_sub_equip, stream_a, stream_b)
        activity_attachment_urls: Dict mapping blob keys to lists of URLs
        documents_by_id: Dict mapping document_id -> DocumentOut object
        equipment_types: List of equipment types to process. 
                        Defaults to ["meter", "gds", "regulator", "gauge", "filter"]
        serial_field_map: Optional custom serial field mapping
    
    Example:
        >>> activity_data = {
        ...   "const_sub_equip": {
        ...     "meter": {"meter_serial": "MTR-001"},
        ...     "gds": {"gds_serial": "GDS-123"}
        ...   }
        ... }
        >>> popul_multiple_equipment_documents(
        ...     activity_data, urls, docs, equipment_types=["meter", "gds"]
        ... )
    """
    if not equipment_types:
        equipment_types = ["meter", "gds", "regulator", "gauge", "filter"]
    
    if serial_field_map is None:
        serial_field_map = EQUIPMENT_SERIAL_FIELDS
    
    logger.info(
        f"popul_multiple_equipment_documents: Processing {len(equipment_types)} equipment types"
    )
    
    # Process each section (const_sub_equip, stream_a, stream_b)
    sections = ["const_sub_equip", "stream_a", "stream_b"]
    
    for section in sections:
        if section in equipment_data and equipment_data[section]:
            logger.debug(f"  Processing section: {section}")
            section_data = equipment_data[section]
            for equip_type in equipment_types:
                plural_key = equip_type + "s"
                # Handle list-based sections (stream_a, stream_b)
                if plural_key in section_data and section_data[plural_key]:
                    for equip_obj in section_data[plural_key]:
                        populate_equipment_documents(
                            equip_obj,
                            equip_type,
                            activity_attachment_urls,
                            documents_by_id,
                            serial_field_map=serial_field_map
                        )
                # Handle dict-based section (const_sub_equip)
                elif equip_type in section_data and section_data[equip_type]:
                    populate_equipment_documents(
                        section_data[equip_type],
                        equip_type,
                        activity_attachment_urls,
                        documents_by_id,
                        serial_field_map=serial_field_map
                    )
