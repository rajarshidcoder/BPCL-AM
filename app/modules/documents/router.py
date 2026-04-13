import logging
import re
from typing import Literal, Optional, List
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, Request, Form, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.config import settings
from app.core.upload import validate_file
from . import schemas
from .service import service
from ..auth.service import get_current_active_user
from app.core.enums import UserRole
from app.modules.users.models import User

logger = logging.getLogger(__name__)
router = APIRouter()
 
@router.post("/upload",response_model=List[schemas.DocumentOut],status_code=status.HTTP_201_CREATED)
async def upload_documents(
    request: Request,
    doc_type: Literal["common", "site"] = Form(...),
    project_id: str = Form(...),
    site_id: Optional[str] = Form(None),
    owner_type: str = Form(...),
    owner_id: int = Form(...),
    target_column: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_active_user),
):
    """Universal batch upload and automated parent linking."""

    # -------- Parse multipart safely --------
    try:
        form = await request.form()
    except Exception:
        raise HTTPException(400, "Invalid multipart form data")

    # -------- Extract files robustly --------
    files = [
        (k, v)
        for k, v in form.multi_items()
        if getattr(v, "filename", None) and getattr(v, "file", None)
    ]

    if not files:
        raise HTTPException(400, "No files uploaded")

    # -------- Validate Files --------
    for _, file_obj in files:
        validate_file(file_obj)

    # -------- Delegate to service --------
    try:
        return await service.upload_and_automate_bulk(
            db,
            files_with_labels=files,
            doc_type=doc_type,
            project_id=project_id,
            site_id=site_id,
            owner_type=owner_type,
            owner_id=owner_id,
            target_column=target_column,
            actor_id=user.id,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("UPLOAD ROUTER FAILURE")
        raise HTTPException(500, "Unable to process request. Please try again later.")

@router.get("/download")
async def download_by_path(file_key: str = Query(...), db: AsyncSession = Depends(get_db), user: User = Depends(get_current_active_user)):
    """Authenticated proxy for private storage streaming via logical path."""
    doc = await service.get_by_key(db, file_key, current_user=user)
    if not doc: raise HTTPException(404)
    try:
        stream, client = await service.get_secure_stream(file_key)
        if not stream:
             raise HTTPException(404) # Check if stream is None? service.get_secure_stream returns None, None if not exists.
        
        async def _streamer():
            try:
                async for chunk in stream.chunks(): yield chunk
            finally:
                await client.close()
        
        return StreamingResponse(_streamer(), media_type=doc.file_type, headers={"Content-Disposition": f'inline; filename="{doc.file_name}"'})
    except Exception as e:
        logger.error(f"Unexpected error in download_by_path: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Download failed")
 
@router.get("/download/{pk_id}")
async def download_by_id(pk_id: int, db: AsyncSession = Depends(get_db), user=Depends(get_current_active_user)):
    """Authenticated proxy for private storage streaming via database ID."""
    try:
        doc = await service.get(db, pk_id=pk_id)
        if not doc: raise HTTPException(404)
        return await download_by_path(doc.file_key, db, user)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in download_by_id {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {str(e)}")
 
@router.delete("/remove", status_code=200)
async def delete_by_path(
        file_key: str = Query(...),
        target_column: Optional[str] = Query(None),
        db: AsyncSession = Depends(get_db),
        user=Depends(get_current_active_user)
):
    """Hard delete of storage blob and database entry via path. Only ADMIN allowed."""
    if user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operation not permitted. Only Admins can delete documents."
        )
    try:
        if await service.hard_delete(db, file_key, target_column=target_column):
            await db.commit()
            return {"message": "Document deleted successfully"}
        raise HTTPException(404)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_by_path: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.delete("/remove/{pk_id}", status_code=200)
async def delete_by_id(
        pk_id: int,
        target_column: Optional[str] = Query(None),
        db: AsyncSession = Depends(get_db),
        user=Depends(get_current_active_user)
):
    """Hard delete of storage blob and database entry via document ID. Optionally removes reference from parent.
    
    Args:
        pk_id: Primary key (ID) of the document to delete
        target_column: Optional column name in parent model to remove document reference from
                      (e.g., 'project_document_paths', 'image_paths', etc.)
        
    Returns:
        Success message if deletion was successful
        
    Raises:
        403: Operation not permitted
        404: Document not found
        500: Deletion failed
    """
    
    try:
        # Get document to retrieve file_key
        doc = await service.get(db, pk_id=pk_id)
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")
        
        # Delete using the file_key (reuse existing logic)
        if await service.hard_delete(db, doc.file_key, target_column=target_column):
            await db.commit()
            return {"message": "Document deleted successfully", "deleted_id": pk_id}
        
        raise HTTPException(status_code=404, detail="Document deletion failed")
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_by_id {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.get("/sas-url", response_model=schemas.SASUrlResponse)
async def get_sas_url(
    file_key: str = Query(..., description="The blob path/key in Azure Storage"),
    expiry_minutes: int = Query(
        60,
        ge=1,
        le=1440,
        description="SAS token validity duration in minutes",
    ),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_active_user)
):
    """
    Generate a time-limited SAS URL for direct download access to a file.
    
    Args:
        file_key: The unique blob path in Azure Storage
        expiry_minutes: How long the SAS URL remains valid (default: 60 minutes)
        
    Returns:
        SAS URL with metadata that can be used for direct Azure Blob access
    """
    try:
        logger.info(f"Generating SAS URL for file_key: {file_key}, user: {user.id}")
        
        # Verify document exists in database
        doc = await service.get_by_key(db, file_key, current_user=user)
        if not doc:
            logger.warning(f"Document not found in database: {file_key}")
            raise HTTPException(status_code=404, detail="Document not found")

        
        # # Track document view if entity info exists (for document view audit trail)
        # if doc.owner_type and doc.owner_id:
        #     try:
        #         from app.modules.common.document_view_service import document_view_service
        #         await document_view_service.track_view(
        #             db,
        #             user_id=user.id,
        #             entity_type=doc.owner_type,
        #             entity_id=doc.owner_id,
        #             document_key=file_key
        #         )
        #         await db.flush()
        #         logger.info(f"Tracked document view: user={user.id}, entity={doc.owner_type}/{doc.owner_id}, doc={file_key}")
        #     except ImportError:
        #         logger.debug("Document view tracking service not available")
        #     except Exception as e:
        #         logger.warning(f"Failed to track document view: {str(e)}")
        #         # Don't fail the request if tracking fails
        
        # Generate SAS URL
        sas_url = await service.generate_sas_url(
            file_key=file_key,
            expiry_minutes=expiry_minutes,
            permission="r"
        )
        
        logger.info(f"Successfully generated SAS URL for {file_key}")
        return schemas.SASUrlResponse(
            sas_url=sas_url,
            file_key=file_key,
            expires_in_minutes=expiry_minutes,
            file_name=doc.file_name
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error generating SAS URL for {file_key}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.post("/generate-upload-url", response_model=schemas.SASUrlResponse)
async def generate_upload_sas_url(
    payload: schemas.UploadSASRequest,
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_active_user)
):
    """
    Generate a time-limited SAS URL with write permissions for direct file upload.
    
    This endpoint creates a unique blob path and returns a SAS URL that clients
    can use to upload files directly to Azure Blob Storage without proxying through the backend.
    
    Args:
        payload: Upload request containing filename, project details, and expiry settings
        
    Returns:
        SAS URL with write permissions and the generated file key
    """
    try:
        import uuid
        
        logger.info(f"Generating upload SAS URL for file: {payload.filename}, user: {user.id}")
        
        if payload.doc_type == "site" and not payload.site_id:
            raise HTTPException(status_code=400, detail="site_id is required for site documents")

        # Generate unique file key using the same pattern as upload_and_automate_bulk
        unique_name = f"{uuid.uuid4().hex[:8]}-{re.sub(r'[^a-zA-Z0-9._-]', '_', payload.filename)}"
        file_key = f"{payload.project_id}/{payload.site_id if payload.doc_type == 'site' else 'common'}/{unique_name}"
        
        logger.debug(f"Generated file key for upload: {file_key}")
        
        # Generate SAS URL with write permission
        from azure.storage.blob import generate_blob_sas, BlobSasPermissions
        from datetime import datetime, timedelta
        
        conn_str = settings.AZURE_STORAGE_CONNECTION_STRING
        account_name_match = re.search(r'AccountName=([^;]+)', conn_str)
        account_key_match = re.search(r'AccountKey=([^;]+)', conn_str)
        
        if not account_name_match or not account_key_match:
            logger.error("Failed to parse Azure connection string")
            raise HTTPException(500, "Invalid storage configuration")
        
        account_name = account_name_match.group(1)
        account_key = account_key_match.group(1)
        
        # Generate SAS token with write permissions
        sas_token = generate_blob_sas(
            account_name=account_name,
            container_name=settings.AZURE_CONTAINER_NAME,
            blob_name=file_key,
            account_key=account_key,
            permission=BlobSasPermissions(write=True, create=True),
            expiry=datetime.utcnow() + timedelta(minutes=payload.expiry_minutes)
        )
        
        sas_url = f"https://{account_name}.blob.core.windows.net/{settings.AZURE_CONTAINER_NAME}/{file_key}?{sas_token}"
        
        logger.info(f"Successfully generated upload SAS URL for {file_key}")
        return schemas.SASUrlResponse(
            sas_url=sas_url,
            file_key=file_key,
            expires_in_minutes=payload.expiry_minutes,
            file_name=unique_name
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error generating upload SAS URL: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

