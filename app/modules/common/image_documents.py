"""
Generic image documents handler for ANY object with image attachments.

This module provides completely reusable, parameter-driven functions that work
with ANY object type (not specific to any module).

Can be used across all modules to:
- Resolve image URLs with configurable fallback strategies
- Populate image_documents field in any object
- Support custom serial/identifier field names

For equipment-specific helpers, see app/modules/equipments/image_documents.py
"""
import logging
from typing import Dict, Optional, List, Any

from app.modules.documents.schemas import DocumentOut

logger = logging.getLogger(__name__)


def resolve_image_urls(
    equipment_obj: Dict,
    activity_attachment_urls: Dict,
    equipment_type: str
) -> List[str]:
    """
    Resolve image URLs for an equipment object by checking multiple lookup strategies.
    
    Lookup Order:
    1. Direct lookup by image_key
    2. Direct lookup by calibration_document_key
    3. Fallback: Lookup by sub_equipment_id
    4. Fallback: Lookup by serial number
    5. Fallback: Return empty list if not found

    When both image_key and calibration_document_key are present and resolve,
    URLs from both are merged (deduplicated, preserving order).
    
    Args:
        equipment_obj: Equipment dict with image_key and serial fields
        activity_attachment_urls: Dict mapping blob keys to download URLs
        equipment_type: Type of equipment (meter, gds, regulator, gauge, filter)
    
    Returns:
        List of download URLs, or empty list if not found
    """

    logger.debug(f"resolve_image_urls: START for equipment_type={equipment_type}")
    if not equipment_obj:
        logger.warning(f"resolve_image_urls: equipment_obj is None or empty for equipment_type={equipment_type}")
        return []
    if not activity_attachment_urls:
        logger.warning(f"resolve_image_urls: activity_attachment_urls is None or empty for equipment_type={equipment_type}")
        return []

    # Strategy 1-2: direct lookup by explicit keys
    merged_urls: List[str] = []
    image_key = equipment_obj.get("image_key")
    calibration_document_key = equipment_obj.get("calibration_document_key")
    logger.debug(f"resolve_image_urls: image_key={image_key}, calibration_document_key={calibration_document_key}")
    for key_value in (image_key, calibration_document_key):
        logger.debug(f"resolve_image_urls: Checking key_value={key_value}")
        if key_value and key_value in activity_attachment_urls:
            urls = activity_attachment_urls.get(key_value) or []
            logger.debug(f"resolve_image_urls: Found URLs for key_value={key_value}: {urls}")
            if isinstance(urls, list):
                for url in urls:
                    if url not in merged_urls:
                        merged_urls.append(url)
    logger.debug(f"resolve_image_urls: merged_urls after explicit keys: {merged_urls}")

    if merged_urls:
        logger.info(
            "Resolved %s URLs by explicit key(s): image_key=%s calibration_document_key=%s",
            equipment_type,
            image_key,
            calibration_document_key,
        )
        return merged_urls

    # Strategy 3: Lookup by backend-generated sub_equipment_id.
    sub_equipment_id = equipment_obj.get("sub_equipment_id")
    logger.debug(f"resolve_image_urls: sub_equipment_id={sub_equipment_id}, available_keys={list(activity_attachment_urls.keys())}")
    if sub_equipment_id is not None:
        id_key = str(sub_equipment_id)
        logger.debug(f"resolve_image_urls: Checking sub_equipment_id key={id_key}")
        if id_key in activity_attachment_urls:
            logger.info(
                "Resolved %s URLs by sub_equipment_id: %s",
                equipment_type,
                id_key,
            )
            return activity_attachment_urls[id_key]

    # Strategy 4: Lookup by serial number.
    serial_field_map = {
        "meter": ("meter_serial_number", "meter_serial"),
        "gds": ("gds_serial_number", "gds_serial"),
        "regulator": ("regulator_serial_number", "regulator_serial"),
        "gauge": ("gauge_serial_number", "gauge_serial"),
        "filter": ("filter_serial_number", "filter_serial"),
    }

    serial_fields = serial_field_map.get(equipment_type, ())
    logger.debug(f"resolve_image_urls: serial_fields for {equipment_type}: {serial_fields}")
    for serial_field in serial_fields:
        serial_number = equipment_obj.get(serial_field)
        logger.debug(f"resolve_image_urls: Checking serial_field={serial_field}, serial_number={serial_number}")
        if serial_number and serial_number in activity_attachment_urls:
            logger.info(
                "Resolved %s URLs by serial number: %s",
                equipment_type,
                serial_number,
            )
            return activity_attachment_urls[serial_number]

    # Not found
    logger.warning(
        "No URLs found for %s (image_key=%s, calibration_document_key=%s, sub_equipment_id=%s, serial_fields=%s)",
        equipment_type,
        image_key,
        calibration_document_key,
        sub_equipment_id,
        serial_fields,
    )
    return []


def populate_object_documents(
    obj: Dict,
    obj_type: str,
    activity_attachment_urls: Dict,
    documents_by_id: Dict[int, DocumentOut],
    serial_field: Optional[str] = None,
    document_field: str = "image_documents",
    key_type: str = "both"
) -> None:
    """
    Populate image_documents (or any document field) in any object from loaded documents.

    Args:
        obj: Object dict (equipment, machinery, asset, etc.)
        obj_type: Type/name of object (for logging)
        activity_attachment_urls: Dict mapping blob keys to lists of URLs
        documents_by_id: Dict mapping document_id -> DocumentOut object
        serial_field: Optional field name for fallback lookup (e.g., "meter_serial_number")
        document_field: The key to write results into (e.g., "image_documents" or "calibration_documents")
        key_type: "image", "calibration", or "both" - controls which explicit keys and suffixed
                  sub_equipment_id keys are checked
    """
    logger.info(
        f"populate_object_documents START | obj_type={obj_type} | document_field={document_field} | key_type={key_type} | "
        f"obj_exists={bool(obj)} | urls_dict_size={len(activity_attachment_urls) if activity_attachment_urls else 0} | "
        f"docs_dict_size={len(documents_by_id) if documents_by_id else 0}"
    )

    if not obj:
        logger.warning(f"Object is None/empty for {obj_type}, returning")
        return

    # Initialize target document field as empty list
    obj[document_field] = []
    logger.debug(f"{obj_type}: Initialized {document_field} to []")

    if not activity_attachment_urls:
        logger.warning(
            f"{obj_type}: activity_attachment_urls is None or empty, cannot populate documents"
        )
        return

    if not documents_by_id:
        logger.warning(f"{obj_type}: documents_by_id is empty, cannot populate documents")
        return

    logger.debug(
        f"{obj_type} | image_key={obj.get('image_key')} | "
        f"serial_field={serial_field} | serial_value={obj.get(serial_field) if serial_field else 'N/A'} | "
        f"available_url_keys={list(activity_attachment_urls.keys())}"
    )

    urls_to_lookup: Optional[List[str]] = None
    merged_urls: List[str] = []

    # Strategy 1: explicit keys filtered by key_type
    explicit_key_map = []
    if key_type in ("image", "both"):
        explicit_key_map.append(("image_key", obj.get("image_key")))
    if key_type in ("calibration", "both"):
        explicit_key_map.append(("calibration_document_key", obj.get("calibration_document_key")))

    for key_name, key_value in explicit_key_map:
        if key_value and key_value in activity_attachment_urls:
            candidate_urls = activity_attachment_urls.get(key_value) or []
            if isinstance(candidate_urls, list):
                for url in candidate_urls:
                    if url not in merged_urls:
                        merged_urls.append(url)
            logger.info("%s: Found URLs by %s '%s': %s", obj_type, key_name, key_value, candidate_urls)
        elif key_value:
            logger.debug("%s: %s '%s' NOT found in urls dict", obj_type, key_name, key_value)

    if merged_urls:
        urls_to_lookup = merged_urls

    # Strategy 2: sub_equipment_id with suffix matching key_type
    if not urls_to_lookup:
        sub_equipment_id = obj.get("sub_equipment_id")
        if sub_equipment_id is not None:
            id_str = str(sub_equipment_id)
            suffixed_keys = []
            if key_type in ("image", "both"):
                suffixed_keys.append(f"{id_str}_image")
            if key_type in ("calibration", "both"):
                suffixed_keys.append(f"{id_str}_calibration")

            for suffixed_key in suffixed_keys:
                if suffixed_key in activity_attachment_urls:
                    candidate_urls = activity_attachment_urls[suffixed_key] or []
                    if isinstance(candidate_urls, list):
                        for url in candidate_urls:
                            if url not in merged_urls:
                                merged_urls.append(url)
                    logger.info("%s: Found URLs by suffixed key '%s': %s", obj_type, suffixed_key, candidate_urls)

            if merged_urls:
                urls_to_lookup = merged_urls
            else:
                # Plain id fallback (only for images, as calibrations didn't use this format previously)
                if key_type in ("image", "both") and id_str in activity_attachment_urls:
                    urls_to_lookup = activity_attachment_urls[id_str]
                    logger.info("%s: Found URLs by plain sub_equipment_id '%s'", obj_type, id_str)

    # Strategy 3: serial field fallback
    if not urls_to_lookup and serial_field:
        serial_value = obj.get(serial_field)
        if serial_value and serial_value in activity_attachment_urls:
            urls_to_lookup = activity_attachment_urls[serial_value]
            logger.info(f"{obj_type}: Found URLs by {serial_field} '{serial_value}': {urls_to_lookup}")
        else:
            logger.debug(f"{obj_type}: {serial_field} '{serial_value}' NOT found in urls dict")

    if not urls_to_lookup:
        logger.warning(
            f"{obj_type}: Could not find URLs for key_type='{key_type}'. "
            f"Available keys: {list(activity_attachment_urls.keys())}"
        )
        return

    if not isinstance(urls_to_lookup, list):
        logger.error(f"{obj_type}: urls_to_lookup is not a list: {type(urls_to_lookup)} = {urls_to_lookup}")
        return

    logger.info(f"{obj_type}: Processing {len(urls_to_lookup)} URLs, doc_id map size: {len(documents_by_id)}")

    doc_list = []
    for url in urls_to_lookup:
        try:
            if "/api/documents/download/" in url:
                doc_id = int(url.split("/api/documents/download/")[-1])
                if doc_id in documents_by_id:
                    doc_list.append(documents_by_id[doc_id])
                    logger.debug(f"{obj_type}: Added document {doc_id} to {document_field}")
                else:
                    logger.warning(f"{obj_type}: Document ID {doc_id} not found in documents_by_id")
            else:
                logger.warning(f"{obj_type}: Could not parse document ID from URL: {url}")
        except (ValueError, IndexError) as e:
            logger.error(f"{obj_type}: Error extracting doc_id from {url}: {e}")

    obj[document_field] = doc_list
    logger.info(
        f"populate_object_documents END | {obj_type} | "
        f"populated {document_field} with {len(doc_list)} documents"
    )
