import asyncio
import os
import re
import time
import io
import logging
import tempfile
from typing import List, Optional

from fastapi import UploadFile, HTTPException, status

from moviepy import VideoFileClip
from azure.storage.blob.aio import BlobServiceClient
from azure.storage.blob import ContentSettings

from app.core.config import settings
from PIL import Image


logger = logging.getLogger(__name__)

INVALID_FILE_FORMAT_MESSAGE = "Enter Supported formats only"
FILE_SIZE_EXCEEDED_MESSAGE = "File size must not exceed 2 MB."

def validate_file(file: UploadFile, allowed_types: Optional[List[str]] = None, max_size: Optional[int] = None) -> None:
    """
    Validates an uploaded file's type and size.
    
    Args:
        file: The UploadFile object to validate.
        allowed_types: List of allowed MIME types. If None, uses globally configured types.
        max_size: Maximum allowed file size in bytes. If None, uses globally configured size.
        
    Raises:
        HTTPException: If validation fails.
    """
    
    # 1. Determine Allowed Types
    if allowed_types is None:
        # Clean up the string from config (remove newlines, spaces)
        raw_types = settings.ALLOWED_UPLOAD_MIME_TYPES.replace('\n', '').replace(' ', '')
        allowed_types = [t.strip() for t in raw_types.split(',') if t.strip()]

    # 2. Validate MIME Type
    if file.content_type not in allowed_types:
        logger.warning(f"File validation failed: Invalid type {file.content_type} for file {file.filename}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_FILE_FORMAT_MESSAGE
        )

    # 3. Determine Max Size
    limit = max_size or settings.MAX_UPLOAD_SIZE_BYTES

    # 4. Validate File Size
    # We check the actual size by seeking to the end of the spooled file
    try:
        file.file.seek(0, 2)
        size = file.file.tell()
        file.file.seek(0) # Reset cursor
        
        if size > limit:
            logger.warning(f"File validation failed: File {file.filename} is too large ({size} bytes). Limit: {limit} bytes.")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=FILE_SIZE_EXCEEDED_MESSAGE
            )
    except Exception as e:
        logger.error(f"Error checking file size for {file.filename}: {str(e)}")
        # If we can't check size, we might fail open or closed. Failing closed is safer for security.
        if isinstance(e, HTTPException):
            raise e
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not validate file size."
        )


def compress_file(file: UploadFile) -> None:
    """
    Compresses a file if it is an image or video.
    - Images: Compressed to max 100 KB
    - Videos: Compressed to max 1 MB
    
    Args:
        file: The UploadFile object to compress (modified in-place).
    """
    if not file.content_type:
        logger.warning(f"File {file.filename} has no content_type, skipping compression")
        return
    
    content_type = file.content_type.lower()
    
    # Image compression
    if content_type.startswith("image/"):
        _compress_image(file)
    
    # Video compression
    elif content_type.startswith("video/"):
        _compress_video(file)
    
    else:
        # Skip compression for other file types (PDF, Excel, etc.)
        logger.debug(f"Skipping compression for file type: {content_type}")


def _compress_image(file: UploadFile) -> None:
    """
    Compresses an image to a maximum of 100 KB.
    Uses iterative quality reduction to achieve target size.
    
    Args:
        file: The UploadFile object containing the image.
    """
    TARGET_SIZE_KB = 100
    TARGET_SIZE_BYTES = TARGET_SIZE_KB * 1024
    
    try:
        # Read original file
        file.file.seek(0)
        original_data = file.file.read()
        original_size = len(original_data)
        
        logger.info(f"Compressing image {file.filename}: {original_size / 1024:.2f} KB")
        
        # If already under target, no compression needed
        if original_size <= TARGET_SIZE_BYTES:
            logger.info(f"Image {file.filename} already under {TARGET_SIZE_KB} KB, skipping compression")
            file.file.seek(0)
            return
        
        # Open image with PIL
        img = Image.open(io.BytesIO(original_data))
        
        # Convert RGBA to RGB if necessary (for JPEG)
        if img.mode in ("RGBA", "LA", "P"):
            background = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            background.paste(img, mask=img.split()[-1] if img.mode in ("RGBA", "LA") else None)
            img = background
        
        # Determine output format
        output_format = "JPEG"
        if file.content_type == "image/png":
            output_format = "PNG"
        elif file.content_type == "image/webp":
            output_format = "WEBP"
        
        # Iteratively reduce quality until under target size
        quality = 95
        compressed_data = None
        
        while quality >= 10:
            buffer = io.BytesIO()
            
            if output_format == "PNG":
                # PNG uses optimize and compress_level instead of quality
                img.save(buffer, format=output_format, optimize=True, compress_level=9)
            else:
                # JPEG and WEBP use quality parameter
                img.save(buffer, format=output_format, quality=quality, optimize=True)
            
            compressed_data = buffer.getvalue()
            compressed_size = len(compressed_data)
            
            logger.debug(f"Quality {quality}: {compressed_size / 1024:.2f} KB")
            
            if compressed_size <= TARGET_SIZE_BYTES:
                break
            
            # Reduce quality for next iteration
            quality -= 5
        
        # If still too large after minimum quality, resize image
        if len(compressed_data) > TARGET_SIZE_BYTES:
            logger.info(f"Image still too large at minimum quality, resizing")
            scale_factor = 0.9
            
            while len(compressed_data) > TARGET_SIZE_BYTES and scale_factor >= 0.3:
                new_size = (int(img.width * scale_factor), int(img.height * scale_factor))
                resized_img = img.resize(new_size, Image.Resampling.LANCZOS)
                
                buffer = io.BytesIO()
                if output_format == "PNG":
                    resized_img.save(buffer, format=output_format, optimize=True, compress_level=9)
                else:
                    resized_img.save(buffer, format=output_format, quality=85, optimize=True)
                
                compressed_data = buffer.getvalue()
                logger.debug(f"Resize factor {scale_factor:.2f}: {len(compressed_data) / 1024:.2f} KB")
                
                scale_factor -= 0.1
        
        final_size = len(compressed_data)
        logger.info(f"Image compressed: {original_size / 1024:.2f} KB -> {final_size / 1024:.2f} KB (quality={quality})")
        
        # Replace file content with compressed data
        file.file = io.BytesIO(compressed_data)
        file.file.seek(0)
        
    except Exception as e:
        logger.error(f"Error compressing image {file.filename}: {str(e)}", exc_info=True)
        # Reset to original on error
        file.file = io.BytesIO(original_data)
        file.file.seek(0)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Image compression failed: {str(e)}"
        )


def _compress_video(file: UploadFile) -> None:
    """
    Compresses a video to a maximum of 1 MB.
    Uses adaptive bitrate calculation based on video duration.
    
    Args:
        file: The UploadFile object containing the video.
    """
    TARGET_SIZE_MB = 1
    TARGET_SIZE_BYTES = TARGET_SIZE_MB * 1024 * 1024
    
    temp_input = None
    temp_output = None
    
    try:
        # Read original file
        file.file.seek(0)
        original_data = file.file.read()
        original_size = len(original_data)
        
        logger.info(f"Compressing video {file.filename}: {original_size / (1024 * 1024):.2f} MB")
        
        # If already under target, no compression needed
        if original_size <= TARGET_SIZE_BYTES:
            logger.info(f"Video {file.filename} already under {TARGET_SIZE_MB} MB, skipping compression")
            file.file.seek(0)
            return
        
        # Create temporary files for processing
        temp_input = tempfile.NamedTemporaryFile(delete=False, suffix=".mp4")
        temp_output = tempfile.NamedTemporaryFile(delete=False, suffix=".mp4")
        
        temp_input.write(original_data)
        temp_input.close()
        
        # Load video with moviepy
        clip = VideoFileClip(temp_input.name)
        duration = clip.duration
        
        # Calculate target bitrate (in kbps)
        # Formula: (target_size_bytes * 8) / duration_seconds / 1000 = kbps
        # Reserve 20% for overhead (audio, container, etc.)
        target_bitrate_kbps = int((TARGET_SIZE_BYTES * 8 * 0.8) / duration / 1000)
        
        # Clamp bitrate to reasonable range
        target_bitrate_kbps = max(200, min(target_bitrate_kbps, 2000))
        target_bitrate = f"{target_bitrate_kbps}k"
        
        logger.info(f"Video duration: {duration:.2f}s, target bitrate: {target_bitrate}")
        
        # Compress video
        clip.write_videofile(
            temp_output.name,
            bitrate=target_bitrate,
            audio_codec="aac",
            audio_bitrate="64k",
            preset="medium",
            logger=None  # Suppress moviepy logging
        )
        
        clip.close()
        
        # Read compressed video
        temp_output.close()
        with open(temp_output.name, "rb") as f:
            compressed_data = f.read()
        
        final_size = len(compressed_data)
        logger.info(f"Video compressed: {original_size / (1024 * 1024):.2f} MB -> {final_size / (1024 * 1024):.2f} MB")
        
        # If still too large, try more aggressive compression
        if final_size > TARGET_SIZE_BYTES:
            logger.warning(f"Video still exceeds {TARGET_SIZE_MB} MB after compression, using minimum bitrate")
            # Try again with lower bitrate
            clip2 = VideoFileClip(temp_input.name)
            os.unlink(temp_output.name)
            temp_output = tempfile.NamedTemporaryFile(delete=False, suffix=".mp4")
            
            clip2.write_videofile(
                temp_output.name,
                bitrate="200k",
                audio_codec="aac",
                audio_bitrate="32k",
                preset="medium",
                logger=None
            )
            clip2.close()
            
            temp_output.close()
            with open(temp_output.name, "rb") as f:
                compressed_data = f.read()
            
            final_size = len(compressed_data)
            logger.info(f"Video re-compressed: {final_size / (1024 * 1024):.2f} MB")
        
        # Replace file content with compressed data
        file.file = io.BytesIO(compressed_data)
        file.file.seek(0)
        
    except Exception as e:
        logger.error(f"Error compressing video {file.filename}: {str(e)}", exc_info=True)
        # Reset to original on error
        file.file = io.BytesIO(original_data)
        file.file.seek(0)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Video compression failed: {str(e)}"
        )
    
    finally:
        # Clean up temporary files
        if temp_input and os.path.exists(temp_input.name):
            try:
                os.unlink(temp_input.name)
            except Exception as e:
                logger.warning(f"Failed to delete temp input file: {e}")
        
        if temp_output and os.path.exists(temp_output.name):
            try:
                os.unlink(temp_output.name)
            except Exception as e:
                logger.warning(f"Failed to delete temp output file: {e}")


# ---------------------------------------------------------------------------
# Filename sanitisation
# ---------------------------------------------------------------------------

def sanitize_filename(filename: str) -> str:
    """
    Return a safe blob-name component from an untrusted *filename*.

    - ``os.path.basename`` strips any directory path the client embedded
      (guards against path-traversal such as ``../../etc/passwd``).
    - The regex replaces every character that is not alphanumeric, dot,
      hyphen or underscore with an underscore.
    - An empty result (e.g. all special chars) is replaced with ``"unnamed"``.
    """
    # Normalise both UNIX and Windows separators before stripping the directory.
    name = os.path.basename(filename.replace("\\", "/"))
    name = re.sub(r"[^a-zA-Z0-9._-]", "_", name)
    return name or "unnamed"


# ---------------------------------------------------------------------------
# Performance metrics context manager
# ---------------------------------------------------------------------------

class UploadMetrics:
    """
    Lightweight async context manager that records wall-clock timing and
    success/failure for a named operation.

    Follows the open/close principle — callers can override behaviour by
    subclassing and overriding ``_on_success`` / ``_on_failure`` without
    touching the timing logic.

    Usage::

        async with UploadMetrics("bulk_upload", file_count=3) as m:
            ...  # do work
        # m.elapsed_ms and m.success are available after the block.
    """

    def __init__(self, operation: str, file_count: int = 0) -> None:
        self.operation = operation
        self.file_count = file_count
        self.elapsed_ms: float = 0.0
        self.success: bool = False
        self.error: Optional[str] = None
        self._start: float = 0.0

    async def __aenter__(self) -> "UploadMetrics":
        self._start = time.perf_counter()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> bool:
        self.elapsed_ms = (time.perf_counter() - self._start) * 1_000
        if exc_type is None:
            self.success = True
            self._on_success()
        else:
            self.success = False
            self.error = str(exc_val)
            self._on_failure()
        return False  # never suppress exceptions

    def _on_success(self) -> None:
        logger.info(
            "[metrics] %s completed — files=%d elapsed=%.1fms",
            self.operation,
            self.file_count,
            self.elapsed_ms,
        )

    def _on_failure(self) -> None:
        logger.warning(
            "[metrics] %s FAILED — files=%d elapsed=%.1fms error=%s",
            self.operation,
            self.file_count,
            self.elapsed_ms,
            self.error,
        )


# ---------------------------------------------------------------------------
# Azure Blob Storage Uploader
# Follows Single Responsibility Principle – all blob I/O is isolated here.
# Supports explicit open/close as well as the async context-manager protocol.
# ---------------------------------------------------------------------------

class AzureUploader:
    """
    Context-managed Azure Blob uploader.

    Usage (preferred – automatic cleanup)::

        async with AzureUploader() as uploader:
            await uploader.upload(file_key, data, content_type)

    Usage (manual open/close)::

        uploader = AzureUploader()
        await uploader.open()
        try:
            stream = await uploader.download(file_key)
        finally:
            await uploader.close()
    """

    def __init__(self) -> None:
        self._client: Optional[BlobServiceClient] = None
        self._container = None

    # ------------------------------------------------------------------
    # Lifecycle helpers
    # ------------------------------------------------------------------

    async def open(self) -> "AzureUploader":
        """Open the Azure connection.  Returns *self* for chaining."""
        self._client = BlobServiceClient.from_connection_string(
            settings.AZURE_STORAGE_CONNECTION_STRING
        )
        self._container = self._client.get_container_client(settings.AZURE_CONTAINER_NAME)
        logger.debug("AzureUploader: connection opened")
        return self

    async def close(self) -> None:
        """Close the Azure connection and release resources."""
        if self._client:
            await self._client.close()
            self._client = None
            self._container = None
            logger.debug("AzureUploader: connection closed")

    # ------------------------------------------------------------------
    # Async context-manager protocol
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "AzureUploader":
        return await self.open()

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> bool:
        await self.close()
        return False  # do not suppress exceptions

    # ------------------------------------------------------------------
    # Blob operations
    # ------------------------------------------------------------------

    async def upload(self, file_key: str, data: bytes, content_type: str) -> None:
        """Upload raw bytes as a blob, overwriting if it already exists."""
        await self._container.get_blob_client(file_key).upload_blob(
            data,
            overwrite=True,
            content_settings=ContentSettings(content_type=content_type),
        )
        logger.debug(f"AzureUploader: uploaded blob '{file_key}'")

    async def delete(self, file_key: str) -> bool:
        """Delete a blob.  Returns *True* if it existed, *False* otherwise."""
        blob = self._container.get_blob_client(file_key)
        if await blob.exists():
            await blob.delete_blob()
            logger.debug(f"AzureUploader: deleted blob '{file_key}'")
            return True
        logger.debug(f"AzureUploader: blob not found for deletion '{file_key}'")
        return False

    async def exists(self, file_key: str) -> bool:
        """Return *True* if a blob with *file_key* exists in the container."""
        return await self._container.get_blob_client(file_key).exists()

    async def download(self, file_key: str):
        """
        Return an async download stream for *file_key*, or *None* if the blob
        does not exist.  The caller must consume the stream before the
        uploader is closed.
        """
        blob = self._container.get_blob_client(file_key)
        if not await blob.exists():
            logger.debug(f"AzureUploader: blob not found for download '{file_key}'")
            return None
        logger.debug(f"AzureUploader: returning download stream for '{file_key}'")
        return await blob.download_blob()

    async def upload_batch(
        self,
        payloads: list[tuple[str, bytes, str]],
    ) -> list[str]:
        """
        Upload multiple blobs concurrently.

        Each element of *payloads* is a ``(file_key, data, content_type)`` tuple.

        On **partial failure** (one or more tasks raise), any blobs that *did*
        land are deleted before re-raising so Azure is left in a clean state
        (self-healing compensating rollback).

        Returns the list of successfully uploaded ``file_key`` values (i.e. all
        of them on full success).
        """
        async def _upload_one(file_key: str, data: bytes, content_type: str) -> str:
            await self.upload(file_key, data, content_type)
            return file_key

        results = await asyncio.gather(
            *[_upload_one(fk, d, ct) for fk, d, ct in payloads],
            return_exceptions=True,
        )

        uploaded: list[str] = []
        errors: list[BaseException] = []
        for result, (fk, _, _) in zip(results, payloads):
            if isinstance(result, BaseException):
                errors.append(result)
            else:
                uploaded.append(fk)

        if errors:
            # Compensating rollback — remove blobs that landed before the failure.
            if uploaded:
                logger.warning(
                    f"AzureUploader.upload_batch: partial failure — "
                    f"rolling back {len(uploaded)} uploaded blob(s)"
                )
                await self.delete_batch(uploaded)
            raise errors[0]

        logger.info(f"AzureUploader.upload_batch: {len(uploaded)} blob(s) uploaded successfully")
        return uploaded

    async def delete_batch(self, file_keys: list[str]) -> None:
        """
        Delete multiple blobs concurrently.

        This is the compensating action used for rollback when a downstream
        step (e.g. database commit) fails after blobs have already been
        stored.  Individual errors are logged but not re-raised so that all
        keys are attempted regardless.
        """
        results = await asyncio.gather(
            *[self.delete(fk) for fk in file_keys],
            return_exceptions=True,
        )
        for fk, result in zip(file_keys, results):
            if isinstance(result, BaseException):
                logger.error(
                    f"AzureUploader.delete_batch: failed to delete blob '{fk}': {result}"
                )
        logger.info(f"AzureUploader.delete_batch: processed {len(file_keys)} blob(s)")
