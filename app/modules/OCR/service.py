from paddleocr import PaddleOCR
from PIL import Image
import numpy as np
from time import time
import re
import threading
from math import hypot
from typing import Tuple, Optional, Dict, Any, List
from .schemas import OCRResponse #, TextDetection


# Global variable to hold OCR instance
_ocr_instance = None
_ocr_lock = threading.Lock()


def get_ocr_instance():
    """
    Lazy initialization of PaddleOCR instance (Singleton pattern).
    Thread-safe: uses a lock so concurrent requests cannot trigger
    simultaneous PaddleOCR construction, which causes SIGSEGV.
    Uses pre-downloaded local models - no internet required.
    """
    global _ocr_instance
    if _ocr_instance is None:
        with _ocr_lock:
            # Double-checked locking: re-test after acquiring lock
            if _ocr_instance is None:
                import os
                models_base = os.getenv('PADDLE_MODELS_DIR', '/app/paddle_models')
                _ocr_instance = PaddleOCR(
                    use_angle_cls=True,
                    lang='en',
                    use_gpu=False,
                    show_log=False,
                    det_model_dir=f'{models_base}/en_PP-OCRv3_det_infer',
                    rec_model_dir=f'{models_base}/en_PP-OCRv4_rec_infer',
                    cls_model_dir=f'{models_base}/ch_ppocr_mobile_v2.0_cls_infer'
                )
    return _ocr_instance


def bbox_center(bbox):
    """Return center (x, y) of a bbox"""
    xs = [p[0] for p in bbox]
    ys = [p[1] for p in bbox]
    return (sum(xs) / 4, sum(ys) / 4)

def extract_serial_number(ocr_result):
    detections = ocr_result.get("detections", [])

    # Step 1: Locate S/N
    sn_boxes = [
        d for d in detections
        if d["text"].strip().upper() in {"S/N", "SN", "SERIAL", "SERIALNO"}
    ]

    # Step 2: Collect numeric candidates
    numeric_candidates = [
        d for d in detections
        if re.fullmatch(r"\d{5,}", d["text"])  # 5+ digit numbers
    ]

    # Step 3: If S/N exists, use proximity
    if sn_boxes:
        sn_center = bbox_center(sn_boxes[0]["bbox"])

        ranked = []
        for d in numeric_candidates:
            num_center = bbox_center(d["bbox"])
            distance = hypot(
                sn_center[0] - num_center[0],
                sn_center[1] - num_center[1]
            )
            ranked.append((distance, d))

        ranked.sort(key=lambda x: (x[0], -x[1]["confidence"]))
        return ranked[0][1]["text"] if ranked else None

    # Step 4: Fallback – highest confidence numeric value
    if numeric_candidates:
        numeric_candidates.sort(key=lambda d: (-d["confidence"], -len(d["text"])))
        return numeric_candidates[0]["text"]

    return None


def checker(text: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Extract serial number or meter reading from text
    
    Args:
        text: Text to analyze
    
    Returns:
        Tuple of (extracted_value, field_type) where field_type is 'serial number' or 'meter reading'
    """
    serial_patterns = [
        r'S/N\s*[:\s]*(\d+/\d+)',           # S/N 77152947/2023
        r'(\d{8}/\d{4})',                    # 77152947/2023
    ]

    # Check for serial number first
    for pattern in serial_patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return (match.group(1)).split('/')[0], 'serial number'
    
    # Check for meter reading patterns
    # Use word boundaries \b to ensure we only match standalone numbers
    
    # Pattern 1: Separated decimal "1234 5" -> convert to "1234.5"
    # Must not be preceded or followed by letters
    match = re.search(r'(?<![A-Za-z])(\d{4,7})\s+(\d{1})(?![A-Za-z0-9])', text)
    if match:
        meter_reading = f"{match.group(1)}.{match.group(2)}"
        return meter_reading, 'meter reading'
    
    # Pattern 2: Already has decimal "1234.5" -> keep as is
    match = re.search(r'(?<![A-Za-z])(\d{4,7}\.\d{1,2})(?![A-Za-z])', text)
    if match:
        return match.group(1), 'meter reading'
    
    # Pattern 3: Continuous digits "12345" -> convert to "1234.5"
    # Must not be preceded or followed by letters or other digits
    match = re.search(r'(?<![A-Za-z0-9])(\d{5,8})(?![A-Za-z0-9])', text)
    if match:
        reading = match.group(1)
        # Insert decimal point before the last digit
        meter_reading = f"{reading[:-1]}.{reading[-1]}"
        return meter_reading, 'meter reading'
    
    return None, None


def process_image_ocr(image: Image.Image) -> Dict[str, Any]:
    """
    Process OCR on a PIL Image and return results
    
    Args:
        image: PIL Image object
    
    Returns:
        Dictionary with OCR results including time_taken, serial_number, meter_reading, and detections
    """
    # Convert to grayscale for faster processing
    image = image.convert('L')
    
    # Convert PIL Image to numpy array
    img_array = np.array(image)
    
    # Perform OCR with lazy-loaded instance
    start_time = time()
    ocr = get_ocr_instance()
    result = ocr.ocr(img_array, cls=True)
    end_time = time()
    
    time_taken = end_time - start_time
    
    # Process results
    if result is None or len(result) == 0 or result[0] is None:
        return {
            "success": True,
            # "message": "No text detected in image",
            "time_taken": round(time_taken, 5),
            "serial_number": None,
            "meter_reading": None,
            # "detections": []
        }
    
    # Format the results
    detections = []
    serial_number = None
    meter_reading = None
    
    for line in result[0]:
        if line:
            bbox = line[0]
            text_info = line[1]
            detected_text = text_info[0]
            
            # Check if this text contains serial number or meter reading
            extracted_value, field_type = checker(detected_text)
            if extracted_value:
                if field_type == 'serial number':
                    serial_number = extracted_value
                elif field_type == 'meter reading':
                    meter_reading = extracted_value
            
            detections.append({
                "text": detected_text,
                "confidence": float(text_info[1]),
                "bbox": bbox
            })

    if not serial_number:
        serial_number = extract_serial_number({"detections": detections})
    
    return {
        "success": True,
        # "message": f"Detected {len(detections)} text region(s)",
        "time_taken": round(time_taken, 5),
        "serial_number": serial_number,
        "meter_reading": meter_reading,
        #    "detections": detections
    }
