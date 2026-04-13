from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.core.database import get_db
from app.modules.users.models import User
from app.modules.auth.service import get_current_active_user
from app.core.upload import validate_file
import logging
from app.modules.geoarea.models import ISUAreaMapping, GeographicalArea

from . import schemas
from .service import pincode_service
 
router = APIRouter()
logger = logging.getLogger(__name__)
 
# 1. The API for the Frontend (Contractors/Engineers)
@router.get("/pincode/{pincode}", response_model=schemas.PincodeOut)
async def get_city_state(
    pincode: str,
    geo_area_id: int | None = Query(None, description="Geographical Area ID to validate the pincode against"),
    ga_area_code: str | None = Query(None, description="GA Area Code to validate the pincode against"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """Returns City and State for the given pincode, validated against the specified geographical area."""

    if geo_area_id is None and not ga_area_code:
        raise HTTPException(
            status_code=400,
            detail="Either geo_area_id or ga_area_code is required."
        )

    resolved_geo_area_code: str | None = ga_area_code.strip() if ga_area_code else None

    if geo_area_id is not None:
        geo_area = await db.get(GeographicalArea, geo_area_id)
        if not geo_area or getattr(geo_area, "is_deleted", 0):
            raise HTTPException(
                status_code=404,
                detail=f"Geographical area ID {geo_area_id} not found."
            )

        geo_area_code_from_id = str(geo_area.ga_area_code).strip()
        if resolved_geo_area_code and resolved_geo_area_code != geo_area_code_from_id:
            raise HTTPException(
                status_code=400,
                detail="geo_area_id and ga_area_code refer to different geographical areas."
            )
        resolved_geo_area_code = geo_area_code_from_id

    # Match directly on ga_area_code + pincode in ISUAreaMapping.
    # A geo area can have multiple pincodes; we just need one that matches both.
    data = await db.scalar(
        select(ISUAreaMapping).where(
            func.trim(ISUAreaMapping.ga_area_code) == resolved_geo_area_code,
            func.trim(ISUAreaMapping.pincode) == pincode.strip(),
        )
    )

    if not data:
        # Check if the pincode exists at all (to give a better error message)
        any_pin = await db.scalar(
            select(ISUAreaMapping).where(func.trim(ISUAreaMapping.pincode) == pincode.strip())
        )
        if not any_pin:
            raise HTTPException(status_code=404, detail=f"This Pincode is Not available in the master table. Please enter a valid pincode.")
        raise HTTPException(
            status_code=400,
            detail=f"Pincode '{pincode}' is not available in the geographical area of this GA. Please enter a valid pincode."
        )

    return schemas.PincodeOut(
        id=data.id,
        pincode=data.pincode,
        city=data.city,
        state=data.state_name,
    )

# Debug endpoint to check ISU Area Mapping data
@router.get("/pincode/debug/count")
async def check_isu_data(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """Check how many records exist in ISU Area Mapping table."""
    count_query = select(func.count(ISUAreaMapping.id))
    count_result = await db.execute(count_query)
    total_count = count_result.scalar()
    
    # Get a sample of pincodes
    sample_query = select(ISUAreaMapping).limit(5)
    sample_result = await db.execute(sample_query)
    samples = sample_result.scalars().all()
    
    sample_data = [
        {
            "pincode": s.pincode,
            "city": s.city,
            "state": s.state_name,
            "area_name": s.area_name
        }
        for s in samples
    ]
    
    return {
        "total_records": total_count,
        "sample_pincodes": sample_data,
        "message": "Check if your pincode exists in the samples or import data first"
    }
 
# 2. The API for YOU (Admin) to upload the Master Data
@router.post("/pincode/import")
async def import_pincode_csv(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """
    Upload a CSV file with headers: Pincode, City, State
    """
    # Security: Only Admins should update Master Data
    if current_user.role != "ADMIN": 
        raise HTTPException(403, "Only Admins can import Master Data")

    # Validate file type - expecting CSV
    validate_file(file, allowed_types=["text/csv", "application/vnd.ms-excel"])
 
    count = await pincode_service.bulk_import_from_csv(db, file)
    return {"message": f"Successfully imported {count} records."}