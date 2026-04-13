"""
Export Service - Handles CSV generation for API responses and database modules
Automatically resolves foreign key relationships to readable text values

Optimized Pipeline:
1. API response data (dict/list) with nested relationships
2. Flatten nested objects â†’ extract readable values
3. Pandas DataFrame conversion
4. CSV bytes generation
"""
import io
import logging
import pandas as pd
from datetime import datetime
from typing import Any, List, Optional, Type, Union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload, joinedload

# from app.modules.projects.models import Project
# from app.modules.contractors.models import Contractor
# from app.modules.supervisor.models import Supervisor
# from app.modules.tpi_engineers.models import TpiEngineer
# from app.modules.assets.models import Asset
# from app.modules.sites.models import Site
# from app.modules.geoarea.models import GeoArea
# from app.modules.status.models import Status
# from app.modules.documents.models import Document
# from app.modules.comments.models import Comment
# from app.modules.equipments.models import Equipment
# from app.modules.users.models import User
# from app.modules.install_drs.models import InstallDRS
# from app.modules.pneumatic_test.models import PneumaticTest
# from app.modules.nitrogen_purging.models import NitrogenPurging
# from app.modules.commissioning.models import Commissioning
# from app.modules.toolbox_talk.models import ToolboxTalk

logger = logging.getLogger(__name__)

class ExportService:
    """
    Service for exporting API response schemas and database models to CSV.
    
    Main Methods:
    - response_to_csv(): Convert API response (with nested objects) to CSV
    - export_model_to_csv(): Export database model with eager-loaded relationships
    """

    # ==================== API RESPONSE EXPORT ====================
    
    @staticmethod
    def response_to_csv(response_data: Union[List[dict], dict]) -> Optional[bytes]:
        """
        Convert API response schema to CSV format.
        
        Pipeline:
        1. Input: response_data (service schema dict/list with nested relationships)
        2. Flatten: Extract meaningful values from nested objects
        3. Pandas: Create DataFrame with flattened data
        4. Output: CSV bytes
        
        Args:
            response_data: Service response schema (dict or list of dicts)
                          Can contain nested objects, arrays, relationships
            
        Returns:
            CSV bytes or None if no data
            
        Example:
            # Service returns this response
            response = {
                "id": 1,
                "activity_date": "2026-01-15",
                "status": {"id": 1, "status_name": "In Progress"},
                "creator": {"full_name": "John Doe", "email": "john@example.com"},
                "comments": [{"id": 1}, {"id": 2}]
            }
            
            # Function flattens to this
            {
                "id": 1,
                "activity_date": "2026-01-15",
                "status_name": "In Progress",
                "creator_name": "John Doe",
                "comments_count": 2
            }
            
            # And converts to CSV
        """
        if not response_data:
            return None
        
        # Step 1: Normalize input - handle single dict or list
        if isinstance(response_data, dict):
            records = [response_data]
        else:
            records = response_data
        
        # Step 2: Flatten all records - extract readable values from nested objects
        flattened = []
        for record in records:
            if isinstance(record, dict):
                flattened_record = ExportService._flatten_dict(record)
                flattened.append(flattened_record)
        
        if not flattened:
            return None
        
        # Step 3: Convert to pandas DataFrame
        df = pd.DataFrame(flattened)
        
        # Step 4: Generate CSV bytes
        csv_bytes = df.to_csv(index=False).encode('utf-8')
        return csv_bytes

    @staticmethod
    def _flatten_dict(d: dict, parent_key: str = '', sep: str = '_') -> dict:
        """
        Flatten nested dictionaries for CSV export.
        Extracts readable values from nested objects (relationships).
        
        Transformation rules:
        - Nested dict with readable field â†’ extract value with _name suffix
        - List of dicts â†’ count + comma-separated names
        - Null values â†’ empty string
        - Booleans â†’ "Yes"/"No"
        - DateTime â†’ ISO format
        - Others â†’ string
        
        Examples:
        Input:  {"status": {"id": 1, "status_name": "In Progress"}}
        Output: {"status_name": "In Progress"}
        
        Input:  {"creator": {"full_name": "John", "email": "john@ex.com"}}
        Output: {"creator_name": "John"}
        
        Input:  {"comments": [{"id": 1}, {"id": 2}]}
        Output: {"comments_count": 2}
        """
        items = []
        
        for k, v in d.items():
            new_key = f"{parent_key}{sep}{k}" if parent_key else k
            
            if isinstance(v, dict):
                # Extract readable value from nested object
                readable_value = ExportService._extract_readable_value(v)
                if readable_value is not None:
                    items.append((f"{k}_name" if parent_key == '' else new_key, readable_value))
                else:
                    # Recursively flatten if no readable value found
                    items.extend(ExportService._flatten_dict(v, new_key, sep=sep).items())
            
            elif isinstance(v, list):
                # For arrays, add count or join values
                if v and isinstance(v[0], dict):
                    # List of objects - try to extract names
                    names = []
                    for item in v:
                        name = ExportService._extract_readable_value(item)
                        if name:
                            names.append(str(name))
                    items.append((f"{k}_count", len(v)))
                    if names:
                        items.append((f"{k}_names", ", ".join(names)))
                else:
                    # List of primitives
                    items.append((new_key, str(v) if v else ""))
            
            elif v is None:
                items.append((new_key, ""))
            
            elif isinstance(v, bool):
                items.append((new_key, "Yes" if v else "No"))
            
            elif isinstance(v, datetime):
                items.append((new_key, v.isoformat()))
            
            else:
                items.append((new_key, str(v)))
        
        return dict(items)

    @staticmethod
    def _extract_readable_value(obj: dict) -> Optional[str]:
        """
        Extract a readable value from a nested object dictionary.
        Tries common naming patterns.
        
        Examples:
        - {full_name: "John"} â†’ "John"
        - {status_name: "In Progress"} â†’ "In Progress"
        - {contractor_name: "ABC Corp"} â†’ "ABC Corp"
        - {email: "john@example.com"} â†’ "john@example.com"
        """
        if not isinstance(obj, dict):
            return None
        
        from .enums import ReadableField
        
        for field in ReadableField:
            if field.value in obj and obj[field.value]:
                return str(obj[field.value])
        
        # Fallback: return string representation
        return None

    # ==================== DATABASE MODEL EXPORT ====================
    
    @staticmethod
    def export_records_to_csv(
        records: List[Any],
        model: Type,
        exclude_fields: Optional[List[str]] = None
    ) -> Optional[bytes]:
        """
        Export pre-fetched records to CSV format.
        Use this when you have already filtered/queried records.
        
        Args:
            records: List of ORM model instances (already fetched)
            model: SQLAlchemy model class
            exclude_fields: List of field names to exclude from export
        
        Returns:
            CSV bytes or None if no data
        """
        try:
            if model is None:
                raise ValueError("model is required")

            if exclude_fields is None:
                exclude_fields = []
            if not isinstance(exclude_fields, list):
                raise ValueError("exclude_fields must be a list")

            if not records:
                return None

            # Convert records to dictionaries with relationship resolution
            data = []
            for record in records:
                row = ExportService._extract_record_data(record, model, exclude_fields)
                data.append(row)

            # Create DataFrame and convert to CSV
            df = pd.DataFrame(data)
            csv_bytes = df.to_csv(index=False).encode('utf-8')
            return csv_bytes
        except Exception as e:
            raise Exception(f"Failed to export records to CSV: {str(e)}")
    
    @staticmethod
    async def export_model_to_csv(
        db: AsyncSession,
        model: Type,
        exclude_fields: Optional[List[str]] = None
    ) -> Optional[bytes]:
        """
        Generic export function for any SQLAlchemy model.
        
        Args:
            db: AsyncSession database instance
            model: SQLAlchemy model class to export
            exclude_fields: List of field names to exclude from export
        
        Returns:
            CSV bytes or None if no data
        """
        try:
            if model is None:
                raise ValueError("model is required")

            if exclude_fields is None:
                exclude_fields = []
            if not isinstance(exclude_fields, list):
                raise ValueError("exclude_fields must be a list")

            # Build query with eager loading of relationships
            query = select(model)

            # Apply eager loading for relationships to avoid async lazy-loading during export.
            query = ExportService._apply_eager_loading(query, model=model, exclude_fields=exclude_fields)

            # Execute query
            result = await db.execute(query)
            records = result.unique().scalars().all()

            if not records:
                return None

            # Convert records to dictionaries with relationship resolution
            data = []
            for record in records:
                row = ExportService._extract_record_data(record, model, exclude_fields)
                data.append(row)

            # Create DataFrame and convert to CSV
            df = pd.DataFrame(data)
            csv_bytes = df.to_csv(index=False).encode('utf-8')
            return csv_bytes
        except Exception as e:
            raise Exception(f"Failed to export model to CSV: {str(e)}")

    @staticmethod
    def _apply_eager_loading(query, *, model: Type, exclude_fields: List[str]):
        from sqlalchemy.inspection import inspect as sqlalchemy_inspect

        mapper = sqlalchemy_inspect(model)
        for rel in mapper.relationships:
            if rel.key in exclude_fields:
                continue

            try:
                rel_attr = getattr(model, rel.key)
                if rel.uselist:
                    query = query.options(selectinload(rel_attr))
                else:
                    query = query.options(joinedload(rel_attr))
            except Exception as e:
                logger.debug(
                    "Export eager-loading skipped for %s.%s: %s",
                    getattr(model, "__name__", str(model)),
                    rel.key,
                    str(e),
                    exc_info=True,
                )

        return query

    @staticmethod
    def _extract_record_data(
        record: Any,
        model: Type,
        exclude_fields: List[str]
    ) -> dict:
        """Extract data from a single record with relationship resolution"""
        from sqlalchemy.inspection import inspect as sqlalchemy_inspect
        data = {}
        mapper = sqlalchemy_inspect(model)
        
        # Build map of FK column -> Relationship Property
        # This helps us replace FK IDs with readable names directly in the FK column
        fk_to_rel = {}
        for rel in mapper.relationships:
            # Check local columns to find the Foreign Key column for this relationship
            # local_columns returns a set of column objects
            for col in rel.local_columns:
                fk_to_rel[col.key] = rel.key

        handled_rels = set()

        for column in mapper.columns:
            if column.key in exclude_fields:
                continue

            # If this is a Foreign Key column and we have a relationship for it
            if column.key in fk_to_rel:
                rel_key = fk_to_rel[column.key]

                # If the relationship is excluded from export, do not touch it.
                # Accessing it may trigger lazy-loading (which breaks with AsyncSession).
                if rel_key in exclude_fields:
                    value = getattr(record, column.key, None)
                    data[column.key] = ExportService._format_value(value)
                    handled_rels.add(rel_key)
                    continue

                # Replace FK with readable relationship name
                try:
                    rel_value = getattr(record, rel_key, None)
                except Exception:
                    rel_value = None
                data[f"{rel_key}_name"] = ExportService._get_readable_name(rel_value)
                handled_rels.add(rel_key)
            else:
                value = getattr(record, column.key, None)
                data[column.key] = ExportService._format_value(value)

        # Process remaining relationships (mostly One-to-Many lists)
        for rel in mapper.relationships:
            if rel.key in exclude_fields or rel.key in handled_rels:
                continue

            try:
                rel_value = getattr(record, rel.key, None)
            except Exception:
                rel_value = None

            if rel_value is None:
                data[f"{rel.key}_name"] = ""
            elif isinstance(rel_value, list):
                names = []
                for item in rel_value:
                    name = ExportService._get_readable_name(item)
                    if name:
                        names.append(name)
                data[f"{rel.key}_names"] = ", ".join(names) if names else ""
                data[f"{rel.key}_count"] = len(rel_value)
            else:
                name = ExportService._get_readable_name(rel_value)
                data[f"{rel.key}_name"] = name if name else ""

        return data

    @staticmethod
    def _get_readable_name(obj: Any) -> str:
        """Extract readable name from ORM object"""
        if obj is None:
            return ""
        
        if isinstance(obj, str):
            return obj
        
        if isinstance(obj, (int, float, bool)):
            return str(obj)
        
        if isinstance(obj, datetime):
            return obj.isoformat()
        
        # Try to find a readable attribute
        from .enums import ReadableField
        
        for field in ReadableField:
            if hasattr(obj, field.value):
                value = getattr(obj, field.value, None)
                if value:
                    return str(value)
        
        return str(obj) if obj else ""

    @staticmethod
    def _format_value(value: Any) -> str:
        """Format any value for CSV export"""
        if value is None:
            return ""
        
        if isinstance(value, datetime):
            return value.isoformat()
        
        if isinstance(value, bool):
            return "Yes" if value else "No"
        
        if isinstance(value, list):
            # Join list items with commas (e.g. for report_keys, image_keys)
            # Filter out None/Empty values
            items = [str(x) for x in value if x]
            return ", ".join(items)
            
        if isinstance(value, dict):
            return str(value)
        
        return str(value)