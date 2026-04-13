"""
Remark validation service following SOLID principles.

Single Responsibility Principle (SRP): Each validator handles one specific validation concern.
Open/Closed Principle (OCP): New validators can be added without modifying existing code.
Liskov Substitution Principle (LSP): All validators implement the same interface.
Interface Segregation Principle (ISP): Clean, focused interface for validation.
Dependency Inversion Principle (DIP): Depends on abstractions (AsyncSession), not concrete implementations.
"""
from __future__ import annotations
import logging
from abc import ABC, abstractmethod
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException

from app.modules.comments.models import Comment

logger = logging.getLogger(__name__)


# --- Abstractions (DIP) ---
class RemarkValidator(ABC):
    """Abstract base class for remark validation following Interface Segregation Principle."""

    @abstractmethod
    async def validate(
        self,
        db: AsyncSession,
        owner_type: str,
        owner_id: int,
        new_remark: str,
        old_status_id: int,
        new_status_id: int
    ) -> None:
        """
        Validate remark based on business rules.
        Raises HTTPException if validation fails.
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} must implement validate() method"
        )


# --- Concrete Implementations (SRP) ---
class DuplicateRemarkValidator(RemarkValidator):
    """
    Validates that remarks are not duplicated when transitioning between status 6 and 7.
    
    Business Rule:
    - When moving FROM status 6 or 7 TO status 6 or 7
    - The new remark must NOT match any existing remark for the same entity
    """

    CRITICAL_STATUSES = {6, 7}

    async def validate(
        self,
        db: AsyncSession,
        owner_type: str,
        owner_id: int,
        new_remark: str,
        old_status_id: int,
        new_status_id: int
    ) -> None:
        """Check if remark is duplicate when transitioning between critical statuses."""
        
        # Only validate if we're transitioning TO a critical status
        if new_status_id not in self.CRITICAL_STATUSES:
            logger.debug(
                f"Skipping duplicate remark validation: new_status_id={new_status_id} "
                f"not in critical statuses {self.CRITICAL_STATUSES}"
            )
            return

        # Check if we're transitioning FROM a critical status as well
        if old_status_id not in self.CRITICAL_STATUSES:
            logger.debug(
                f"Skipping duplicate remark validation: old_status_id={old_status_id} "
                f"not in critical statuses {self.CRITICAL_STATUSES}"
            )
            return

        # Normalize the new remark for comparison
        normalized_new_remark = new_remark.strip().lower() if new_remark else ""
        
        if not normalized_new_remark:
            logger.warning(
                f"Empty remark provided for {owner_type} {owner_id} "
                f"during status transition {old_status_id} → {new_status_id}"
            )
            raise HTTPException(
                status_code=400,
                detail="Remark cannot be empty when transitioning between rework statuses (6 ↔ 7)"
            )

        # Fetch all existing comments for this entity
        query = select(Comment).where(
            and_(
                Comment.owner_type == owner_type,
                Comment.owner_id == owner_id,
                Comment.is_deleted == 0
            )
        ).order_by(Comment.created_date.desc())

        result = await db.execute(query)
        existing_comments = result.scalars().all()

        # Check for duplicates — strip known review prefixes before comparing
        # so "Review: fix X" stored in DB matches incoming "fix X".
        _PREFIXES = ("review: ", "tpi review: ")
        for comment in existing_comments:
            existing_text = comment.text.strip().lower() if comment.text else ""
            for prefix in _PREFIXES:
                if existing_text.startswith(prefix):
                    existing_text = existing_text[len(prefix):]
                    break

            if existing_text == normalized_new_remark:
                logger.warning(
                    f"Duplicate remark detected for {owner_type} {owner_id}: '{new_remark}'"
                )
                raise HTTPException(
                    status_code=409,  # Conflict
                    detail=(
                        f"This remark has already been used for this {owner_type}. "
                        f"Please provide a unique remark when requesting rework ."
                    )
                )

        logger.info(
            f"Remark validation passed for {owner_type} {owner_id}: "
            f"status {old_status_id} → {new_status_id}"
        )


class EmptyRemarkValidator(RemarkValidator):
    """Validates that remarks are not empty for critical actions."""

    CRITICAL_ACTIONS = {"REWORK", "REJECT"}

    async def validate(
        self,
        db: AsyncSession,
        owner_type: str,
        owner_id: int,
        new_remark: str,
        old_status_id: int,
        new_status_id: int,
        action: Optional[str] = None
    ) -> None:
        """Check if remark is provided for critical actions."""
        
        if action and action.upper() in self.CRITICAL_ACTIONS:
            if not new_remark or not new_remark.strip():
                raise HTTPException(
                    status_code=400,
                    detail=f"Remark is required for {action} action"
                )


# --- Composite Validator (OCP) ---
class CompositeRemarkValidator(RemarkValidator):
    """
    Composite validator that runs multiple validators in sequence.
    Follows Open/Closed Principle: new validators can be added without modification.
    """

    def __init__(self, validators: list[RemarkValidator] = None):
        """Initialize with a list of validators to run."""
        self.validators = validators or [
            DuplicateRemarkValidator(),
            # Add more validators here as needed
        ]

    async def validate(
        self,
        db: AsyncSession,
        owner_type: str,
        owner_id: int,
        new_remark: str,
        old_status_id: int,
        new_status_id: int,
        **kwargs  # Allow passing additional context like 'action'
    ) -> None:
        """Run all validators in sequence."""
        for validator in self.validators:
            # Pass through all kwargs to support different validator signatures
            if isinstance(validator, EmptyRemarkValidator) and 'action' in kwargs:
                await validator.validate(
                    db, owner_type, owner_id, new_remark,
                    old_status_id, new_status_id, action=kwargs['action']
                )
            else:
                await validator.validate(
                    db, owner_type, owner_id, new_remark,
                    old_status_id, new_status_id
                )


# --- Singleton Service Instance (DIP) ---
class RemarkValidationService:
    """
    Service facade for remark validation.
    Depends on abstraction (RemarkValidator) not concrete implementations (DIP).
    """

    def __init__(self, validator: Optional[RemarkValidator] = None):
        """Initialize with a validator (defaults to composite validator)."""
        self.validator = validator or CompositeRemarkValidator()

    async def validate_remark(
        self,
        db: AsyncSession,
        owner_type: str,
        owner_id: int,
        new_remark: str,
        old_status_id: int,
        new_status_id: int,
        action: Optional[str] = None
    ) -> None:
        """
        Validate a remark before saving.
        
        Args:
            db: Database session
            owner_type: Type of entity (e.g., 'commissioning', 'install_drs')
            owner_id: ID of the entity
            new_remark: The new remark to validate
            old_status_id: Current status ID
            new_status_id: Target status ID
            action: Optional action being performed (e.g., 'APPROVE', 'REWORK')
        
        Raises:
            HTTPException: If validation fails
        """
        await self.validator.validate(
            db, owner_type, owner_id, new_remark,
            old_status_id, new_status_id, action=action
        )


# Export singleton instance
remark_validation_service = RemarkValidationService()


_NO_CHANGES_MSG = (
    "No changes detected. Please update the record before resubmitting after rework."
)


def _db_val_equal(stored: Any, incoming: Any) -> bool:
    """
    Compare a DB-loaded value with an incoming Pydantic value.

    SQLAlchemy Numeric columns return Decimal objects; Pydantic parses the same
    field as float.  Direct comparison (e.g. Decimal('0.1') != 0.1) gives False
    for non-exactly-representable floats, producing false "change detected"
    results that silently bypass the rework validation.

    JSON key fields may arrive as a flat list OR as a dict of lists, and the DB
    may store None for records created before key tracking was introduced.
    None, [], and {} all mean "no keys" and must compare as equal so that
    format-only or null-vs-empty differences do not count as real changes.
    """
    # Both None — equal
    if stored is None and incoming is None:
        return True

    # Normalise Decimal (DB) vs float (Pydantic) --------------------------------
    if isinstance(stored, Decimal):
        if incoming is None:
            return False
        try:
            return stored == Decimal(str(incoming))
        except (InvalidOperation, TypeError):
            return False

    # JSON key fields: None / [] / {} all mean "no data".
    # Flatten both sides so that dict-of-lists vs flat-list format changes and
    # None vs empty-collection differences do not falsely count as changes.
    def _flatten(val: Any) -> List[str]:
        """Flatten None / dict-of-lists / plain list to a sorted list of strings."""
        if val is None:
            return []
        if isinstance(val, dict):
            keys: List[str] = []
            for v in val.values():
                if isinstance(v, list):
                    keys.extend(str(k) for k in v if k)
            return sorted(keys)
        if isinstance(val, list):
            return sorted(str(k) for k in val if k)
        return []

    # Use collection comparison if either side is a collection (or None standing
    # in for an empty collection on a JSON column).
    if isinstance(stored, (list, dict)) or isinstance(incoming, (list, dict)):
        return _flatten(stored) == _flatten(incoming)

    # Scalar None vs non-None — different
    if stored is None or incoming is None:
        return False

    return stored == incoming


async def assert_rework_resubmission_valid(
    db: AsyncSession,
    *,
    old_status_id: int,
    is_final_submit: bool,
    obj_in_remarks: str | None,
    db_obj: Any,
    update_data: Dict[str, Any],
    owner_type: str,
    owner_id: int,
    rework_status_id: int = 6,
) -> None:
    logger.debug(
        "Rework validation start | owner_type=%s owner_id=%s old_status=%s final_submit=%s update_data=%s",
        owner_type,
        owner_id,
        old_status_id,
        is_final_submit,
        update_data,
    )

    if old_status_id != rework_status_id or not is_final_submit:
        logger.debug(
            "Rework validation skipped | reason=status_or_submit_condition_failed"
        )
        return

    schema_only = {"remarks", "is_final_submit", "is_peso_approved"}
    db_values = db_obj.__dict__

    any_field_changed = any(
        field in db_values and not _db_val_equal(db_values.get(field), value)
        for field, value in update_data.items()
        if field not in schema_only
    )

    logger.debug("Field change detected=%s", any_field_changed)

    if any_field_changed:
        logger.debug("Validation passed due to field change")
        return

    if not obj_in_remarks or not obj_in_remarks.strip():
        logger.warning(
            "Validation failed | empty remark | owner_type=%s owner_id=%s",
            owner_type,
            owner_id,
        )
        raise HTTPException(400, _NO_CHANGES_MSG)

    # Delegate duplicate-remark detection to the centralised service instead of
    # duplicating the DB query here.  Both rework_status_id (6) and
    # rework_status_id + 1 (7) are in DuplicateRemarkValidator.CRITICAL_STATUSES,
    # so the check fires correctly.  The actual status transition is computed by
    # the caller after this guard returns.
    await remark_validation_service.validate_remark(
        db=db,
        owner_type=owner_type,
        owner_id=owner_id,
        new_remark=obj_in_remarks,
        old_status_id=rework_status_id,
        new_status_id=rework_status_id + 1,
    )

    logger.debug(
        "Rework validation passed | owner_type=%s owner_id=%s",
        owner_type,
        owner_id,
    )
