"""
Pagination utilities for the Asset Management Backend.

Provides helper functions to create standardized paginated responses
with metadata including total count, page numbers, and navigation flags.
"""

from math import ceil
from typing import List, TypeVar

from app.modules.common.base_schemas import PaginatedResponse, PaginationMetadata

T = TypeVar('T')


def create_paginated_response(
    items: List[T],
    total_count: int,
    page: int,
    per_page: int
) -> PaginatedResponse[T]:
    """
    Create a standardized paginated response with metadata.
    
    Args:
        items: List of items for the current page
        total_count: Total number of items across all pages
        page: Current page number (1-indexed)
        per_page: Number of items per page
        
    Returns:
        PaginatedResponse containing items and pagination metadata
        
    Example:
        >>> items = [asset1, asset2, asset3]
        >>> response = create_paginated_response(items, total_count=100, page=2, per_page=10)
        >>> response.pagination.total_pages
        2
        >>> response.pagination.has_next
        False
    """
    # Calculate total pages (handle edge case of 0 items)
    total_pages = ceil(total_count / per_page) if per_page > 0 and total_count > 0 else 0
    
    # Create pagination metadata
    metadata = PaginationMetadata(
        total_count=total_count,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        has_next=page < total_pages,
        has_previous=page > 1
    )
    
    return PaginatedResponse(items=items, pagination=metadata)
