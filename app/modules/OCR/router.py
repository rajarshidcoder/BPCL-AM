from fastapi import APIRouter, File, UploadFile, HTTPException, Depends
from fastapi.responses import JSONResponse
from PIL import Image
import io
from .service import process_image_ocr
from .schemas import OCRResponse
from app.core.enums import OCRPermissions
from app.modules.auth.service import require_permission, get_current_active_user
from app.modules.users.models import User
from app.core.upload import validate_file


router = APIRouter()

# Authentication and authorization
is_authenticated = get_current_active_user
can_process_ocr = require_permission(OCRPermissions.PROCESS_IMAGE)


@router.post("/", response_model=OCRResponse)
async def perform_ocr(
    file: UploadFile = File(...),
    current_user: User = Depends(can_process_ocr)
) -> JSONResponse:
    """
    Perform OCR on uploaded image file
    
    **Requires**: SUPERVISOR role
    
    Args:
        file: Image file (JPEG, PNG, etc.)
    
    Returns:
        JSON response with detected text and bounding boxes
    """
    try:
        # Validate file type using centralized utility
        validate_file(file, allowed_types=["image/jpeg", "image/png", "image/bmp", "image/tiff"])
        
        # Read image file
        contents = await file.read()
        image = Image.open(io.BytesIO(contents))
        
        # Process with OCR using helper function
        ocr_result = process_image_ocr(image)
        
        return JSONResponse(content=ocr_result)
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Error processing image: {str(e)}"
        )
