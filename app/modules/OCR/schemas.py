from pydantic import BaseModel
from typing import List, Optional, Dict, Any


# class RemoteOCRRequest(BaseModel):
#     """Request model for remote OCR processing"""
#     auth_key: str
#     path: str


# class TextDetection(BaseModel):
#     """Model for individual text detection"""
#     text: str
#     confidence: float


class OCRResponse(BaseModel):
    """Response model for OCR results"""
    success: bool
    # message: str
    time_taken: float
    serial_number: Optional[str] = None
    meter_reading: Optional[str] = None
    # detections: List[TextDetection] = []
