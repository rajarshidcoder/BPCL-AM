"""
Generic file and document handling utilities.

This module provides reusable functions for:
- Document batch loading from database
- URL generation from blob keys
- Document record creation for missing files
- MIME type detection
- Document ID extraction from URLs

These utilities can be used across all modules that need to manage
file attachments and document metadata.
"""
import logging
from typing import Dict, Set, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.documents.models import Document
from app.modules.documents.schemas import DocumentOut

logger = logging.getLogger(__name__)


def get_file_type(file_name: str) -> str:
    """
    Get MIME type based on file extension.
    
    Args:
        file_name: Name of the file (e.g., "photo.jpg")
    
    Returns:
        MIME type string (e.g., "image/jpeg")
    """
    if not file_name:
        return "application/octet-stream"
    
    ext = file_name.lower().split('.')[-1] if '.' in file_name else ''
    mime_types = {
        'jpg': 'image/jpeg',
        'jpeg': 'image/jpeg',
        'png': 'image/png',
        'gif': 'image/gif',
        'pdf': 'application/pdf',
        'txt': 'text/plain',
        'doc': 'application/msword',
        'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'xls': 'application/vnd.ms-excel',
        'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    }
    return mime_types.get(ext, 'application/octet-stream')


def extract_document_ids_from_urls(activity_attachment_urls: Dict) -> Tuple[Set[int], Dict]:
    """
    Extract document IDs from activity_attachment_urls.
    
    Parses URLs like /api/documents/download/88 to extract the document ID.
    
    Args:
        activity_attachment_urls: Dict mapping blob keys to lists of download URLs
            e.g., {"meter": ["/api/documents/download/88"], "gds": [...]}
    
    Returns:
        Tuple of:
        - set of document IDs (for batch loading)
        - dict mapping URL -> document ID (for reconstruction)
    """
    doc_ids = set()
    url_to_id_map = {}
    
    if not activity_attachment_urls:
        logger.debug("activity_attachment_urls is None or empty")
        return set(), {}
    
    logger.info(
        f"extract_document_ids_from_urls: Processing {len(activity_attachment_urls)} keys: "
        f"{list(activity_attachment_urls.keys())}"
    )
    
    for key, urls in activity_attachment_urls.items():
        logger.debug(
            f"  Key '{key}': {urls if isinstance(urls, list) else f'NOT A LIST: {type(urls)}'}"
        )
        if isinstance(urls, list):
            for url in urls:
                try:
                    # Parse URL like /api/documents/download/88
                    if "/api/documents/download/" in url:
                        doc_id = int(url.split("/api/documents/download/")[-1])
                        doc_ids.add(doc_id)
                        url_to_id_map[url] = doc_id
                        logger.debug(f"    Extracted doc_id {doc_id} from URL: {url}")
                except (ValueError, IndexError) as e:
                    logger.warning(f"Failed to extract doc_id from URL {url}: {e}")
    
    logger.info(
        f"extract_document_ids_from_urls: Extracted {len(doc_ids)} unique doc IDs: {sorted(doc_ids)}"
    )
    return doc_ids, url_to_id_map


async def load_documents_batch(
    db: AsyncSession, doc_ids: Set[int]
) -> Dict[int, DocumentOut]:
    """
    Batch-load Document objects from the database.
    
    Optimized single query to fetch all documents in one go (minimal DB hits).
    
    Args:
        db: AsyncSession
        doc_ids: Set of document IDs to load
    
    Returns:
        Dict mapping document_id -> DocumentOut object
    """
    if not doc_ids:
        logger.debug("No document IDs to load")
        return {}
    
    try:
        logger.info(
            f"load_documents_batch: Loading {len(doc_ids)} documents with IDs: {sorted(doc_ids)}"
        )
        
        # Execute query for document IDs
        query = select(Document).where(Document.id.in_(doc_ids))
        logger.debug(f"Executing query for IDs: {sorted(doc_ids)}")
        
        docs_res = await db.execute(query)
        doc_list = docs_res.scalars().all()
        
        logger.info(
            f"Database query for IDs {sorted(doc_ids)} returned {len(doc_list)} documents"
        )
        
        # Log each document found
        for doc in doc_list:
            logger.debug(
                f"  Document {doc.id}: {doc.file_name} ({doc.file_type}, {doc.file_size} bytes)"
            )
        
        # Convert to DocumentOut objects
        documents = {}
        for doc in doc_list:
            try:
                doc_out = DocumentOut.model_validate(doc)
                documents[doc.id] = doc_out
                logger.debug(f"Converted document {doc.id} to DocumentOut")
            except Exception as e:
                logger.error(f"Failed to validate document {doc.id}: {e}")
        
        logger.info(
            f"load_documents_batch: Successfully converted {len(documents)} "
            f"documents to DocumentOut. IDs: {sorted(documents.keys())}"
        )
        
        # Report missing documents
        if len(documents) < len(doc_ids):
            missing_ids = doc_ids - set(documents.keys())
            logger.warning(f"Missing documents: {sorted(missing_ids)}")
        
        return documents
        
    except Exception as e:
        logger.error(f"Error batch-loading documents: {e}", exc_info=True)
        return {}


def build_attachment_documents(
    activity_attachment_urls: Dict,
    documents_by_id: Dict[int, DocumentOut]
) -> Dict:
    """
    Reconstruct the mapping from blob keys to DocumentOut objects.
    
    Rebuilds the same structure as activity_attachment_urls but with
    DocumentOut objects instead of URL strings.
    
    Args:
        activity_attachment_urls: Dict mapping blob keys to lists of URLs
            e.g., {"meter": ["/api/documents/download/88", "/api/documents/download/90"]}
        documents_by_id: Dict mapping document_id -> DocumentOut object
    
    Returns:
        Dict mapping blob keys to lists of DocumentOut objects
            e.g., {"meter": [DocumentOut(id=88, ...), DocumentOut(id=90, ...)]}
    """
    activity_attachment_documents = {}
    
    if not activity_attachment_urls or not documents_by_id:
        return activity_attachment_documents
    
    for key, urls in activity_attachment_urls.items():
        if isinstance(urls, list):
            doc_list = []
            for url in urls:
                try:
                    if "/api/documents/download/" in url:
                        doc_id = int(url.split("/api/documents/download/")[-1])
                        if doc_id in documents_by_id:
                            doc_list.append(documents_by_id[doc_id])
                            logger.debug(f"Added document {doc_id} to key '{key}'")
                        else:
                            logger.warning(f"Document {doc_id} not found in documents_by_id")
                except (ValueError, IndexError) as e:
                    logger.warning(f"Failed to parse URL {url}: {e}")
            
            if doc_list:
                activity_attachment_documents[key] = doc_list
    
    logger.debug(
        f"Reconstructed documents mapping for {len(activity_attachment_documents)} blob keys"
    )
    return activity_attachment_documents


async def ensure_documents_exist(
    db: AsyncSession, activity_attachments: Dict, owner_type: str = None, owner_id: int = None
) -> None:
    """
    Ensure Document records exist for all blob keys in activity_attachments.
    
    Creates missing Document records so that URLs can be generated and documents
    can be loaded for display in responses.
    
    Args:
        db: AsyncSession
        activity_attachments: Dict mapping field names to lists of blob keys
        owner_type: Optional type of owner (e.g., "site_activity", "equipment")
        owner_id: Optional ID of the owner
    """
    if not activity_attachments:
        logger.debug("No activity_attachments to ensure documents for")
        return
    
    logger.info(
        f"ensure_documents_exist: Checking {len(activity_attachments)} fields for documents"
    )
    
    for field_name, blob_keys in activity_attachments.items():
        if not blob_keys or not isinstance(blob_keys, list):
            logger.debug(f"Field '{field_name}' has no blob keys")
            continue
        
        for blob_key in blob_keys:
            # Check if document already exists for this blob key
            existing_doc = await db.execute(
                select(Document).where(Document.file_key == blob_key)
            )
            if existing_doc.scalar_one_or_none():
                logger.debug(f"Document already exists for blob_key: {blob_key}")
                continue
            
            # Create new document record
            try:
                # Extract filename from blob key (last part after /)
                file_name = blob_key.split('/')[-1] if blob_key else "unknown"
                file_type = get_file_type(file_name)
                
                new_doc = Document(
                    file_key=blob_key,
                    file_name=file_name,
                    file_type=file_type,
                    file_size=0,  # Size will be updated when file is actually stored
                    owner_type=owner_type,
                    owner_id=owner_id,
                )
                db.add(new_doc)
                logger.info(f"Creating new Document for blob_key: {blob_key}")
            except Exception as e:
                logger.error(f"Error creating document for blob_key {blob_key}: {e}")
    
    # Commit all new documents
    try:
        await db.commit()
        logger.info("ensure_documents_exist: Committed all missing documents")
    except Exception as e:
        logger.error(f"Error committing documents: {e}")
        await db.rollback()
