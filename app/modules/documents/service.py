import asyncio
import logging
import magic
import re
import uuid
from typing import Optional, List, Any, Dict, Type

from azure.storage.blob import BlobServiceClient
from fastapi import UploadFile, HTTPException
from azure.storage.blob.aio import BlobServiceClient
from azure.storage.blob import ContentSettings
from sqlalchemy import update, select, inspect as sa_inspect, delete, String
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.core.upload import AzureUploader, UploadMetrics, sanitize_filename
from app.modules.common.base_service import BaseService
from app.modules.documents.models import Document

# Import all models for Polymorphic mapping
from app.modules.tpi_engineers.models import TpiEngineer
from app.modules.projects.models import Project
from app.modules.install_drs.models import InstallDRS
from app.modules.equipments.models import SubEquipment, Equipment
from app.modules.pneumatic_test.models import PneumaticTest
from app.modules.nitrogen_purging.models import NitrogenPurging
from app.modules.commissioning.models import Commissioning
from app.modules.activities.models import SiteActivity
from ..sites.models import Site
from ..toolbox_talk.models import ToolboxTalk
from app.modules.users.models import User
from app.core.enums import UserRole

logger = logging.getLogger(__name__)

INVALID_FILE_FORMAT_MESSAGE = "Enter Supported formats only"
FILE_SIZE_EXCEEDED_MESSAGE = "File size must not exceed 2 MB."

class DocumentService(BaseService[Document, Any, Any]):
    """Secure Proxy Service for Private Azure Storage with automated parent mapping."""

    MODEL_MAP: Dict[str, Type] = {
        "project": Project,
        "site": Site,
        "install_drs": InstallDRS,
        "equipment": Equipment,
        "sub_equipment": SubEquipment,
        "toolbox_talk": ToolboxTalk,
        "pneumatic_test": PneumaticTest,
        "nitrogen_purging": NitrogenPurging,
        "commissioning": Commissioning,
        "site_activities": SiteActivity
    }

    def _get_client(self):
        return BlobServiceClient.from_connection_string(settings.AZURE_STORAGE_CONNECTION_STRING)

    async def get_by_key(self, db: Any, file_key: str, current_user: User = None) -> Document | None:
        """Retrieves metadata using the unique logical path."""
        try:
            logger.debug(f"Fetching document by key: {file_key}")
            res = await db.execute(select(self.model).where(self.model.file_key == file_key))
            doc = res.scalar_one_or_none()
            if doc and current_user:
                logger.debug(f" Document found: {file_key}")
                logger.debug(f" Document: {doc}")
                logger.debug(f" Current user: {current_user}")
                logger.debug(f" Current user role: {current_user.role}")
                logger.debug(f" is_viewed: {doc.is_viewed}")
                
                # Check if user is TPI_ENGINEER or TM and update is_viewed (only if not already viewed)
                if current_user and current_user.role and not doc.is_viewed:

                    if current_user.role == UserRole.TPI_ENGINEER or current_user.role == UserRole.TM:
                        logger.debug(f" User is {current_user.role}, checking document ownership")
                        tpi_engineer_id = None

                        if current_user.role == UserRole.TM and doc.owner_type.lower() == "project":
                            logger.debug(f" User is TM and document owner is project, marking as viewed")
                            doc.is_viewed = True
                            await db.commit()
                            await db.refresh(doc)
                            
                        if doc.owner_type and doc.owner_id and doc.owner_type.lower() != "project" and current_user.role == UserRole.TPI_ENGINEER:

                            logger.debug(f" Document owner type is {doc.owner_type}, finding site_id")
                            model_class = self.MODEL_MAP.get(doc.owner_type.lower())
                            if model_class:
                                if doc.owner_type.lower() == "sub_equipment":
                                    sub_equipment_obj = await db.get(model_class, doc.owner_id)
                                    owner_obj = await db.get(Equipment, sub_equipment_obj.equipment_id)
                                else:
                                    owner_obj = await db.get(model_class, doc.owner_id)
                                    
                                logger.info(f" Owner object: {owner_obj.id},{owner_obj},{model_class},{doc.owner_type.lower()}")

                                if doc.owner_type.lower() == "site":
                                    project_id = owner_obj.project_id
                                    logger.debug(f" Found project_id: {project_id}, fetching tpi_engineer_id")
                                    project = await db.get(Project, project_id)
                                    if project:
                                        tpi_engineer_id = project.tpi_engineer_id
                                        logger.debug(f" Found tpi_engineer_id: {tpi_engineer_id} from project via site")
                                elif owner_obj and hasattr(owner_obj, 'site_id'):
                                    site_id = owner_obj.site_id
                                    logger.debug(f" Found site_id: {site_id}, fetching project")
                                    
                                    # Get project from site
                                    site = await db.get(Site, site_id)
                                    if site:
                                        project_id = site.project_id
                                        logger.debug(f" Found project_id: {project_id}, fetching tpi_engineer_id")
                                        
                                        # Get tpi_engineer_id from project
                                        project = await db.get(Project, project_id)
                                        if project:
                                            tpi_engineer_id = project.tpi_engineer_id
                                            logger.debug(f" Found tpi_engineer_id: {tpi_engineer_id} from project via site")
                            
                            # If tpi_engineer_id matches current user, mark as viewed
                            result = await db.execute(select(TpiEngineer.id).where(TpiEngineer.user_id == current_user.id))
                            tpi_user_id: int = result.scalar_one()
                            logger.info(f" TPI Engineer user_id: {tpi_user_id}")
                            if tpi_engineer_id and tpi_engineer_id == tpi_user_id:
                                logger.info(f" TPI Engineer {current_user.id} viewing their document, marking as viewed")
                                doc.is_viewed = True
                                await db.commit()
                                await db.refresh(doc)
            else:
                logger.debug(f"Document not found: {file_key}")
            return doc
        except Exception as e:
            logger.error(f"Error fetching document by key {file_key}: {str(e)}", exc_info=True)
            raise

    async def mark_viewed(self, db: Any, file_key: str, current_user: User) -> bool:
        """
        Mark a document as viewed.

        Only TPI Engineers and TMs can trigger this action — the two roles that
        `get_by_key` actually acts on.  For all other roles we raise 403 so that
        unauthorized callers cannot enumerate valid document keys by probing
        the response (True == exists vs False == not found).

        Returns True only if the document was found AND `get_by_key` confirmed the
        `is_viewed` flag was set (either just now or already by a previous
        authorized call).  Returns False when the key maps to no document or
        when the caller's TPI assignment doesn't match the document's project.
        """
        if current_user.role not in (UserRole.TPI_ENGINEER, UserRole.TM):
            raise HTTPException(403, "Only TPI Engineers and TMs can mark documents as viewed.")

        doc = await self.get_by_key(db, file_key, current_user=current_user)
        # is_viewed is True only after get_by_key ran its ownership checks and
        # committed the flag, or it was already True from a prior authorized call.
        return doc is not None and doc.is_viewed

    async def upload_and_automate_bulk(
            self,
            db: Any,
            files_with_labels: List[tuple],
            *,
            doc_type: str,
            project_id: str,
            site_id: Optional[str],
            owner_type: str,
            owner_id: int,
            target_column: Optional[str],
            actor_id: int,
    ):
        """Processes batch uploads and maps them to JSONB dictionaries or model columns."""
        file_count = len(files_with_labels)
        max_size_bytes = settings.DOCUMENT_MAX_FILE_SIZE_MB * 1024 * 1024
        # max_files = settings.DOCUMENT_MAX_FILES_PER_REQUEST
        allowed_mimes = [
            t.strip()
            for t in settings.ALLOWED_UPLOAD_MIME_TYPES.replace("\n", "").split(",")
            if t.strip()
        ]

        logger.info(
            "Bulk upload started: owner=%s id=%d files=%d",
            owner_type, owner_id, file_count,
        )

        # # --- 1. VALIDATION PHASE ---
        # if file_count > max_files:
        #     raise HTTPException(
        #         400,
        #         f"Too many files. Maximum allowed per request: {max_files}.",
        #     )

        model_class = self.MODEL_MAP.get(owner_type.lower())
        if not model_class:
            raise HTTPException(400, f"Invalid owner_type: {owner_type}")

        # Verify the owner record exists and is not soft-deleted
        stmt = select(model_class).where(model_class.id == owner_id)
        if hasattr(model_class, "is_deleted"):
            stmt = stmt.where(model_class.is_deleted == 0)
        parent_obj = await db.scalar(stmt)
        if not parent_obj:
            raise HTTPException(404, "Owner record not found")

        # Count files already stored in target column to enforce the per-column cap.
        existing_in_target = 0
        if target_column and hasattr(parent_obj, target_column):
            current_target_value = getattr(parent_obj, target_column)
            if isinstance(current_target_value, dict):
                existing_in_target = sum(
                    len(v) for v in current_target_value.values() if isinstance(v, list)
                )
            elif isinstance(current_target_value, list):
                existing_in_target = len(current_target_value)
            elif current_target_value:
                existing_in_target = 1

        total_files = existing_in_target + file_count
        # if total_files > max_files:
        #     raise HTTPException(
        #         400,
        #         f"Total files would exceed limit. "
        #         f"Already stored: {existing_in_target}, uploading: {file_count}, "
        #         f"max allowed: {max_files}.",
        #     )

        # Validate size and MIME for ALL files before uploading any.
        for label, file in files_with_labels:
            file.file.seek(0, 2)
            size = file.file.tell()
            await file.seek(0)

            if size > max_size_bytes:
                raise HTTPException(400, FILE_SIZE_EXCEEDED_MESSAGE)

            head = await file.read(2048)
            detected_mime = magic.from_buffer(head, mime=True)
            await file.seek(0)

            if detected_mime not in allowed_mimes:
                raise HTTPException(400, INVALID_FILE_FORMAT_MESSAGE)

        # --- 2. UPLOAD + 3. LINKING PHASES ---
        # The uploader is opened once and kept alive across both phases so a
        # DB failure after blobs land can still issue a compensating delete_batch.
        created_docs: list[Document] = []
        new_keys_map: dict = {}
        uploaded_keys: list[str] = []  # cleared on successful commit

        uploader = AzureUploader()
        await uploader.open()
        try:
            async with UploadMetrics("azure_upload", file_count=file_count) as _:
                # 2a. Read file bytes sequentially (UploadFile cursors are not thread-safe).
                # Each entry: (label, file_key, unique_name, file_size, content_type, data)
                upload_payloads: list[tuple] = []
                for label, file in files_with_labels:
                    safe_name = sanitize_filename(file.filename)
                    unique_name = f"{uuid.uuid4().hex[:8]}-{safe_name}"
                    file_key = (
                        f"{project_id}/"
                        f"{site_id if doc_type == 'site' else 'common'}/"
                        f"{unique_name}"
                    )
                    await file.seek(0)
                    data = await file.read()
                    upload_payloads.append(
                        (label, file_key, unique_name, len(data), file.content_type, data)
                    )

                # 2b. Upload all blobs concurrently.
                # upload_batch self-heals on partial failure: any blobs that
                # landed are deleted before the exception is re-raised.
                blob_payloads = [(fk, d, ct) for _, fk, _, _, ct, d in upload_payloads]
                uploaded_keys = await uploader.upload_batch(blob_payloads)

            logger.info(
                "Azure upload complete: owner=%s id=%d files=%d",
                owner_type, owner_id, len(uploaded_keys),
            )

            # 2c. db.add ONLY after every blob is confirmed — no orphan rows.
            for label, file_key, unique_name, file_size, content_type, _ in upload_payloads:
                doc = Document(
                    file_key=file_key,
                    file_name=unique_name,
                    file_size=file_size,
                    file_type=content_type,
                    owner_type=owner_type,
                    owner_id=owner_id,
                    created_by=actor_id,
                )
                db.add(doc)
                created_docs.append(doc)
                new_keys_map.setdefault(label, []).append(file_key)

            # --- 3. LINKING PHASE ---
            async with UploadMetrics("db_link", file_count=file_count) as _:
                if target_column and hasattr(parent_obj, target_column):
                    # JSONB Dictionary (e.g. technical_details)
                    jsonb_data = getattr(parent_obj, target_column) or {}
                    if not isinstance(jsonb_data, dict):
                        jsonb_data = {}
                    for lbl, keys in new_keys_map.items():
                        existing = jsonb_data.get(lbl, [])
                        jsonb_data[lbl] = list(set(existing + keys))
                    setattr(parent_obj, target_column, jsonb_data)
                    flag_modified(parent_obj, target_column)

                else:
                    # Direct column / list columns
                    mapper_cols = sa_inspect(type(parent_obj)).columns
                    for lbl, keys in new_keys_map.items():
                        if not hasattr(parent_obj, lbl):
                            continue
                        # Detect scalar string columns (e.g. peso_doc_path: VARCHAR)
                        # via the SQLAlchemy mapper so a None current value on a new
                        # record is never mistaken for an uninitialised JSONB/ARRAY.
                        col_type = mapper_cols[lbl].type if lbl in mapper_cols else None
                        if isinstance(col_type, String):
                            setattr(parent_obj, lbl, keys[0] if keys else None)
                            continue

                        current_val = getattr(parent_obj, lbl)
                        if isinstance(current_val, list) and current_val:
                            # Overwrite: soft-delete the Document rows being replaced.
                            old_docs_result = await db.execute(
                                select(Document).where(
                                    Document.owner_type == owner_type,
                                    Document.owner_id == owner_id,
                                    Document.file_key.in_(current_val),
                                    Document.is_deleted == 0,
                                )
                            )
                            for old_doc in old_docs_result.scalars().all():
                                old_doc.is_deleted = 1
                                old_doc.updated_by = actor_id
                            setattr(parent_obj, lbl, keys)
                        elif isinstance(current_val, list) or current_val is None:
                            # Empty list or uninitialised JSONB — always store as list.
                            setattr(parent_obj, lbl, keys)
                        else:
                            # Fallback scalar (non-String typed, non-list)
                            setattr(parent_obj, lbl, keys[0] if keys else None)

                await db.commit()

            # Blobs are durably committed — clear so the except branch skips rollback.
            uploaded_keys.clear()
            for d in created_docs:
                await db.refresh(d)

            logger.info(
                "Bulk upload done: owner=%s id=%d committed=%d",
                owner_type, owner_id, len(created_docs),
            )
            return created_docs

        except Exception as e:
            await db.rollback()
            # Compensating Azure rollback: blobs that landed but whose DB rows
            # were never committed are deleted here to keep Azure consistent.
            if uploaded_keys:
                logger.warning(
                    "DB failure after Azure upload — rolling back %d blob(s)",
                    len(uploaded_keys),
                )
                await uploader.delete_batch(uploaded_keys)
            logger.error(
                "Upload/linking failed: owner=%s id=%d error=%s",
                owner_type, owner_id, e, exc_info=True,
            )
            if isinstance(e, HTTPException):
                raise
            raise HTTPException(500, "Upload failed. All changes have been rolled back.")

        finally:
            await uploader.close()
    # async def upload_and_automate_bulk(
    #     self,
    #     db: Any,
    #     files_with_labels: List[tuple],
    #     *,
    #     doc_type: str,
    #     project_id: str,
    #     site_id: Optional[str],
    #     owner_type: str,
    #     owner_id: int,
    #     target_column: Optional[str],
    #     actor_id: int,
    # ):
    #     """Processes batch uploads and maps them to JSONB dictionaries or model columns."""
    #     file_count = len(files_with_labels)
    #     max_size_bytes = settings.DOCUMENT_MAX_FILE_SIZE_MB * 1024 * 1024
    #     max_files = settings.DOCUMENT_MAX_FILES_PER_REQUEST
    #     allowed_mimes = [
    #         t.strip()
    #         for t in settings.ALLOWED_UPLOAD_MIME_TYPES.replace("\n", "").split(",")
    #         if t.strip()
    #     ]
    #
    #     logger.info(
    #         "Bulk upload started: owner=%s id=%d files=%d",
    #         owner_type, owner_id, file_count,
    #     )
    #
    #     # --- 1. VALIDATION PHASE ---
    #     # if file_count > max_files:
    #     #     raise HTTPException(
    #     #         400,
    #     #         f"Too many files. Maximum allowed per request: {max_files}.",
    #     #     )
    #
    #     model_class = self.MODEL_MAP.get(owner_type.lower())
    #     if not model_class:
    #         raise HTTPException(400, f"Invalid owner_type: {owner_type}")
    #
    #     # Verify the owner record exists and is not soft-deleted
    #     stmt = select(model_class).where(model_class.id == owner_id)
    #     if hasattr(model_class, "is_deleted"):
    #         stmt = stmt.where(model_class.is_deleted == 0)
    #     parent_obj = await db.scalar(stmt)
    #     if not parent_obj:
    #         raise HTTPException(404, "Owner record not found")
    #
    #     # Count files already stored in target column to enforce the per-column cap.
    #     existing_in_target = 0
    #     if target_column and hasattr(parent_obj, target_column):
    #         current_target_value = getattr(parent_obj, target_column)
    #         if isinstance(current_target_value, dict):
    #             existing_in_target = sum(
    #                 len(v) for v in current_target_value.values() if isinstance(v, list)
    #             )
    #         elif isinstance(current_target_value, list):
    #             existing_in_target = len(current_target_value)
    #         elif current_target_value:
    #             existing_in_target = 1
    #
    #     # total_files = existing_in_target + file_count
    #     # if total_files > max_files:
    #     #     raise HTTPException(
    #     #         400,
    #     #         f"Total files would exceed limit. "
    #     #         f"Already stored: {existing_in_target}, uploading: {file_count}, "
    #     #         f"max allowed: {max_files}.",
    #     #     )
    #
    #     # Validate size and MIME for ALL files before uploading any.
    #     for label, file in files_with_labels:
    #         file.file.seek(0, 2)
    #         size = file.file.tell()
    #         await file.seek(0)
    #
    #         if size > max_size_bytes:
    #             raise HTTPException(
    #                 400,
    #                 f"File '{file.filename}' exceeds the "
    #                 f"{settings.DOCUMENT_MAX_FILE_SIZE_MB} MB size limit.",
    #             )
    #
    #         head = await file.read(2048)
    #         detected_mime = magic.from_buffer(head, mime=True)
    #         await file.seek(0)
    #
    #         if detected_mime not in allowed_mimes:
    #             raise HTTPException(
    #                 400,
    #                 f"File '{file.filename}' has disallowed type '{detected_mime}'. "
    #                 f"Allowed: {', '.join(allowed_mimes)}.",
    #             )
    #
    #     # --- 2. UPLOAD + 3. LINKING PHASES ---
    #     # The uploader is opened once and kept alive across both phases so a
    #     # DB failure after blobs land can still issue a compensating delete_batch.
    #     created_docs: list[Document] = []
    #     new_keys_map: dict = {}
    #     uploaded_keys: list[str] = []  # cleared on successful commit
    #
    #     uploader = AzureUploader()
    #     await uploader.open()
    #     try:
    #         async with UploadMetrics("azure_upload", file_count=file_count) as _:
    #             # 2a. Read file bytes sequentially (UploadFile cursors are not thread-safe).
    #             # Each entry: (label, file_key, unique_name, file_size, content_type, data)
    #             upload_payloads: list[tuple] = []
    #             for label, file in files_with_labels:
    #                 safe_name = sanitize_filename(file.filename)
    #                 unique_name = f"{uuid.uuid4().hex[:8]}-{safe_name}"
    #                 file_key = (
    #                     f"{project_id}/"
    #                     f"{site_id if doc_type == 'site' else 'common'}/"
    #                     f"{unique_name}"
    #                 )
    #                 await file.seek(0)
    #                 data = await file.read()
    #                 upload_payloads.append(
    #                     (label, file_key, unique_name, len(data), file.content_type, data)
    #                 )
    #
    #             # 2b. Upload all blobs concurrently.
    #             # upload_batch self-heals on partial failure: any blobs that
    #             # landed are deleted before the exception is re-raised.
    #             blob_payloads = [(fk, d, ct) for _, fk, _, _, ct, d in upload_payloads]
    #             uploaded_keys = await uploader.upload_batch(blob_payloads)
    #
    #         logger.info(
    #             "Azure upload complete: owner=%s id=%d files=%d",
    #             owner_type, owner_id, len(uploaded_keys),
    #         )
    #
    #         # 2c. db.add ONLY after every blob is confirmed — no orphan rows.
    #         for label, file_key, unique_name, file_size, content_type, _ in upload_payloads:
    #             doc = Document(
    #                 file_key=file_key,
    #                 file_name=unique_name,
    #                 file_size=file_size,
    #                 file_type=content_type,
    #                 owner_type=owner_type,
    #                 owner_id=owner_id,
    #                 created_by=actor_id,
    #             )
    #             db.add(doc)
    #             created_docs.append(doc)
    #             new_keys_map.setdefault(label, []).append(file_key)
    #
    #         # --- 3. LINKING PHASE ---
    #         async with UploadMetrics("db_link", file_count=file_count) as _:
    #             if target_column and hasattr(parent_obj, target_column):
    #                 # JSONB Dictionary (e.g. technical_details)
    #                 jsonb_data = getattr(parent_obj, target_column) or {}
    #                 if not isinstance(jsonb_data, dict):
    #                     jsonb_data = {}
    #                 for lbl, keys in new_keys_map.items():
    #                     existing = jsonb_data.get(lbl, [])
    #                     jsonb_data[lbl] = list(set(existing + keys))
    #                 setattr(parent_obj, target_column, jsonb_data)
    #                 flag_modified(parent_obj, target_column)
    #
    #             else:
    #                 # Direct column / list columns
    #                 for lbl, keys in new_keys_map.items():
    #                     if not hasattr(parent_obj, lbl):
    #                         continue
    #                     current_val = getattr(parent_obj, lbl)
    #                     if isinstance(current_val, list) and current_val:
    #                         # Overwrite: soft-delete the Document rows being replaced.
    #                         old_docs_result = await db.execute(
    #                             select(Document).where(
    #                                 Document.owner_type == owner_type,
    #                                 Document.owner_id == owner_id,
    #                                 Document.file_key.in_(current_val),
    #                                 Document.is_deleted == 0,
    #                             )
    #                         )
    #                         for old_doc in old_docs_result.scalars().all():
    #                             old_doc.is_deleted = 1
    #                             old_doc.updated_by = actor_id
    #                         setattr(parent_obj, lbl, keys)
    #                     elif isinstance(current_val, list) or current_val is None:
    #                         # Empty list or uninitialised JSONB — always store as list;
    #                         # never a bare string (_extract_media_keys silently
    #                         # returns [] for strings).
    #                         setattr(parent_obj, lbl, keys)
    #                     else:
    #                         # Single-value string column (e.g. peso_doc)
    #                         setattr(parent_obj, lbl, keys[0] if keys else None)
    #
    #             await db.commit()
    #
    #         # Blobs are durably committed — clear so the except branch skips rollback.
    #         uploaded_keys.clear()
    #         for d in created_docs:
    #             await db.refresh(d)
    #
    #         logger.info(
    #             "Bulk upload done: owner=%s id=%d committed=%d",
    #             owner_type, owner_id, len(created_docs),
    #         )
    #         return created_docs
    #
    #     except Exception as e:
    #         await db.rollback()
    #         # Compensating Azure rollback: blobs that landed but whose DB rows
    #         # were never committed are deleted here to keep Azure consistent.
    #         if uploaded_keys:
    #             logger.warning(
    #                 "DB failure after Azure upload — rolling back %d blob(s)",
    #                 len(uploaded_keys),
    #             )
    #             await uploader.delete_batch(uploaded_keys)
    #         logger.error(
    #             "Upload/linking failed: owner=%s id=%d error=%s",
    #             owner_type, owner_id, e, exc_info=True,
    #         )
    #         if isinstance(e, HTTPException):
    #             raise
    #         raise HTTPException(500, "Upload failed. All changes have been rolled back.")
    #
    #     finally:
    #         await uploader.close()

    async def get_secure_stream(self, file_key: str):
        """
        Initialises a private download stream.

        Returns ``(stream, uploader)`` on success, or ``(None, None)`` when the
        blob does not exist.  The caller **must** call ``await uploader.close()``
        (or use the uploader as an async context manager) after consuming the stream.
        """
        try:
            logger.debug(f"Initializing secure stream for file: {file_key}")
            uploader = AzureUploader()
            await uploader.open()
            stream = await uploader.download(file_key)
            if stream is None:
                logger.warning(f"Blob does not exist in Azure: {file_key}")
                await uploader.close()
                return None, None
            logger.debug(f"Blob found, returning download stream for: {file_key}")
            return stream, uploader
        except Exception as e:
            logger.error(f"Stream error for file {file_key}: {str(e)}", exc_info=True)
            raise e

    async def get_by_owner(self, db: Any, owner_type: str, owner_id: int) -> List[Document]:
        """Retrieves all documents for a specific owner."""
        try:
            logger.debug(f"Fetching documents for owner: {owner_type} ID {owner_id}")
            res = await db.execute(select(self.model).where(
                self.model.owner_type == owner_type,
                self.model.owner_id == owner_id,
                self.model.is_deleted == 0
            ))
            docs = res.scalars().all()
            logger.debug(f"Found {len(docs)} documents for {owner_type} ID {owner_id}")
            return docs
        except Exception as e:
            logger.error(f"Error fetching documents for {owner_type} ID {owner_id}: {str(e)}", exc_info=True)
            raise

    async def generate_sas_url(
        self,
        file_key: str,
        expiry_minutes: Optional[int] = None,
        permission: str = "r",
    ) -> str:
        """
        Generate a time-limited SAS (Shared Access Signature) URL for direct Azure Blob access.
        
        Args:
            file_key: The blob path/key in Azure Storage
            expiry_minutes: How long the URL is valid (default: 60 minutes)
            permission: SAS permissions - "r" (read), "w" (write), "d" (delete), etc.
        
        Returns:
            Full URL with SAS token that clients can use directly
        """
        from azure.storage.blob import generate_blob_sas, BlobSasPermissions
        from datetime import datetime, timedelta

        expiry_minutes = expiry_minutes or settings.DOCUMENT_SAS_EXPIRY_MINUTES

        try:
            logger.debug(f"Generating SAS URL for file: {file_key}, expiry: {expiry_minutes}min")
            
            # Extract account name from connection string
            # Format: "DefaultEndpointsProtocol=https;AccountName=XXX;AccountKey=YYY;..."
            conn_str = settings.AZURE_STORAGE_CONNECTION_STRING
            account_name_match = re.search(r'AccountName=([^;]+)', conn_str)
            account_key_match = re.search(r'AccountKey=([^;]+)', conn_str)
            
            if not account_name_match or not account_key_match:
                logger.error("Failed to parse Azure connection string")
                raise ValueError("Invalid Azure Storage connection string format")
            
            account_name = account_name_match.group(1)
            account_key = account_key_match.group(1)
            
            # Verify blob exists first
            async with AzureUploader() as uploader:
                if not await uploader.exists(file_key):
                    logger.warning(f"Blob does not exist for SAS URL generation: {file_key}")
                    raise HTTPException(404, "File not found")
            
            # Generate SAS token
            sas_token = generate_blob_sas(
                account_name=account_name,
                container_name=settings.AZURE_CONTAINER_NAME,
                blob_name=file_key,
                account_key=account_key,
                permission=BlobSasPermissions(read=True) if permission == "r" else permission,
                expiry=datetime.utcnow() + timedelta(minutes=expiry_minutes)
            )
            
            # Construct full URL
            sas_url = f"https://{account_name}.blob.core.windows.net/{settings.AZURE_CONTAINER_NAME}/{file_key}?{sas_token}"
            
            logger.info(f"Generated SAS URL for {file_key}, expires in {expiry_minutes} minutes")
            return sas_url
            
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Error generating SAS URL for {file_key}: {str(e)}", exc_info=True)
            raise HTTPException(500, "Failed to generate download URL")

    async def hard_delete(self, db: Any, file_key: str, target_column: Optional[str] = None) -> bool:
        """Removes blob from cloud and metadata from database via logical path, optionally unlinking from parent."""
        try:
            logger.info(f"Starting hard delete for file: {file_key}, target_column: {target_column}")
            doc = await self.get_by_key(db, file_key)
            if not doc:
                logger.warning(f"Document not found for deletion: {file_key}")
                return False


            # Unlink from Parent (new structure for equipment/sub_equipment, else old logic)
            model_class = self.MODEL_MAP.get(doc.owner_type.lower()) if doc.owner_type else None
            if model_class:
                parent_obj = await db.get(model_class, doc.owner_id)
                if parent_obj:
                    # New structure for equipment and sub_equipment
                    if doc.owner_type in ("equipment", "sub_equipment"):
                        # Only handle new structure: explicit document fields (dict/list/str)
                        # For sub_equipment, check all known doc fields
                        doc_fields = []
                        if doc.owner_type == "sub_equipment":
                            doc_fields = [
                                "media_keys",
                                "calibration_report_keys",
                                "calibration_refiling_report_keys",
                                "hydrotesting_report_keys",
                            ]
                        elif doc.owner_type == "equipment":
                            # Add equipment-level doc fields if any (extend as needed)
                            doc_fields = []

                        for col in doc_fields:
                            if not hasattr(parent_obj, col):
                                continue
                            current_val = getattr(parent_obj, col)
                            modified = False
                            # Dict: remove from all lists
                            if isinstance(current_val, dict):
                                for k, v in current_val.items():
                                    if isinstance(v, list) and file_key in v:
                                        v.remove(file_key)
                                        modified = True
                                        logger.debug(f"Removed file from JSONB dict '{col}[{k}]'")
                                if modified:
                                    flag_modified(parent_obj, col)
                            # List: remove directly
                            elif isinstance(current_val, list) and file_key in current_val:
                                current_val.remove(file_key)
                                flag_modified(parent_obj, col)
                                logger.debug(f"Removed file from list column '{col}'")
                            # String: clear if matches
                            elif isinstance(current_val, str) and current_val == file_key:
                                setattr(parent_obj, col, None)
                                logger.debug(f"Cleared string column '{col}'")
                    else:
                        # Old logic for all other models
                        if target_column:
                            columns_to_check = [target_column]
                        else:
                            columns_to_check = [
                                attr.key
                                for attr in sa_inspect(model_class).mapper.column_attrs
                            ]
                        for col in columns_to_check:
                            if not col or not hasattr(parent_obj, col):
                                continue
                            current_val = getattr(parent_obj, col)
                            # Handle JSONB Dict (e.g. technical_details)
                            if isinstance(current_val, dict):
                                modified = False
                                for k, v in current_val.items():
                                    if isinstance(v, list) and file_key in v:
                                        v.remove(file_key)
                                        modified = True
                                        logger.debug(f"Removed file from JSONB dict '{col}[{k}]'")
                                if modified:
                                    flag_modified(parent_obj, col)
                            # Handle JSON List (e.g. image_keys, report_keys, media_keys)
                            elif isinstance(current_val, list) and file_key in current_val:
                                current_val.remove(file_key)
                                flag_modified(parent_obj, col)
                                logger.debug(f"Removed file from list column '{col}'")
                            # Handle String column (e.g. peso_doc)
                            elif isinstance(current_val, str) and current_val == file_key:
                                setattr(parent_obj, col, None)
                                logger.debug(f"Cleared string column '{col}'")

            # Delete from Cloud
            logger.debug(f"Deleting blob from Azure: {file_key}")
            async with AzureUploader() as uploader:
                deleted = await uploader.delete(file_key)
                if deleted:
                    logger.info(f"Blob deleted from Azure: {file_key}")
                else:
                    logger.warning(f"Blob not found in Azure (may have been deleted already): {file_key}")

            # Delete from DB
            await db.execute(delete(Document).where(Document.id == doc.id))
            logger.info(f"Document metadata deleted from database: {file_key}")
            return True
        except Exception as e:
            logger.error(f"Hard delete error for file {file_key}: {str(e)}", exc_info=True)
            raise e

service = DocumentService(Document)