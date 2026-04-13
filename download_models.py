#!/usr/bin/env python3
"""
Download PaddleOCR models for offline use
Run during Docker build to bundle models in the image
"""
import os
import tarfile
import urllib.request
from pathlib import Path

MODELS = {
    'det': {
        'url': 'https://paddleocr.bj.bcebos.com/PP-OCRv3/english/en_PP-OCRv3_det_infer.tar',
        'extract_dir': 'en_PP-OCRv3_det_infer'
    },
    'rec': {
        'url': 'https://paddleocr.bj.bcebos.com/PP-OCRv4/english/en_PP-OCRv4_rec_infer.tar',
        'extract_dir': 'en_PP-OCRv4_rec_infer'
    },
    'cls': {
        'url': 'https://paddleocr.bj.bcebos.com/dygraph_v2.0/ch/ch_ppocr_mobile_v2.0_cls_infer.tar',
        'extract_dir': 'ch_ppocr_mobile_v2.0_cls_infer'
    }
}

def download_and_extract(url, extract_dir, models_base):
    """Download and extract model"""
    filename = url.split('/')[-1]
    filepath = models_base / filename
    
    print(f"Downloading {filename}...")
    urllib.request.urlretrieve(url, filepath)
    
    print(f"Extracting {filename}...")
    with tarfile.open(filepath, 'r') as tar:
        tar.extractall(path=models_base)
    
    filepath.unlink()  # Remove tar file
    print(f"Completed: {extract_dir}")

def main():
    models_base = Path('/app/paddle_models')
    models_base.mkdir(exist_ok=True)
    
    for model_type, config in MODELS.items():
        download_and_extract(
            config['url'],
            config['extract_dir'],
            models_base
        )
    
    print("\nAll models downloaded successfully!")
    print(f"Location: {models_base}")

if __name__ == "__main__":
    main()
