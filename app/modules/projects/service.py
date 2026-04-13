from __future__ import annotations
import logging
import json
import os
from decimal import Decimal
from datetime import datetime, date
from fastapi import HTTPException, Request, UploadFile
from typing import List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy import Select, select, update, case, exists, and_, func, or_, Integer, text
from starlette import status

from app.modules.common.base_service import BaseService
from app.core.enums import UserRole
from .models import Project, ProjectEditHistory
from . import schemas
from .schemas import (
    ProjectCreate, ProjectUpdate, LabelValuePair, ProjectDisplayOut,
    ProjectSummaryOut, ProjectSummaryDetails, ProjectDisplayResponse,
    ProjectDisplayProject, ProjectDisplaySite, ProjectDisplayGeoArea,
)
from app.modules.comments.schemas import CommentCreate
from app.modules.geoarea.models import GeographicalArea
from app.modules.assets.models import Asset
from app.modules.users.models import User
from app.modules.contractors.models import Contractor
from app.modules.tpi_engineers.models import TpiEngineer
from app.modules.supervisor.models import Supervisor
from app.modules.sites.models import Site
from app.modules.install_drs.models import InstallDRS
from app.modules.equipments.models import Equipment
from app.modules.pneumatic_test.models import PneumaticTest
from app.modules.nitrogen_purging.models import NitrogenPurging
from app.modules.commissioning.models import Commissioning
from app.modules.notifications.orchestrator import NotificationOrchestrator, normalize_mobile_for_sms
from app.modules.status.models import Status
from app.modules.documents.models import Document
from app.modules.documents.schemas import DocumentOut
from app.modules.documents.service import service as documents_service
from app.modules.comments.service import service as comment_service
from app.core.upload import validate_file
from .validators import (
    apply_peso_to_details,
    extract_peso_from_details,
    resolve_create_peso_state,
    validate_demand_scm,
    validate_drs_project_details,
    validate_steel_project_details,
)

import re

from ..reviews.validators import assert_rework_resubmission_valid
from ...core.database import AsyncSessionLocal
from ...core.filters import build_project_base_query

logger = logging.getLogger(__name__)

ASSET_CODE_MAP = {
    "LCNG": "LCNG",
    "CNG": "CNG",
    "STEEL": "STEEL",
    "MDPE": "MDPE",
    "CGS": "CGS",
    "DCU": "DCU",
    "DRS": "DRS",
    "INDUSTRIAL": "INC",
}


def _get_asset_code(asset_name: str) -> str:
    """
    Matches asset name words exactly against the map.
    'LCNG construction' → ['LCNG', 'CONSTRUCTION'] → exact hit on 'LCNG'
    'CNG construction'  → ['CNG', 'CONSTRUCTION']  → exact hit on 'CNG'
    No ordering dependency. No substring false matches. Scalable.
    """
    words = re.findall(r"[A-Z0-9]+", asset_name.upper())
    for word in words:
        if word in ASSET_CODE_MAP:
            return ASSET_CODE_MAP[word]
    logger.warning(f"No asset code mapping found for '{asset_name}', using fallback")
    return words[0][:5] if words else "UNK"


class ProjectService(BaseService[Project, ProjectCreate, ProjectUpdate]):
    """
    Service for multi-asset project lifecycle management.
    Handles dynamic ID generation, workflow routing, and response hydration.
    """

    TM_REAPPROVAL_TRIGGER_FIELDS = {
        "target_date",
        "provisional_extended_target_date",
        "demand_scm",
        "contractor_id",
        "tpi_engineer_id",
        "planned_latitude",
        "planned_longitude",
    }

    # Keep it here so it is recorded in the Audit Log
    TRACKED_EDIT_FIELDS = {
        "demand_scm": "DRS Capacity (SCMH)",
        "contractor_id": "Contractor Assigned",
        "tpi_engineer_id": "TPI Assigned",
        "supervisor_id": "Assign supervisor",
        "provisional_extended_target_date": "Extended Target Date",
        "planned_latitude": "Planned Latitude",
        "planned_longitude": "Planned Longitude",
        "is_peso_applicable": "PESO Applicable",
        "is_peso_available": "PESO Available",
    }

    SUPERVISOR_HISTORY_TYPE = "supervisor"

    PROJECT_HISTORY_TYPE = "project"
    PESO_HISTORY_TYPE = "peso"

    @staticmethod
    def _format_scmh_value(value) -> Optional[str]:
        """Normalize SCMH history values to integer-style text when possible."""
        if value is None:
            return None
        try:
            num = float(value)
            if num.is_integer():
                return str(int(num))
            return str(num)
        except (TypeError, ValueError):
            text = str(value)
            # Handle strings like "150.0" gracefully.
            if text.endswith(".0"):
                return text[:-2]
            return text

    @staticmethod
    def _extract_provisional_from_details(details: Optional[dict]) -> Optional[date]:
        data = details or {}
        raw = data.get("provisional_extended_target_date")
        if isinstance(raw, date):
            return raw
        if isinstance(raw, str) and raw:
            try:
                return date.fromisoformat(raw)
            except ValueError:
                return None
        return None

    @staticmethod
    def _apply_provisional_to_details(
            details: Optional[dict],
            *,
            provisional_extended_target_date: Optional[date],
            clear_if_none: bool = False,
    ) -> dict:
        out = (details or {}).copy()
        if provisional_extended_target_date is not None:
            out["provisional_extended_target_date"] = provisional_extended_target_date.isoformat()
        elif clear_if_none:
            out["provisional_extended_target_date"] = None
        return out

    @staticmethod
    def _tm_approved_once(details: Optional[dict]) -> bool:
        return bool((details or {}).get("is_already_approved_by_TM"))

    @staticmethod
    def _preserve_tm_approval(details: Optional[dict], *, was_tm_approved: bool) -> dict:
        out = (details or {}).copy()
        if was_tm_approved:
            out["is_already_approved_by_TM"] = True
        return out

    def _apply_eager_loading(self, query: Select) -> Select:
        query = super()._apply_eager_loading(query)
        return query.options(
            joinedload(self.model.asset),
            joinedload(self.model.geo_area),
            joinedload(self.model.status),
            joinedload(self.model.contractor).joinedload(Contractor.creator),
            joinedload(self.model.contractor).joinedload(Contractor.geo_area),
            joinedload(self.model.contractor).joinedload(Contractor.user),
            joinedload(self.model.tpi_engineer),
            joinedload(self.model.tpi_engineer).joinedload(TpiEngineer.user),
            joinedload(self.model.supervisor),
            joinedload(self.model.supervisor).joinedload(Supervisor.user),
            selectinload(self.model.sites).options(
                selectinload(Site.install_drs_activities),
                selectinload(Site.equipments),
                selectinload(Site.pneumatic_test_activities),
                selectinload(Site.nitrogen_purging_activities),
                selectinload(Site.commissioning_activities)
            )
        )

    def _inject_activity_status(self, project: Project):
        """Calculates and injects 'current_activity' and 'activity_status' into a Project object."""
        project.current_activity = "Project Initiated"
        project.activity_status = "Yet to start"

        if not project.sites:
            return

        site = project.sites[0]

        def get_simple_status(activity_list, is_json=False):
            if not activity_list:
                return None
            if is_json:
                # Expecting list of dicts with 'status_id' key
                latest = sorted(activity_list, key=lambda x: x.get("id", 0), reverse=True)[0]
                status_id = latest.get("status_id")
                status_name = (latest.get("status_name") or "").strip().lower()
            else:
                latest = sorted(activity_list, key=lambda x: x.id, reverse=True)[0]
                status_id = latest.status_id
            if status_id in [9, 10]:
                return "Completed"
            if is_json and status_name:
                if "yet" in status_name and "start" in status_name:
                    return "Yet to start"
                if "progress" in status_name:
                    return "In progress"
            return "In progress"

        def is_install_drs_done(s):
            approved = {a.sub_activity_type for a in s.install_drs_activities if a.status_id == 9}
            return len(approved) == 3

        def is_done(status_str):
            return status_str == "Completed"

        # Equipment status now comes from JSON-based SiteActivity payload attached in router:
        # site.equipment_activities = [{id, status_id, status_name, ...}, ...]
        equipment_activities = getattr(site, "equipment_activities", None)
        is_json_equipment = True
        # If equipment_activities is None or empty, treat as not started (do not fallback to legacy table)

        if get_simple_status(site.commissioning_activities):
            project.current_activity = "Commissioning"
            project.activity_status = get_simple_status(site.commissioning_activities)

        elif get_simple_status(site.nitrogen_purging_activities):
            purge_status = get_simple_status(site.nitrogen_purging_activities)
            if is_done(purge_status):
                project.current_activity = "Commissioning"
                project.activity_status = "Yet to start"
            else:
                project.current_activity = "Nitrogen Purging"
                project.activity_status = purge_status

        elif get_simple_status(site.pneumatic_test_activities):
            pneu_status = get_simple_status(site.pneumatic_test_activities)
            if is_done(pneu_status):
                project.current_activity = "Nitrogen Purging"
                project.activity_status = "Yet to start"
            else:
                project.current_activity = "Pneumatic testing"
                project.activity_status = pneu_status

        elif get_simple_status(equipment_activities, is_json_equipment):
            eq_status = get_simple_status(equipment_activities, is_json_equipment)
            if is_done(eq_status):
                project.current_activity = "Pneumatic testing"
                project.activity_status = "Yet to start"
            else:
                project.current_activity = "Install equipment"
                project.activity_status = eq_status

        elif site.install_drs_activities:
            if is_install_drs_done(site):
                project.current_activity = "Install equipment"
                project.activity_status = "Yet to start"
            else:
                project.current_activity = "Install DRS"
                project.activity_status = "In progress"

        else:
            project.current_activity = "Install DRS"
            project.activity_status = "Yet to start"

    def _hydrate_project_response(self, proj: Project, hydrate_target_date: bool = False):
        """Plucks nested values to the top level and handles asset-specific details."""
        self._inject_activity_status(proj)

        # Default response flag; route/service callers can override with user-specific logic.
        proj.is_editable = False

        proj.status_name = proj.status.status_name if proj.status else "Unknown"
        proj.asset_name = proj.asset.asset_name if proj.asset else "Unknown"

        proj.assigned_by = proj.creator
        proj.assigned_by_contractor = proj.contractor.user if proj.contractor and proj.contractor.user else None

        proj.is_final_submit = proj.status_id != 3

        asset_name_upper = proj.asset_name.upper()

        if "STEEL" in asset_name_upper:
            details = (proj.project_details or {}).copy()
            details['asset_type'] = "STEEL_PIPELINE"
            primary_site = (proj.sites or [None])[0]
            if primary_site and getattr(primary_site, "equipment_activities", None) is not None:
                details["site_activity"] = getattr(primary_site, "equipment_activities", []) or []
            proj.provisional_extended_target_date = self._extract_provisional_from_details(details)
            is_peso_applicable, is_peso_available, peso_valid_upto = extract_peso_from_details(
                details,
                fallback_available=bool(proj.peso_doc_path),
            )
            details = apply_peso_to_details(
                details,
                is_peso_applicable=is_peso_applicable,
                is_peso_available=is_peso_available,
                peso_valid_upto=peso_valid_upto,
                clear_valid_upto_if_none=not is_peso_available,
            )
            proj.is_peso_applicable = is_peso_applicable
            proj.is_peso_available = is_peso_available
            proj.peso_valid_upto = peso_valid_upto
            proj.project_details = details
        else:
            details = (proj.project_details or {}).copy()
            details["asset_type"] = "DRS"
            details["area_name"] = proj.area_name
            details["street_address"] = details.get("street_address", proj.street_address)
            details["city"] = details.get("city", proj.city)
            details["state"] = details.get("state", proj.state)
            details["pincode"] = details.get("pincode", proj.pincode)
            details["demand_scm"] = details.get(
                "demand_scm",
                float(proj.demand_scm) if proj.demand_scm is not None else None,
            )
            primary_site = (proj.sites or [None])[0]
            if primary_site and getattr(primary_site, "equipment_activities", None) is not None:
                details["site_activity"] = getattr(primary_site, "equipment_activities", []) or []
            provisional = self._extract_provisional_from_details(details)
            proj.provisional_extended_target_date = provisional
            if provisional is not None:
                details["provisional_extended_target_date"] = provisional.isoformat()
            is_peso_applicable, is_peso_available, peso_valid_upto = extract_peso_from_details(
                details,
                fallback_available=bool(proj.peso_doc_path),
            )
            details = apply_peso_to_details(
                details,
                is_peso_applicable=is_peso_applicable,
                is_peso_available=is_peso_available,
                peso_valid_upto=peso_valid_upto,
                clear_valid_upto_if_none=not is_peso_available,
            )
            proj.is_peso_applicable = is_peso_applicable
            proj.is_peso_available = is_peso_available
            proj.peso_valid_upto = peso_valid_upto
            proj.project_details = details

        # Always ensure is_tm_rework_draft_pending_submit is a boolean (never None)
        flag = False
        if isinstance(proj.project_details, dict):
            flag = bool(proj.project_details.get("is_tm_rework_draft_pending_submit", False))
        elif hasattr(proj.project_details, "is_tm_rework_draft_pending_submit"):
            flag = bool(getattr(proj.project_details, "is_tm_rework_draft_pending_submit", False))
        proj.is_tm_rework_draft_pending_submit = flag

        # Override target_date with provisional_extended_target_date if present
        if getattr(proj, "provisional_extended_target_date", None) and hydrate_target_date:
            proj.target_date = proj.provisional_extended_target_date

    def attach_project_editable_flag(self, project: Project, current_user: User) -> Project:
        """Set ProjectOut is_editable for EO creator in allowed workflow states."""
        status_name = (
                getattr(project, "status_name", None)
                or getattr(getattr(project, "status", None), "status_name", "")
                or ""
        ).strip().lower()

        is_eo_creator = (
                current_user.role == UserRole.BPCL_ENGINEER
                and getattr(project, "created_by", None) == current_user.id
        )

        is_allowed_status = (
                status_name == "saved as draft"
                or status_name == "in progress"
                or status_name.startswith("sent for rework")
        )

        project.is_editable = is_eo_creator and is_allowed_status
        return project

    async def _load_documents(self, db: AsyncSession, proj: Project):
        """Loads and attaches document objects to the project with categorization."""
        try:
            # Use a savepoint so any DB error here rolls back only this nested unit,
            # leaving the outer transaction in a valid state for subsequent queries.
            async with db.begin_nested():
                result = await db.execute(
                    select(Document)
                    .where(Document.owner_type == "project")
                    .where(Document.owner_id == proj.id)
                    .where(Document.is_deleted == 0)
                )
                documents = result.scalars().all()

            peso_document = None
            categorized_docs = {
                'drawings': [],
                'survey_reports': [],
                'other': []
            }

            def normalize_category(key: str) -> str:
                import re
                s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', key)
                normalized = re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1).lower()
                return normalized

            project_doc_paths = proj.project_document_paths or {}
            logger.debug(f"Project {proj.id} raw project_document_paths: {project_doc_paths}")

            if isinstance(project_doc_paths, list):
                project_doc_paths = {'other': project_doc_paths}

            doc_category_map = {}
            for category, paths in project_doc_paths.items():
                normalized_category = normalize_category(category)
                logger.debug(f"Normalizing category '{category}' -> '{normalized_category}'")

                if normalized_category not in categorized_docs:
                    categorized_docs[normalized_category] = []

                if isinstance(paths, list):
                    for path in paths:
                        doc_category_map[path] = normalized_category
                        logger.debug(f"Mapped path '{path}' to category '{normalized_category}'")

            for doc in documents:
                # Skip documents with null file_key
                if not doc.file_key:
                    continue

                is_peso = False
                if proj.peso_doc_path:
                    is_peso = (
                            doc.file_key == proj.peso_doc_path or
                            doc.file_name == proj.peso_doc_path or
                            proj.peso_doc_path in doc.file_key or
                            doc.file_key.endswith(proj.peso_doc_path)
                    )

                if is_peso:
                    peso_document = doc
                    logger.debug(f"Matched PESO document: {doc.file_key}")
                else:
                    matched_category = None
                    for path, category in doc_category_map.items():
                        if (doc.file_key == path or
                                doc.file_name == path or
                                path in doc.file_key or
                                doc.file_key.endswith(path)):
                            matched_category = category
                            logger.debug(f"Matched document {doc.file_key} to category '{category}' via path '{path}'")
                            break

                    if matched_category:
                        categorized_docs[matched_category].append(doc)
                    else:
                        categorized_docs['other'].append(doc)
                        logger.debug(f"No category match for document {doc.file_key}, added to 'other'")

            logger.debug(f"Final categorized_docs keys: {list(categorized_docs.keys())}")
            for cat, docs in categorized_docs.items():
                logger.debug(f"Category '{cat}': {len(docs)} documents")

            if peso_document:
                proj.peso_document = DocumentOut.model_validate(peso_document)
            else:
                proj.peso_document = None

            converted_docs = {}
            for category, doc_list in categorized_docs.items():
                converted_docs[category] = [
                    DocumentOut.model_validate(doc) for doc in doc_list
                ]
            proj.project_documents = converted_docs

        except Exception as e:
            logger.error(f"Error loading documents for project {proj.id}: {str(e)}", exc_info=True)
            proj.peso_document = None
            proj.project_documents = {
                'drawings': [],
                'survey_reports': [],
                'other': []
            }

    async def _generate_project_id(self, db: AsyncSession, geo_area_id: int, asset_id: int) -> str:
        logger.debug("Generating project ID | geo_area_id=%s asset_id=%s", geo_area_id, asset_id)
        geo_area = await db.get(GeographicalArea, geo_area_id)
        asset = await db.get(Asset, asset_id)
        if not geo_area or not asset:
            logger.error("Invalid Geo Area or Asset ID | geo_area_id=%s asset_id=%s", geo_area_id, asset_id)
            raise ValueError("Invalid Geo Area or Asset ID.")

        asset_code = _get_asset_code(asset.asset_name)
        prefix = f"GAS-{geo_area.ga_area_code}-{asset_code}-"

        lock_key = (geo_area_id * 100_000) + asset_id
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})

        # Cast the numeric suffix to integer for correct ordering
        # handles 001...999...1000...9999 all correctly
        last_id = await db.scalar(
            select(self.model.project_id)
            .where(self.model.project_id.like(f"{prefix}%"))
            .order_by(
                func.cast(
                    func.split_part(self.model.project_id, '-', -1),
                    Integer
                ).desc()
            )
            .limit(1)
        )

        if last_id:
            try:
                next_number = int(last_id.split('-')[-1]) + 1
            except (ValueError, IndexError):
                logger.warning(f"Could not parse last project_id '{last_id}', starting from 1")
                next_number = 1
        else:
            next_number = 1

        new_project_id = f"{prefix}{str(next_number).zfill(3)}"
        logger.debug("Generated project ID: %s", new_project_id)
        return new_project_id

    async def _extract_labels_from_form_key(self, key: str) -> tuple[str, str | None]:
        base = key.split('[')[0]
        labels = re.findall(r"\[([^\]]+)\]", key)

        label = None
        for part in reversed(labels):
            if part.isdigit():
                continue
            part_unescaped = part.replace('\\"', '"').replace("\\'", "'").replace('\\\\', '\\')
            if (part_unescaped.startswith('"') and part_unescaped.endswith('"')) or (
                    part_unescaped.startswith("'") and part_unescaped.endswith("'")
            ):
                part_unescaped = part_unescaped[1:-1]
            label = part_unescaped.strip()
            break

        return base, label

    async def _process_multipart_files(self, request: Request) -> dict[str, list[UploadFile]]:
        files_by_label: dict[str, list[UploadFile]] = {}
        try:
            form = await request.form()
        except Exception:
            return files_by_label

        for k, v in form.multi_items():
            if not getattr(v, "filename", None):
                continue

            base, label = await self._extract_labels_from_form_key(k)
            if base.startswith("project_files"):
                if label == "peso_file":
                    files_by_label.setdefault("peso_doc_path", []).append(v)
                else:
                    files_by_label.setdefault(label or k, []).append(v)
            elif base.startswith("peso_file") or base == "peso_file":
                files_by_label.setdefault("peso_doc_path", []).append(v)

        return files_by_label

    def _collect_tm_reapproval_changes(self, db_obj: Project, update_data: dict) -> list[str]:
        changes: list[str] = []
        for field in self.TM_REAPPROVAL_TRIGGER_FIELDS:
            if field not in update_data:
                continue
            if field == "provisional_extended_target_date":
                old_value = self._extract_provisional_from_details(db_obj.project_details)
            else:
                old_value = getattr(db_obj, field, None)
            new_value = update_data[field]
            if old_value != new_value:
                changes.append(f"{field}: {old_value} -> {new_value}")
        return changes

    def _snapshot_project_for_history(self, project: Project) -> dict:
        details = (project.project_details or {}).copy()
        return {
            "demand_scm": int(float(project.demand_scm)) if project.demand_scm is not None else None,
            "contractor_id": project.contractor_id,
            "tpi_engineer_id": project.tpi_engineer_id,
            "supervisor_id": project.supervisor_id,
            "provisional_extended_target_date": self._extract_provisional_from_details(details),
            "planned_latitude": details.get("planned_latitude"),
            "planned_longitude": details.get("planned_longitude"),
            "is_peso_applicable": extract_peso_from_details(details, fallback_available=bool(project.peso_doc_path))[0],
            "is_peso_available": extract_peso_from_details(details, fallback_available=bool(project.peso_doc_path))[1],
            "peso_valid_upto": extract_peso_from_details(details, fallback_available=bool(project.peso_doc_path))[2],
            "peso_doc_path": project.peso_doc_path,
        }

    def _snapshot_peso_history(self, project: Optional[Project]) -> dict:
        if not project:
            return {
                "is_peso_available": False,
                "peso_valid_upto": None,
                "peso_doc_path": None,
            }

        details = (project.project_details or {}).copy()
        return {
            "is_peso_available": extract_peso_from_details(details, fallback_available=bool(project.peso_doc_path))[1],
            "peso_valid_upto": extract_peso_from_details(details, fallback_available=bool(project.peso_doc_path))[2],
            "peso_doc_path": project.peso_doc_path,
        }

    async def _cleanup_project_peso_document(self, db: AsyncSession, *, project: Project) -> bool:
        if not project.peso_doc_path:
            logger.debug("PESO cleanup skipped | project_id=%s no existing document", project.id)
            return False

        file_key = project.peso_doc_path
        logger.info("Deleting PESO document | project_id=%s file_key=%s", project.id, file_key)
        await documents_service.hard_delete(db, file_key)
        project.peso_doc_path = None
        await db.commit()
        logger.info("PESO document deleted | project_id=%s", project.id)
        return True

    async def _load_history_lookups(self, db: AsyncSession, before: dict, after: dict) -> dict[str, dict[int, str]]:
        """
        Fetches names and unique identifiers for contractors, TPIs, and supervisors
        to ensure history logs show readable values instead of raw database IDs.
        """
        def _to_int(value) -> Optional[int]:
            if value is None:
                return None
            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        contractor_ids: set[int] = set()
        tpi_ids: set[int] = set()
        supervisor_ids: set[int] = set()

        for field, id_set in {
            "contractor_id": contractor_ids,
            "tpi_engineer_id": tpi_ids,
            "supervisor_id": supervisor_ids,
        }.items():
            old_val = before.get(field)
            new_val = after.get(field)
            if old_val == new_val:
                continue
            old_id = _to_int(old_val)
            new_id = _to_int(new_val)
            if old_id is not None:
                id_set.add(old_id)
            if new_id is not None:
                id_set.add(new_id)

        contractor_lookup: dict[int, str] = {}
        if contractor_ids:
            result = await db.execute(
                select(Contractor.id, Contractor.contractor_name, Contractor.contractor_unique_id)
                .where(Contractor.id.in_(contractor_ids))
            )
            contractor_lookup = {row[0]: f"{row[1]} (ID: {row[2]})" for row in result.all()}

        tpi_lookup: dict[int, str] = {}
        if tpi_ids:
            result = await db.execute(
                select(TpiEngineer.id, TpiEngineer.engineer_name, TpiEngineer.tpi_unique_id)
                .where(TpiEngineer.id.in_(tpi_ids))
            )
            tpi_lookup = {row[0]: f"{row[1]} (ID: {row[2]})" for row in result.all()}

        supervisor_lookup: dict[int, str] = {}
        if supervisor_ids:
            result = await db.execute(
                select(Supervisor.id, Supervisor.full_name, Supervisor.supervisor_unique_id)
                .where(Supervisor.id.in_(supervisor_ids))
            )
            supervisor_lookup = {row[0]: f"{row[1]} (ID: {row[2]})" for row in result.all()}

        return {
            "contractor_id": contractor_lookup,
            "tpi_engineer_id": tpi_lookup,
            "supervisor_id": supervisor_lookup,
        }

    async def _make_readable(self, field: str, old_val, new_val, lookups: dict[str, dict[int, str]]) -> tuple[
        str | None, str | None]:
        def _to_int(value) -> Optional[int]:
            if value is None:
                return None
            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        def _lookup_name(lookup: dict[int, str], value) -> Optional[str]:
            if value is None:
                return None
            value_int = _to_int(value)
            if value_int is not None:
                return lookup.get(value_int, str(value))
            return str(value)

        if field == "contractor_id":
            contractor_lookup = lookups.get("contractor_id", {})
            return _lookup_name(contractor_lookup, old_val), _lookup_name(contractor_lookup, new_val)
        if field == "tpi_engineer_id":
            tpi_lookup = lookups.get("tpi_engineer_id", {})
            return _lookup_name(tpi_lookup, old_val), _lookup_name(tpi_lookup, new_val)
        if field == "supervisor_id":
            supervisor_lookup = lookups.get("supervisor_id", {})
            return _lookup_name(supervisor_lookup, old_val), _lookup_name(supervisor_lookup, new_val)
        if field == "demand_scm":
            return self._format_scmh_value(old_val), self._format_scmh_value(new_val)
        if field == "peso_doc_path":
            old_name = os.path.basename(old_val) if old_val else None
            new_name = os.path.basename(new_val) if new_val else None
            return old_name, new_name

        return (
            str(old_val) if old_val is not None else None,
            str(new_val) if new_val is not None else None,
        )

    @staticmethod
    def _extract_person_name_from_history_value(value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        marker = "(ID:"
        if marker in value:
            return value.split(marker, 1)[0].strip()
        return value.strip()

    @staticmethod
    def _extract_unique_id_from_history_value(value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        match = re.search(r"\(ID:\s*([^\)]+)\)", value)
        if match:
            return match.group(1).strip()
        return None

    @staticmethod
    def _format_assignment_history_value(field_name: str, value: Optional[str]) -> Optional[str]:
        assignment_fields = {"Contractor Assigned", "TPI Assigned"}
        if field_name in assignment_fields and value is None:
            return "Unassigned"
        return value

    @staticmethod
    def _extract_document_id_from_path(path: Optional[str]) -> Optional[str]:
        """Extract document ID from known download URL formats."""
        if not path:
            return None

        text = str(path).strip()
        match = re.search(r"/api/documents/download/(\d+)", text)
        if match:
            return match.group(1)

        return None

    @staticmethod
    def _ensure_assignment_value_has_id(
            field_name: str,
            value: Optional[str],
            contractor_unique_id_lookup: dict[str, str],
            tpi_unique_id_lookup: dict[str, str],
            supervisor_unique_id_lookup: dict[str, str],
    ) -> Optional[str]:
        assignment_fields = {"Contractor Assigned", "TPI Assigned"}
        if field_name not in assignment_fields:
            return value
        if value in (None, "Unassigned"):
            return value
        if ProjectService._extract_unique_id_from_history_value(value):
            return value

        name = ProjectService._extract_person_name_from_history_value(value)
        if not name:
            return value

        if field_name == "Contractor Assigned":
            unique_id = contractor_unique_id_lookup.get(name)
        elif field_name == "TPI Assigned":
            unique_id = tpi_unique_id_lookup.get(name)
        else:
            unique_id = supervisor_unique_id_lookup.get(name)

        if not unique_id:
            return value
        return f"{name} (ID: {unique_id})"

    async def _add_unified_edit_history(
            self,
            db: AsyncSession,
            *,
            project_id: int,
            actor_id: int,
            before: dict,
            after: dict,
    ) -> None:
        """
        Records changes to tracked project fields into the audit trail,
        partitioning supervisor assignments into a dedicated history type.
        """
        logger.debug(
            "PROJECT_EDIT_HISTORY | project_id=%s actor_id=%s", project_id, actor_id
        )
        lookups = await self._load_history_lookups(db, before, after)
        recorded_fields: list[str] = []

        for field, ui_label in self.TRACKED_EDIT_FIELDS.items():
            old_val = before.get(field)
            new_val = after.get(field)
            if old_val == new_val:
                continue

            readable_old, readable_new = await self._make_readable(field, old_val, new_val, lookups)

            # Change: Dynamic history type assignment based on the field name
            history_category = self.SUPERVISOR_HISTORY_TYPE if field == "supervisor_id" else self.PROJECT_HISTORY_TYPE

            db.add(
                ProjectEditHistory(
                    project_id=project_id,
                    history_type=history_category,
                    field_name=ui_label,
                    previous_value=readable_old,
                    updated_value=readable_new,
                    updated_by_id=actor_id,
                )
            )
            recorded_fields.append(field)

        if recorded_fields:
            logger.info(
                "PROJECT_EDIT_HISTORY_RECORDED | project_id=%s actor_id=%s changed_fields=%s",
                project_id, actor_id, recorded_fields,
            )
        else:
            logger.debug(
                "PROJECT_EDIT_HISTORY | project_id=%s no tracked fields changed", project_id
            )

    async def _add_peso_edit_history(
            self,
            db: AsyncSession,
            *,
            project_id: int,
            actor_id: int,
            before: dict,
            after: dict,
    ) -> None:
        logger.debug(
            "PESO_EDIT_HISTORY | project_id=%s actor_id=%s", project_id, actor_id
        )
        old_validity = before.get("peso_valid_upto")
        new_validity = after.get("peso_valid_upto")
        old_document = before.get("peso_doc_path")
        new_document = after.get("peso_doc_path")

        if old_validity == new_validity and old_document == new_document:
            logger.debug(
                "PESO_EDIT_HISTORY | project_id=%s no PESO changes detected, skipping", project_id
            )
            return

        logger.info(
            "PESO_EDIT_HISTORY_RECORDED | project_id=%s actor_id=%s validity_changed=%s document_changed=%s",
            project_id, actor_id, old_validity != new_validity, old_document != new_document,
        )
        db.add(
            ProjectEditHistory(
                project_id=project_id,
                history_type=self.PESO_HISTORY_TYPE,
                field_name="PESO Approval Document",
                previous_value=str(old_validity) if old_validity is not None else None,
                updated_value=str(new_validity) if new_validity is not None else None,
                previous_document_path=old_document,
                updated_document_path=new_document,
                updated_by_id=actor_id,
            )
        )

    async def _add_tm_reapproval_history_comment(
            self,
            db: AsyncSession,
            *,
            project_id: int,
            actor_id: int,
            changes: list[str],
    ) -> None:
        if not changes:
            return

        logger.info(
            "TM_REAPPROVAL_COMMENT | project_id=%s actor_id=%s changed_fields=%s",
            project_id, actor_id, changes,
        )

        comment_text = "Project updated post TM approval. Resubmitted to TM. Changes: " + "; ".join(changes)
        await comment_service.create(
            db,
            actor_id=actor_id,
            obj_in=CommentCreate(
                text=comment_text,
                owner_type="project",
                owner_id=project_id,
            ),
        )

    async def parse_create_request(
            self,
            request: Request,
    ) -> tuple[schemas.ProjectCreate, dict[str, list[UploadFile]], bool]:
        content_type = request.headers.get("content-type", "").lower()
        is_multipart = "multipart/form-data" in content_type
        files_by_label: dict[str, list[UploadFile]] = {}

        if is_multipart:
            try:
                form = await request.form()

                project_name = form.get("project_name")
                asset_id_str = form.get("asset_id")
                asset_id = int(asset_id_str) if asset_id_str else None
                geo_area_id_str = form.get("geo_area_id")
                geo_area_id = int(geo_area_id_str) if geo_area_id_str else None
                is_final_submit_val = form.get("is_final_submit", "false")
                if isinstance(is_final_submit_val, str):
                    is_final_submit = is_final_submit_val.lower() in ("true", "1", "yes")
                else:
                    is_final_submit = bool(is_final_submit_val)

                street_address = form.get("street_address")
                city = form.get("city")
                state = form.get("state")
                pincode = form.get("pincode")
                planned_latitude_str = form.get("planned_latitude")
                planned_latitude = float(planned_latitude_str) if planned_latitude_str else None
                planned_longitude_str = form.get("planned_longitude")
                planned_longitude = float(planned_longitude_str) if planned_longitude_str else None
                demand_scm_str = form.get("demand_scm")
                demand_scm = float(demand_scm_str) if demand_scm_str else None
                contractor_id_str = form.get("contractor_id")
                contractor_id = int(contractor_id_str) if contractor_id_str else None
                supervisor_id_str = form.get("supervisor_id")
                supervisor_id = int(supervisor_id_str) if supervisor_id_str else None
                tpi_engineer_id_str = form.get("tpi_engineer_id")
                tpi_engineer_id = int(tpi_engineer_id_str) if tpi_engineer_id_str else None
                is_peso_applicable = None
                if "is_peso_applicable" in form:
                    is_peso_applicable_val = form.get("is_peso_applicable")
                    if isinstance(is_peso_applicable_val, str):
                        is_peso_applicable = is_peso_applicable_val.lower() in ("true", "1", "yes")
                    else:
                        is_peso_applicable = bool(is_peso_applicable_val)
                is_peso_available = None
                if "is_peso_available" in form:
                    is_peso_available_val = form.get("is_peso_available")
                    if isinstance(is_peso_available_val, str):
                        is_peso_available = is_peso_available_val.lower() in ("true", "1", "yes")
                    else:
                        is_peso_available = bool(is_peso_available_val)
                peso_valid_upto = None
                if "peso_valid_upto" in form:
                    peso_valid_upto_str = form.get("peso_valid_upto")
                    peso_valid_upto = date.fromisoformat(peso_valid_upto_str) if peso_valid_upto_str else None

                start_date_str = form.get("start_date")
                start_date = date.fromisoformat(start_date_str) if start_date_str else None
                target_date_str = form.get("target_date")
                target_date = date.fromisoformat(target_date_str) if target_date_str else None
                provisional_extended_target_date_str = form.get("provisional_extended_target_date")
                provisional_extended_target_date = (
                    date.fromisoformat(provisional_extended_target_date_str)
                    if provisional_extended_target_date_str
                    else None
                )
                area_name = form.get("area_name")
                remarks = form.get("remarks")

                project_details = {}
                project_details_str = form.get("project_details")
                if project_details_str:
                    try:
                        if isinstance(project_details_str, bytes):
                            project_details_str = project_details_str.decode('utf-8', errors='replace')
                        project_details = json.loads(project_details_str)
                    except (json.JSONDecodeError, UnicodeDecodeError) as e:
                        logger.warning(f"Failed to parse project_details as JSON: {str(e)}")

                files_by_label = await self._process_multipart_files(request)
                for file_list in files_by_label.values():
                    for file_obj in file_list:
                        validate_file(file_obj)

            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"Error parsing multipart form: {str(e)}")
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid multipart form data")
        else:
            try:
                body_data = await request.json()
                project_name = body_data.get("project_name")
                asset_id = body_data.get("asset_id")
                geo_area_id = body_data.get("geo_area_id")
                is_final_submit = body_data.get("is_final_submit", False)
                street_address = body_data.get("street_address")
                city = body_data.get("city")
                state = body_data.get("state")
                pincode = body_data.get("pincode")
                planned_latitude = body_data.get("planned_latitude")
                planned_longitude = body_data.get("planned_longitude")
                demand_scm = body_data.get("demand_scm")
                contractor_id_val = body_data.get("contractor_id")
                contractor_id = int(contractor_id_val) if contractor_id_val else None
                supervisor_id_val = body_data.get("supervisor_id")
                supervisor_id = int(supervisor_id_val) if supervisor_id_val else None
                tpi_engineer_id_val = body_data.get("tpi_engineer_id")
                tpi_engineer_id = int(tpi_engineer_id_val) if tpi_engineer_id_val else None
                is_peso_applicable = body_data.get("is_peso_applicable") if "is_peso_applicable" in body_data else None
                is_peso_available = body_data.get("is_peso_available") if "is_peso_available" in body_data else None
                peso_valid_upto = None
                if "peso_valid_upto" in body_data:
                    peso_valid_upto_str = body_data.get("peso_valid_upto")
                    peso_valid_upto = date.fromisoformat(peso_valid_upto_str) if peso_valid_upto_str else None
                project_details = body_data.get("project_details", {})
                start_date_str = body_data.get("start_date")
                start_date = date.fromisoformat(start_date_str) if start_date_str else None
                target_date_str = body_data.get("target_date")
                target_date = date.fromisoformat(target_date_str) if target_date_str else None
                provisional_extended_target_date_str = body_data.get("provisional_extended_target_date")
                provisional_extended_target_date = (
                    date.fromisoformat(provisional_extended_target_date_str)
                    if provisional_extended_target_date_str
                    else None
                )
                area_name = body_data.get("area_name")
                remarks = body_data.get("remarks")
            except json.JSONDecodeError as e:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid JSON body: {str(e)}")

        payload = schemas.ProjectCreate(
            project_name=project_name,
            asset_id=asset_id,
            geo_area_id=geo_area_id,
            is_final_submit=is_final_submit,
            street_address=street_address,
            city=city,
            state=state,
            pincode=pincode,
            planned_latitude=planned_latitude,
            planned_longitude=planned_longitude,
            demand_scm=demand_scm,
            provisional_extended_target_date=provisional_extended_target_date,
            contractor_id=contractor_id,
            supervisor_id=supervisor_id,
            tpi_engineer_id=tpi_engineer_id,
            is_peso_applicable=is_peso_applicable,
            is_peso_available=is_peso_available,
            peso_valid_upto=peso_valid_upto,
            project_details=project_details,
            start_date=start_date,
            target_date=target_date,
            area_name=area_name,
            remarks=remarks,
        )
        return payload, files_by_label, is_multipart

    async def parse_update_request(
            self,
            request: Request,
    ) -> tuple[schemas.ProjectUpdate, dict[str, list[UploadFile]], bool]:
        content_type = request.headers.get("content-type", "").lower()
        is_multipart = "multipart/form-data" in content_type
        files_by_label: dict[str, list[UploadFile]] = {}
        payload_data: dict = {}

        if is_multipart:
            try:
                form = await request.form()

                if "project_name" in form:
                    payload_data["project_name"] = form.get("project_name")
                if "asset_id" in form:
                    asset_id_str = form.get("asset_id")
                    payload_data["asset_id"] = int(asset_id_str) if asset_id_str else None
                if "geo_area_id" in form:
                    geo_area_id_str = form.get("geo_area_id")
                    payload_data["geo_area_id"] = int(geo_area_id_str) if geo_area_id_str else None
                if "is_final_submit" in form:
                    is_final_submit_val = form.get("is_final_submit")
                    if isinstance(is_final_submit_val, str):
                        payload_data["is_final_submit"] = is_final_submit_val.lower() in ("true", "1", "yes")
                    else:
                        payload_data["is_final_submit"] = bool(is_final_submit_val)
                if "street_address" in form:
                    payload_data["street_address"] = form.get("street_address")
                if "city" in form:
                    payload_data["city"] = form.get("city")
                if "state" in form:
                    payload_data["state"] = form.get("state")
                if "pincode" in form:
                    payload_data["pincode"] = form.get("pincode")
                if "planned_latitude" in form:
                    planned_latitude_str = form.get("planned_latitude")
                    payload_data["planned_latitude"] = float(planned_latitude_str) if planned_latitude_str else None
                if "planned_longitude" in form:
                    planned_longitude_str = form.get("planned_longitude")
                    payload_data["planned_longitude"] = float(planned_longitude_str) if planned_longitude_str else None
                if "demand_scm" in form:
                    demand_scm_str = form.get("demand_scm")
                    payload_data["demand_scm"] = float(demand_scm_str) if demand_scm_str else None
                if "contractor_id" in form:
                    contractor_id_str = form.get("contractor_id", "").strip()
                    payload_data["contractor_id"] = int(contractor_id_str) if contractor_id_str else None
                if "supervisor_id" in form:
                    supervisor_id_str = form.get("supervisor_id")
                    payload_data["supervisor_id"] = int(supervisor_id_str) if supervisor_id_str else None
                if "tpi_engineer_id" in form:
                    tpi_engineer_id_str = form.get("tpi_engineer_id")
                    payload_data["tpi_engineer_id"] = int(tpi_engineer_id_str) if tpi_engineer_id_str else None
                if "start_date" in form:
                    start_date_str = form.get("start_date")
                    payload_data["start_date"] = date.fromisoformat(start_date_str) if start_date_str else None
                if "target_date" in form:
                    target_date_str = form.get("target_date")
                    payload_data["target_date"] = date.fromisoformat(target_date_str) if target_date_str else None
                if "provisional_extended_target_date" in form:
                    provisional_extended_target_date_str = form.get("provisional_extended_target_date")
                    payload_data["provisional_extended_target_date"] = (
                        date.fromisoformat(provisional_extended_target_date_str)
                        if provisional_extended_target_date_str
                        else None
                    )
                if "is_peso_applicable" in form:
                    is_peso_applicable_val = form.get("is_peso_applicable")
                    if isinstance(is_peso_applicable_val, str):
                        payload_data["is_peso_applicable"] = is_peso_applicable_val.lower() in ("true", "1", "yes")
                    else:
                        payload_data["is_peso_applicable"] = bool(is_peso_applicable_val)
                if "is_peso_available" in form:
                    is_peso_available_val = form.get("is_peso_available")
                    if isinstance(is_peso_available_val, str):
                        payload_data["is_peso_available"] = is_peso_available_val.lower() in ("true", "1", "yes")
                    else:
                        payload_data["is_peso_available"] = bool(is_peso_available_val)
                if "peso_valid_upto" in form:
                    peso_valid_upto_str = form.get("peso_valid_upto")
                    payload_data["peso_valid_upto"] = date.fromisoformat(
                        peso_valid_upto_str) if peso_valid_upto_str else None
                if "area_name" in form:
                    payload_data["area_name"] = form.get("area_name")
                if "remarks" in form:
                    payload_data["remarks"] = form.get("remarks")
                elif "remark" in form:
                    payload_data["remarks"] = form.get("remark")
                if "project_details" in form:
                    project_details_str = form.get("project_details")
                    if project_details_str:
                        try:
                            if isinstance(project_details_str, bytes):
                                project_details_str = project_details_str.decode('utf-8', errors='replace')
                            payload_data["project_details"] = json.loads(project_details_str)
                        except (json.JSONDecodeError, UnicodeDecodeError) as e:
                            logger.warning(f"Failed to parse project_details as JSON: {str(e)}")

                files_by_label = await self._process_multipart_files(request)
                for file_list in files_by_label.values():
                    for file_obj in file_list:
                        validate_file(file_obj)

            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"Error parsing multipart form: {str(e)}")
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid multipart form data")
        else:
            try:
                body_data = await request.json()
                if "project_name" in body_data:
                    payload_data["project_name"] = body_data["project_name"]
                if "asset_id" in body_data:
                    payload_data["asset_id"] = body_data["asset_id"]
                if "geo_area_id" in body_data:
                    payload_data["geo_area_id"] = body_data["geo_area_id"]
                if "is_final_submit" in body_data:
                    payload_data["is_final_submit"] = body_data["is_final_submit"]
                if "street_address" in body_data:
                    payload_data["street_address"] = body_data["street_address"]
                if "city" in body_data:
                    payload_data["city"] = body_data["city"]
                if "state" in body_data:
                    payload_data["state"] = body_data["state"]
                if "pincode" in body_data:
                    payload_data["pincode"] = body_data["pincode"]
                if "planned_latitude" in body_data:
                    payload_data["planned_latitude"] = body_data["planned_latitude"]
                if "planned_longitude" in body_data:
                    payload_data["planned_longitude"] = body_data["planned_longitude"]
                if "demand_scm" in body_data:
                    payload_data["demand_scm"] = body_data["demand_scm"]
                if "contractor_id" in body_data:
                    contractor_id_val = body_data["contractor_id"]
                    payload_data["contractor_id"] = int(contractor_id_val) if contractor_id_val else None
                if "supervisor_id" in body_data:
                    supervisor_id_val = body_data["supervisor_id"]
                    payload_data["supervisor_id"] = int(supervisor_id_val) if supervisor_id_val else None
                if "tpi_engineer_id" in body_data:
                    tpi_engineer_id_val = body_data["tpi_engineer_id"]
                    payload_data["tpi_engineer_id"] = int(tpi_engineer_id_val) if tpi_engineer_id_val else None
                if "start_date" in body_data:
                    start_date_str = body_data["start_date"]
                    payload_data["start_date"] = date.fromisoformat(start_date_str) if start_date_str else None
                if "target_date" in body_data:
                    target_date_str = body_data["target_date"]
                    payload_data["target_date"] = date.fromisoformat(target_date_str) if target_date_str else None
                if "provisional_extended_target_date" in body_data:
                    provisional_extended_target_date_str = body_data["provisional_extended_target_date"]
                    payload_data["provisional_extended_target_date"] = (
                        date.fromisoformat(provisional_extended_target_date_str)
                        if provisional_extended_target_date_str
                        else None
                    )
                if "is_peso_applicable" in body_data:
                    payload_data["is_peso_applicable"] = body_data["is_peso_applicable"]
                if "is_peso_available" in body_data:
                    payload_data["is_peso_available"] = body_data["is_peso_available"]
                if "peso_valid_upto" in body_data:
                    peso_valid_upto_str = body_data["peso_valid_upto"]
                    payload_data["peso_valid_upto"] = date.fromisoformat(
                        peso_valid_upto_str) if peso_valid_upto_str else None
                if "project_details" in body_data:
                    payload_data["project_details"] = body_data["project_details"]
                if "remarks" in body_data:
                    payload_data["remarks"] = body_data["remarks"]
                elif "remark" in body_data:
                    payload_data["remarks"] = body_data["remark"]
                if "area_name" in body_data:
                    payload_data["area_name"] = body_data["area_name"]
            except json.JSONDecodeError as e:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid JSON body: {str(e)}")

        return schemas.ProjectUpdate(**payload_data), files_by_label, is_multipart

    async def upload_project_files(
            self,
            db: AsyncSession,
            *,
            project_id: int,
            project_id_str: str,
            files_by_label: dict[str, list[UploadFile]],
            actor_id: int,
            operation: str,
            peso_history_before: Optional[dict] = None,
    ) -> None:
        logger.info(
            "FILE_UPLOAD_START | project_id=%s operation=%s file_labels=%s",
            project_id, operation, sorted((files_by_label or {}).keys()),
        )
        project = await db.get(Project, project_id)
        if not project:
            logger.error("FILE_UPLOAD_FAIL | project_id=%s not found", project_id)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        current_is_peso, current_is_peso_available, _ = extract_peso_from_details(
            project.project_details,
            fallback_available=bool(project.peso_doc_path),
        )

        if (not current_is_peso or not current_is_peso_available) and project.peso_doc_path:
            logger.info(
                "FILE_UPLOAD | project_id=%s PESO no longer applicable/available — cleaning up existing document",
                project_id,
            )
            await self._cleanup_project_peso_document(db, project=project)
            await db.refresh(project)

        if current_is_peso and current_is_peso_available and files_by_label.get("peso_doc_path"):
            peso_file_obj = files_by_label["peso_doc_path"][0]
            try:
                await documents_service.upload_and_automate_bulk(
                    db,
                    files_with_labels=[("peso_doc_path", peso_file_obj)],
                    doc_type="common",
                    project_id=project_id_str,
                    site_id=None,
                    owner_type="project",
                    owner_id=project_id,
                    target_column=None,
                    actor_id=actor_id,
                )
                await db.commit()
                await db.refresh(project)
            except HTTPException:
                await db.rollback()
                raise
            except Exception as e:
                await db.rollback()
                logger.error(f"PESO document upload failed for project {project_id}: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Project {operation} but PESO document upload failed: {str(e)}",
                )

        project_groups = {lbl: lst for lbl, lst in files_by_label.items() if lbl != "peso_doc_path"}
        if project_groups:
            project_files_with_labels = []
            for lbl, lst in project_groups.items():
                for f in lst:
                    project_files_with_labels.append((lbl, f))

            try:
                await documents_service.upload_and_automate_bulk(
                    db,
                    files_with_labels=project_files_with_labels,
                    doc_type="common",
                    project_id=project_id_str,
                    site_id=None,
                    owner_type="project",
                    owner_id=project_id,
                    target_column="project_document_paths",
                    actor_id=actor_id,
                )
                await db.commit()
            except HTTPException:
                await db.rollback()
                raise
            except Exception as e:
                await db.rollback()
                logger.error(f"Project document upload failed for project {project_id}: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Project {operation} but project document upload failed: {str(e)}",
                )

        logger.info("FILE_UPLOAD_COMPLETE | project_id=%s operation=%s", project_id, operation)

        if peso_history_before is not None:
            project = await db.get(Project, project_id)
            if project is not None:
                after_snapshot = self._snapshot_peso_history(project)
                await self._add_peso_edit_history(
                    db,
                    project_id=project_id,
                    actor_id=actor_id,
                    before=peso_history_before,
                    after=after_snapshot,
                )
                await db.commit()

    async def create_project(self, db: AsyncSession, *, obj_in: ProjectCreate, actor_id: int) -> Project:
        """
        Creates a project and its initial site (for DRS) in a single atomic transaction.
        Handles dynamic ID generation, KM summation for Steel, and manual area naming.
        """
        logger.info(f"Initiating creation for project: {obj_in.project_name} (User: {actor_id})")

        try:
            asset = await db.get(Asset, obj_in.asset_id)
            if not asset:
                raise ValueError(f"Asset with ID {obj_in.asset_id} does not exist.")

            if obj_in.is_final_submit:
                if not obj_in.contractor_id:
                    raise HTTPException(status_code=400, detail="Please assign a contractor before submitting.")
                if not obj_in.tpi_engineer_id:
                    raise HTTPException(status_code=400, detail="Please assign a TPI before submitting.")

            project_id_str = await self._generate_project_id(db, obj_in.geo_area_id, obj_in.asset_id)
            is_steel = _get_asset_code(asset.asset_name) == "STEEL"
            effective_create_is_peso, effective_create_is_peso_available, effective_create_peso_valid_upto = resolve_create_peso_state(
                obj_in)

            validate_demand_scm(obj_in.demand_scm)

            create_data = {
                "project_name": obj_in.project_name,
                "asset_id": obj_in.asset_id,
                "geo_area_id": obj_in.geo_area_id,
                "area_name": obj_in.area_name,
                "start_date": obj_in.start_date,
                "target_date": obj_in.target_date,
                "project_id": project_id_str,
                "contractor_id": obj_in.contractor_id,
                "tpi_engineer_id": obj_in.tpi_engineer_id,
                "supervisor_id": obj_in.supervisor_id,
                "created_by": actor_id,
                "status_id": 14 if obj_in.is_final_submit else 3
            }

            if is_steel:
                # Validate Steel project_details using Pydantic schema — clean 422 on bad input
                validated = validate_steel_project_details(obj_in.project_details)

                details = validated.model_dump(mode="json")
                details = self._apply_provisional_to_details(
                    details,
                    provisional_extended_target_date=obj_in.provisional_extended_target_date,
                )
                details = apply_peso_to_details(
                    details,
                    is_peso_applicable=effective_create_is_peso,
                    is_peso_available=effective_create_is_peso_available,
                    peso_valid_upto=effective_create_peso_valid_upto,
                )
                segments = validated.pipeline_segments or []
                total_len = round(sum(s.length_km for s in segments), 3)
                details["total_target_length"] = total_len
                create_data["project_details"] = details

            else:
                # DRS — validate incoming details via schema and persist validated JSON.
                # Keep backward compatibility by falling back to flat fields when details are omitted.
                drs_payload = (obj_in.project_details or {}).copy()
                top_level_drs = {
                    "street_address": obj_in.street_address,
                    "city": obj_in.city,
                    "state": obj_in.state,
                    "pincode": obj_in.pincode,
                    "demand_scm": obj_in.demand_scm,
                    "provisional_extended_target_date": obj_in.provisional_extended_target_date,
                    "planned_latitude": obj_in.planned_latitude,
                    "planned_longitude": obj_in.planned_longitude,
                }
                for key, value in top_level_drs.items():
                    if value is not None:
                        drs_payload[key] = value

                if not drs_payload:
                    drs_payload = {
                        "asset_type": "DRS",
                        **top_level_drs,
                    }

                validated_drs = validate_drs_project_details(drs_payload)

                drs_details = validated_drs.model_dump(mode="json")
                drs_details = self._apply_provisional_to_details(
                    drs_details,
                    provisional_extended_target_date=obj_in.provisional_extended_target_date,
                )
                drs_details = apply_peso_to_details(
                    drs_details,
                    is_peso_applicable=effective_create_is_peso,
                    is_peso_available=effective_create_is_peso_available,
                    peso_valid_upto=effective_create_peso_valid_upto,
                )

                # Mirror key DRS details on flat columns for existing flows/querying.
                create_data.update({
                    "street_address": drs_details.get("street_address"),
                    "city": drs_details.get("city"),
                    "state": drs_details.get("state"),
                    "pincode": drs_details.get("pincode"),
                    "demand_scm": drs_details.get("demand_scm"),
                })
                create_data["project_details"] = drs_details

            new_project = self.model(**create_data)
            db.add(new_project)
            await db.flush()

            if "DRS" in asset.asset_name.upper():
                db.add(Site(
                    project_id=new_project.id,
                    site_id=f"{new_project.project_id}-001",
                    site_name=f"{new_project.project_name}",
                    geo_area_id=new_project.geo_area_id,
                    status_id=1,
                    created_by=actor_id,
                    start_date=new_project.start_date,
                    target_date=new_project.target_date
                ))

            await db.commit()
            logger.info(f"Project created and committed: {new_project.project_id}")

            await self._send_project_creation_notification(db, new_project, actor_id)

            if obj_in.remarks:
                await db.flush()
                history = await comment_service.get_for_owner(db, owner_type="project", owner_id=new_project.id)
                create_new = True
                if history:
                    last = history[-1]
                    if last.created_by == actor_id:
                        last.text = obj_in.remarks
                        last.updated_by = actor_id
                        create_new = False
                    elif last.text == obj_in.remarks and last.created_by == actor_id:
                        create_new = False

                if create_new:
                    await comment_service.create(
                        db,
                        actor_id=actor_id,
                        obj_in=CommentCreate(
                            text=obj_in.remarks,
                            owner_type="project",
                            owner_id=new_project.id
                        )
                    )

            return await self.get_project_with_status(db, pk_id=new_project.id)

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            logger.error(f"Failed to create project '{obj_in.project_name}': {str(e)}", exc_info=True)
            raise e

    async def _sync_equipment_drs_capacity_from_project(
            self,
            db: AsyncSession,
            *,
            project_id: int,
            new_demand_scm: Optional[float] = None,
            old_demand_scm: Optional[float] = None,
    ) -> int:
        """
        Synchronizes equipment DRS capacity to match the project's demand_scm.
        Called when project demand_scm changes to keep equipment records in sync.
        Handles both:
        1. Legacy Equipment table records (drs_capacity_scmh column)
        2. New SiteActivity JSON-based equipment records (activity_details.drs_capacity)

        Args:
            db: Database session
            project_id: Project ID to sync equipment for
            new_demand_scm: New DRS capacity value (from updated project)
            old_demand_scm: Old DRS capacity value (from before update)

        Returns:
            Number of equipment records updated
        """
        # Only sync if demand_scm actually changed
        if new_demand_scm is None or (old_demand_scm is not None and new_demand_scm == old_demand_scm):
            logger.debug(f"PROJECT_DRS_SYNC | project_id={project_id} | No change in demand_scm, skipping sync")
            return 0

        new_drs_capacity = int(new_demand_scm) if new_demand_scm else 0

        logger.info(
            f"PROJECT_DRS_SYNC | project_id={project_id} | "
            f"Syncing equipment DRS capacity: {old_demand_scm} → {new_demand_scm}"
        )

        total_rows_affected = 0

        try:
            # 1. Sync legacy Equipment table records
            update_stmt = (
                update(Equipment)
                .where(
                    Equipment.site_id.in_(
                        select(Site.id).where(
                            Site.project_id == project_id,
                            Site.is_deleted == 0,
                        )
                    ),
                    Equipment.is_deleted == 0,
                )
                .values(drs_capacity_scmh=new_drs_capacity)
            )
            result = await db.execute(update_stmt)
            legacy_rows = result.rowcount or 0
            total_rows_affected += legacy_rows

            if legacy_rows > 0:
                logger.info(
                    f"PROJECT_DRS_SYNC | project_id={project_id} | "
                    f"Updated {legacy_rows} legacy Equipment records"
                )

            # 2. Sync SiteActivity JSON-based equipment records (new flow)
            from app.modules.activities.models import SiteActivity, MasterActivity

            # Fetch all SiteActivity equipment records for this project's sites
            site_activities = await db.execute(
                select(SiteActivity)
                .join(MasterActivity, MasterActivity.id == SiteActivity.master_activity_id)
                .join(Site, Site.id == SiteActivity.site_id)
                .where(
                    Site.project_id == project_id,
                    SiteActivity.is_deleted == 0,
                    Site.is_deleted == 0,
                    MasterActivity.name.ilike("equipment%"),
                )
            )
            site_activity_records = site_activities.scalars().all()

            if site_activity_records:
                logger.info(
                    f"PROJECT_DRS_SYNC | project_id={project_id} | "
                    f"Found {len(site_activity_records)} SiteActivity equipment records to sync"
                )

                # Update each SiteActivity record's activity_details JSON
                for site_activity in site_activity_records:
                    if site_activity.activity_details is None:
                        site_activity.activity_details = {}

                    # Update drs_capacity in the activity_details JSON
                    site_activity.activity_details["drs_capacity"] = new_drs_capacity

                await db.flush()
                total_rows_affected += len(site_activity_records)

                logger.info(
                    f"PROJECT_DRS_SYNC | project_id={project_id} | "
                    f"Updated {len(site_activity_records)} SiteActivity equipment records"
                )

            logger.info(
                f"PROJECT_DRS_SYNC | project_id={project_id} | "
                f"Total: Updated {total_rows_affected} equipment records with new DRS capacity {new_drs_capacity}"
            )

            return total_rows_affected

        except Exception as e:
            logger.error(
                f"PROJECT_DRS_SYNC | project_id={project_id} | "
                f"Error syncing equipment DRS capacity: {str(e)}",
                exc_info=True
            )
            raise

    async def update(self, db: AsyncSession, *, db_obj: Project, obj_in: ProjectUpdate, actor_id: int) -> Project:
        """
        Updates project attributes, handles asset-specific calculations, and manages Draft/Submitted status transitions.
        """
        logger.info(f"Project Update: User {actor_id} modifying Project ID {db_obj.id}")
        project_pk = db_obj.__dict__.get("id")
        project_code = db_obj.__dict__.get("project_id")
        try:
            before_snapshot = self._snapshot_project_for_history(db_obj)
            was_tm_approved = self._tm_approved_once(db_obj.project_details)
            update_data = obj_in.model_dump(exclude_unset=True)
            is_final_submit = update_data.pop("is_final_submit", False)
            old_status_id = db_obj.status_id
            # Capture old demand_scm before update (for DRS capacity sync to equipment)
            old_demand_scm = float(db_obj.demand_scm) if db_obj.demand_scm else None
            old_contractor_id: Optional[int] = db_obj.contractor_id
            old_tpi_engineer_id: Optional[int] = db_obj.tpi_engineer_id
            old_supervisor_id: Optional[int] = db_obj.supervisor_id
            tm_reapproval_changes = self._collect_tm_reapproval_changes(db_obj, update_data)

            if old_status_id == 10 and tm_reapproval_changes:
                raise HTTPException(
                    status_code=400,
                    detail="Project is closed and tracked assignment/target fields cannot be edited.",
                )

            logger.debug(f"Validating rework resubmission for Project ID {project_pk} with data: {update_data}")
            await assert_rework_resubmission_valid(
                db,
                old_status_id=db_obj.status_id,
                is_final_submit=is_final_submit,
                obj_in_remarks=obj_in.remarks,
                db_obj=db_obj,
                update_data=update_data,
                owner_type="project",
                owner_id=db_obj.id,
            )
            logger.debug(f"Rework resubmission validation passed for Project ID {project_pk}")

            # When resubmitting after rework (status 6 → 14), require actual changes.
            # All comparisons happen here before any mutation is applied to db_obj.
            if db_obj.status_id == 6 and is_final_submit:
                any_field_changed = any(
                    hasattr(db_obj, field) and getattr(db_obj, field) != value
                    for field, value in update_data.items()
                )
                if not any_field_changed:
                    if not obj_in.remarks:
                        raise HTTPException(
                            400,
                            "No changes detected. Please update the project before resubmitting after rework."
                        )
                    remark_history = await comment_service.get_for_owner(
                        db, owner_type="project", owner_id=db_obj.id
                    )
                    if remark_history and remark_history[-1].text == obj_in.remarks:
                        raise HTTPException(
                            400,
                            "No changes detected. Please update the project before resubmitting after rework."
                        )

            asset = await db.get(Asset, db_obj.asset_id)
            is_steel = _get_asset_code(asset.asset_name) == "STEEL" if asset else False
            contractor_changed = (
                    not is_steel
                    and "contractor_id" in update_data
                    and update_data["contractor_id"] != db_obj.contractor_id
            )

            if contractor_changed:
                # A supervisor belongs to the assigned contractor. If EO changes contractor,
                # default to unassigned unless caller explicitly provides supervisor_id in this update.
                if "supervisor_id" not in update_data:
                    update_data["supervisor_id"] = None

            if is_steel:
                if "project_details" in update_data:
                    incoming_raw = update_data.pop("project_details") or {}

                    # Validate incoming Steel project_details — clean 422 on bad input
                    validated = validate_steel_project_details(incoming_raw)

                    incoming_details = validated.model_dump(mode="json")

                    # Recalculate total_target_length if pipeline_segments provided
                    segments = validated.pipeline_segments or []
                    if segments:
                        total_len = round(sum(s.length_km for s in segments), 3)
                        incoming_details["total_target_length"] = total_len

                    # Merge with existing details — preserves fields not sent in this update
                    existing_details = (db_obj.project_details or {}).copy()
                    existing_details.update(incoming_details)
                    if "provisional_extended_target_date" in incoming_raw:
                        incoming_provisional = self._extract_provisional_from_details(incoming_raw)
                        existing_details = self._apply_provisional_to_details(
                            existing_details,
                            provisional_extended_target_date=incoming_provisional,
                        )
                    if "is_peso_applicable" in incoming_raw or "is_peso_available" in incoming_raw or "peso_valid_upto" in incoming_raw:
                        incoming_is_peso, incoming_is_peso_available, incoming_valid_upto = extract_peso_from_details(
                            incoming_raw)
                        existing_details = apply_peso_to_details(
                            existing_details,
                            is_peso_applicable=incoming_is_peso if "is_peso_applicable" in incoming_raw else None,
                            is_peso_available=incoming_is_peso_available if "is_peso_available" in incoming_raw else None,
                            peso_valid_upto=incoming_valid_upto if "peso_valid_upto" in incoming_raw else None,
                            clear_valid_upto_if_none=(
                                    "peso_valid_upto" in incoming_raw and incoming_valid_upto is None),
                        )
                    existing_details = self._preserve_tm_approval(existing_details, was_tm_approved=was_tm_approved)
                    db_obj.project_details = existing_details

                if "is_peso_applicable" in update_data or "is_peso_available" in update_data or "peso_valid_upto" in update_data:
                    has_top_peso_valid = "peso_valid_upto" in update_data
                    incoming_top_valid = update_data.pop("peso_valid_upto", None)
                    merged_details = apply_peso_to_details(
                        db_obj.project_details,
                        is_peso_applicable=update_data.pop("is_peso_applicable", None),
                        is_peso_available=update_data.pop("is_peso_available", None),
                        peso_valid_upto=incoming_top_valid,
                        clear_valid_upto_if_none=(has_top_peso_valid and incoming_top_valid is None),
                    )
                    merged_details["asset_type"] = "STEEL_PIPELINE"
                    db_obj.project_details = merged_details

                if "provisional_extended_target_date" in update_data:
                    incoming_provisional = update_data.pop("provisional_extended_target_date")
                    merged_details = self._apply_provisional_to_details(
                        db_obj.project_details,
                        provisional_extended_target_date=incoming_provisional,
                        clear_if_none=incoming_provisional is None,
                    )
                    merged_details["asset_type"] = "STEEL_PIPELINE"
                    db_obj.project_details = merged_details

            else:
                # DRS — update flat columns and keep project_details in sync.
                if "project_details" in update_data:
                    incoming_raw = update_data.pop("project_details") or {}
                    validated_drs = validate_drs_project_details(incoming_raw)
                    merged_details = (db_obj.project_details or {}).copy()
                    merged_details.update(validated_drs.model_dump(mode="json", exclude_none=True))
                    if "provisional_extended_target_date" in incoming_raw:
                        incoming_provisional = self._extract_provisional_from_details(incoming_raw)
                        merged_details = self._apply_provisional_to_details(
                            merged_details,
                            provisional_extended_target_date=incoming_provisional,
                        )
                    if "is_peso_applicable" in incoming_raw or "is_peso_available" in incoming_raw or "peso_valid_upto" in incoming_raw:
                        incoming_is_peso, incoming_is_peso_available, incoming_valid_upto = extract_peso_from_details(
                            incoming_raw)
                        merged_details = apply_peso_to_details(
                            merged_details,
                            is_peso_applicable=incoming_is_peso if "is_peso_applicable" in incoming_raw else None,
                            is_peso_available=incoming_is_peso_available if "is_peso_available" in incoming_raw else None,
                            peso_valid_upto=incoming_valid_upto if "peso_valid_upto" in incoming_raw else None,
                            clear_valid_upto_if_none=(
                                    "peso_valid_upto" in incoming_raw and incoming_valid_upto is None),
                        )
                    merged_details["asset_type"] = "DRS"
                    merged_details = self._preserve_tm_approval(merged_details, was_tm_approved=was_tm_approved)
                    db_obj.project_details = merged_details

                if "is_peso_applicable" in update_data or "is_peso_available" in update_data or "peso_valid_upto" in update_data:
                    has_top_peso_valid = "peso_valid_upto" in update_data
                    incoming_top_valid = update_data.pop("peso_valid_upto", None)
                    merged_details = apply_peso_to_details(
                        db_obj.project_details,
                        is_peso_applicable=update_data.pop("is_peso_applicable", None),
                        is_peso_available=update_data.pop("is_peso_available", None),
                        peso_valid_upto=incoming_top_valid,
                        clear_valid_upto_if_none=(has_top_peso_valid and incoming_top_valid is None),
                    )
                    merged_details["asset_type"] = "DRS"
                    db_obj.project_details = merged_details

                if "provisional_extended_target_date" in update_data:
                    incoming_provisional = update_data.pop("provisional_extended_target_date")
                    merged_details = self._apply_provisional_to_details(
                        db_obj.project_details,
                        provisional_extended_target_date=incoming_provisional,
                        clear_if_none=incoming_provisional is None,
                    )
                    merged_details["asset_type"] = "DRS"
                    db_obj.project_details = merged_details

                if "planned_latitude" in update_data or "planned_longitude" in update_data:
                    merged_details = (db_obj.project_details or {}).copy()
                    if "planned_latitude" in update_data:
                        merged_details["planned_latitude"] = update_data.pop("planned_latitude")
                    if "planned_longitude" in update_data:
                        merged_details["planned_longitude"] = update_data.pop("planned_longitude")
                    merged_details["asset_type"] = "DRS"
                    db_obj.project_details = merged_details

                drs_fields = ["street_address", "city", "state", "pincode", "demand_scm", "area_name"]
                updated_drs_flat = {field: update_data[field] for field in drs_fields if field in update_data}
                for field in drs_fields:
                    if field in update_data:
                        setattr(db_obj, field, update_data.pop(field))

                if updated_drs_flat:
                    merged_details = (db_obj.project_details or {}).copy()
                    merged_details.update(updated_drs_flat)
                    merged_details["asset_type"] = "DRS"
                    merged_details = self._preserve_tm_approval(merged_details, was_tm_approved=was_tm_approved)
                    db_obj.project_details = merged_details

            db_obj.project_details = self._preserve_tm_approval(
                db_obj.project_details,
                was_tm_approved=was_tm_approved,
            )

            for field, value in update_data.items():
                if hasattr(db_obj, field):
                    setattr(db_obj, field, value)

            if db_obj.status_id in [3, 6, 12, 14]:
                details = db_obj.project_details or {}
                if is_final_submit:
                    db_obj.status_id = 14
                    details["is_tm_rework_draft_pending_submit"] = False
                elif db_obj.status_id == 6:
                    db_obj.status_id = 6
                    details["is_tm_rework_draft_pending_submit"] = True
                elif db_obj.status_id != 14:
                    db_obj.status_id = 3
                    details["is_tm_rework_draft_pending_submit"] = False
                db_obj.project_details = details

            if old_status_id in [8, 9] and tm_reapproval_changes:
                db_obj.status_id = 14 if is_final_submit else 3

            db_obj.updated_by = actor_id

            if old_status_id in [8, 9] and tm_reapproval_changes:
                await self._add_tm_reapproval_history_comment(
                    db,
                    project_id=db_obj.id,
                    actor_id=actor_id,
                    changes=tm_reapproval_changes,
                )

            if obj_in.remarks:
                await db.flush()
                history = await comment_service.get_for_owner(db, owner_type="project", owner_id=db_obj.id)
                create_new = True
                if history:
                    last = history[-1]
                    if last.created_by == actor_id:
                        last.text = obj_in.remarks
                        last.updated_by = actor_id
                        create_new = False
                    elif last.text == obj_in.remarks and last.created_by == actor_id:
                        create_new = False

                if create_new:
                    await comment_service.create(
                        db,
                        actor_id=actor_id,
                        obj_in=CommentCreate(
                            text=obj_in.remarks,
                            owner_type="project",
                            owner_id=db_obj.id
                        )
                    )

            after_snapshot = self._snapshot_project_for_history(db_obj)
            await self._add_unified_edit_history(
                db,
                project_id=db_obj.id,
                actor_id=actor_id,
                before=before_snapshot,
                after=after_snapshot,
            )

            if was_tm_approved:
                # 1. ALWAYS copy the dict so SQLAlchemy detects the assignment
                details = (db_obj.project_details or {}).copy()

                # 2. Get existing pending changes, or initialize a new dict
                pending = details.get("pending_personnel_changes", {}).copy()

                for role, old_val, new_val in [
                    ("contractor", old_contractor_id, db_obj.contractor_id),
                    ("tpi", old_tpi_engineer_id, db_obj.tpi_engineer_id),
                    ("supervisor", old_supervisor_id, db_obj.supervisor_id),
                ]:
                    if old_val != new_val:
                        if role not in pending:
                            # First time changing this role in the current Draft/Rework cycle
                            pending[role] = {"old_id": old_val, "new_id": new_val}
                        else:
                            # Updating again during the same cycle, only update new_id
                            pending[role]["new_id"] = new_val
                    else:
                        # old_val == new_val in THIS update request.
                        # But we MUST still check if new_val matches the original old_id from a previous request.
                        if role in pending:
                            pending[role]["new_id"] = new_val

                    # Cleanup: If the user changed it to X, but then changed it back to the original value
                    if role in pending and pending[role].get("old_id") == pending[role].get("new_id"):
                        del pending[role]

                # 3. Apply the changes back to details
                if pending:
                    details["pending_personnel_changes"] = pending
                elif "pending_personnel_changes" in details:
                    del details["pending_personnel_changes"]

                # 4. Reassign to SQLAlchemy object (since we copied, this is a new object reference)
                db_obj.project_details = details

            await db.commit()
            await db.refresh(db_obj)

            # TM approval means: is_already_approved_by_TM flag is set to True in project_details
            if not is_steel:
                new_demand_scm = float(db_obj.demand_scm) if db_obj.demand_scm else None
                is_tm_approved_now = self._tm_approved_once(db_obj.project_details)
                if is_tm_approved_now and new_demand_scm != old_demand_scm:
                    logger.info(
                        f"PROJECT_DRS_SYNC_TRIGGER | project_id={db_obj.id} | TM approved + demand_scm changed ({old_demand_scm} → {new_demand_scm}), syncing equipment")
                    #  Fresh session — no greenlet conflict
                    async with AsyncSessionLocal() as sync_db:
                        await self._sync_equipment_drs_capacity_from_project(
                            sync_db,
                            project_id=db_obj.id,
                            new_demand_scm=new_demand_scm,
                            old_demand_scm=old_demand_scm
                        )
                        await sync_db.commit()
                elif new_demand_scm != old_demand_scm:
                    logger.info(
                        f"PROJECT_DRS_SYNC_TRIGGER | project_id={db_obj.id} | demand_scm changed ({old_demand_scm} → {new_demand_scm}) but project NOT TM approved yet, skipping sync")
            if old_status_id != db_obj.status_id and db_obj.status_id == 14:
                was_already_tm_approved = self._tm_approved_once(db_obj.project_details)

                if old_status_id == 6 and was_already_tm_approved:
                    # Sr. 10 — rework resubmit on already-approved project
                    await self.send_project_update_rework_submitted_notification(db, db_obj, actor_id)
                elif old_status_id == 6:
                    # Original creation flow rework resubmit
                    await self._send_project_resubmission_notification(db, db_obj, actor_id)
                elif was_already_tm_approved:
                    # Sr. 8 / 12 / 21 — fresh update on already-approved project
                    await self.send_project_update_submitted_notification(db, db_obj, actor_id)
                else:
                    # Original first-time creation flow
                    await self._send_project_submission_notification(db, db_obj, actor_id)
                project = await self.get_project_with_status(db, pk_id=project_pk)

                if project is None:
                    raise HTTPException(404, "Project not found after update")

                return project

            # Return updated project for all other cases (no status transition to 14)
            project = await self.get_project_with_status(db, pk_id=project_pk)
            if project is None:
                raise HTTPException(404, "Project not found after update")
            return project

        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            logger.error(f"Failed to update project {db_obj.project_id}: {str(e)}", exc_info=True)
            raise e

    async def unassign_personnel(
            self,
            db: AsyncSession,
            *,
            project: Project,
            role_to_remove: str,
            actor_id: int
    ) -> Project:
        """
        Removes a specific role (Contractor, TPI, or Supervisor) from a project.
        Resets the project and site status to 'Yet to Assign' and triggers unassignment notifications.
        """
        logger.info(f"Unassigning '{role_to_remove}' from Project {project.project_id}")

        prev_contractor_id = project.contractor_id
        prev_tpi_id = project.tpi_engineer_id
        prev_supervisor_id = project.supervisor_id

        if role_to_remove == 'contractor':
            project.contractor_id = None
        elif role_to_remove == 'tpi_engineer':
            project.tpi_engineer_id = None
        elif role_to_remove == 'supervisor':
            project.supervisor_id = None
        else:
            raise ValueError(f"Invalid role '{role_to_remove}' specified for unassignment.")

        project.status_id = 1
        project.updated_by = actor_id

        await db.execute(update(Site).where(Site.project_id == project.id).values(status_id=1))
        await db.commit()

        await db.refresh(project, ["asset"])

        # try:
        #     if role_to_remove == 'contractor' and prev_contractor_id:
        #         await self._send_contractor_unassignment_notification(db, project, prev_contractor_id)
        #     elif role_to_remove == 'tpi_engineer' and prev_tpi_id:
        #         await self._send_tpi_unassignment_notification(db, project, prev_tpi_id)
        #     elif role_to_remove == 'supervisor' and prev_supervisor_id:
        #         await self._send_supervisor_unassignment_notification(db, project, prev_supervisor_id)
        # except Exception as e:
        #     logger.error(f"Failed to send unassignment notification: {e}", exc_info=True)

        return await self.get_project_with_status(db, pk_id=project.id)

    async def assign_personnel(self, db: AsyncSession, *, project: Project, updates: dict, actor_id: int) -> Project:
        """
        Updates personnel assignments (Contractor, TPI, or Supervisor) for a project.

        This method performs the following:
        1. Captures a state snapshot for the audit history.
        2. Applies incoming updates to the project object.
        3. Executes DRS-specific status transitions (Status 11 -> 8 for Projects, 1 -> 2 for Sites).
        4. Records the changes in the partitioned ProjectEditHistory table.
        5. Dispatches system notifications to the assigned personnel.

        Args:
            db: The asynchronous database session.
            project: The Project ORM object to be updated.
            updates: A dictionary containing the fields to update (e.g., supervisor_id).
            actor_id: The ID of the user performing the assignment (the Contractor or EO).

        Returns:
            The fully updated and hydrated Project object.
        """
        # Log the initiation of the personnel assignment process with project and asset context
        logger.info(f"Assigning personnel for Project {project.id} (Asset: {project.asset_id})")

        # Capture the project state before any modifications are applied for history comparison
        before_snapshot = self._snapshot_project_for_history(project)

        # Retrieve the asset model to check for DRS-specific business rules
        asset = await db.get(Asset, project.asset_id)
        # Determine if the project belongs to the DRS asset category based on its name
        is_drs = "DRS" in asset.asset_name.upper() if asset else False

        # Store the current personnel IDs as 'previous' values to detect changes for notifications
        prev_contractor_id = project.contractor_id
        prev_tpi_id = project.tpi_engineer_id
        prev_supervisor_id = project.supervisor_id

        # Iterate through the update dictionary to apply new values to the project instance
        for field, value in updates.items():
            # Only set the attribute if the field exists as a column in the Project model
            if hasattr(project, field):
                # Apply the new value (e.g., the new supervisor_id) to the project object
                setattr(project, field, value)

        # Business Logic: Check if this is a DRS project pending supervisor assignment (Status 11)
        if is_drs and project.status_id == 11:
            # Transition only if a supervisor has actually been provided in the update
            if project.supervisor_id:
                # Log that the DRS workflow is moving the project into the 'In Progress' state
                logger.info(f"DRS Project {project.id}: Supervisor assigned. Moving Status 11 -> 8.")
                # Move the project status from 11 (Pending Assignment) to 8 (In Progress)
                project.status_id = 8
                # Update the associated site status to 2 (In Progress) to allow field activities to start
                await db.execute(
                    update(Site)
                    .where(Site.project_id == project.id)
                    .values(status_id=2)
                )

        # Record the ID of the user who performed this assignment for the audit trail
        project.updated_by = actor_id

        # Capture the final state of the project after updates are applied
        after_snapshot = self._snapshot_project_for_history(project)
        # Record the changes in the edit history table (partitioning 'supervisor' types automatically)
        await self._add_unified_edit_history(
            db,
            project_id=project.id,
            actor_id=actor_id,
            before=before_snapshot,
            after=after_snapshot,
        )

        # Commit all changes (status updates and history records) to the database
        await db.commit()
        # Log the successful completion of the database transaction
        logger.info(
            "ASSIGN_PERSONNEL_COMMITTED | project_id=%s contractor_id=%s tpi_id=%s supervisor_id=%s",
            project.id, project.contractor_id, project.tpi_engineer_id, project.supervisor_id,
        )
        # Refresh the project from the database to ensure relationships like 'asset' are loaded
        await db.refresh(project, ["asset"])

        # Attempt to send assignment notifications; wrapped in a try block to prevent API failure on mail/SMS errors
        try:
            # Check if a TPI was newly assigned or changed
            if project.tpi_engineer_id and project.tpi_engineer_id != prev_tpi_id:
                # Log the TPI notification event
                logger.info("ASSIGN_PERSONNEL | project_id=%s sending TPI assignment notification tpi_id=%s",
                            project.id, project.tpi_engineer_id)
                # Dispatch notification to the assigned TPI engineer
                await self._send_tpi_assignment_notification(db, project, project.tpi_engineer_id)

            # Check if a Contractor was newly assigned or changed
            if project.contractor_id and project.contractor_id != prev_contractor_id:
                # Log the Contractor notification event
                logger.info(
                    "ASSIGN_PERSONNEL | project_id=%s sending contractor assignment notification contractor_id=%s",
                    project.id, project.contractor_id)
                # Dispatch notification to the assigned Contractor
                await self._send_contractor_assignment_notification(db, project, project.contractor_id)
            if project.supervisor_id != prev_supervisor_id:

                logger.info(
                    "SUPERVISOR_REASSIGN_DETECTED | project_id=%s old_supervisor=%s new_supervisor=%s",
                    project.id,
                    prev_supervisor_id,
                    project.supervisor_id
                )

                # notify old supervisor
                if prev_supervisor_id is not None:
                    logger.info(
                        "SUPERVISOR_UNASSIGN_NOTIFY_START | project_id=%s supervisor_id=%s",
                        project.id,
                        prev_supervisor_id
                    )

                    await self._send_personnel_unassignment_notification(
                        db,
                        project,
                        role="supervisor",
                        old_person_id=prev_supervisor_id
                    )

                    logger.info(
                        "SUPERVISOR_UNASSIGN_NOTIFY_SENT | project_id=%s supervisor_id=%s",
                        project.id,
                        prev_supervisor_id
                    )

                # notify new supervisor
                if project.supervisor_id is not None:
                    logger.info(
                        "SUPERVISOR_ASSIGN_NOTIFY_START | project_id=%s supervisor_id=%s",
                        project.id,
                        project.supervisor_id
                    )

                    await self._send_supervisor_assignment_notification(
                        db,
                        project,
                        project.supervisor_id,
                        actor_id
                    )

                    logger.info(
                        "SUPERVISOR_ASSIGN_NOTIFY_SENT | project_id=%s supervisor_id=%s",
                        project.id,
                        project.supervisor_id
                    )
        # Catch any errors in the notification service and log them for debugging
        except Exception as e:
            # Log the full exception details without interrupting the user response
            logger.error(f"Notification failure for project {project.id}: {str(e)}", exc_info=True)

        # Return the final hydrated project object with all status names and comments populated
        return await self.get_project_with_status(db, pk_id=project.id)

    async def _send_project_creation_notification(
            self,
            db: AsyncSession,
            project: Project,
            creator_id: int
    ) -> None:
        """
        Row 1: Project Creation
        - Actor  (BPCL EO) : PROJECT_CREATED_ACTOR   ← only when status_id == 14
        - Receiver (BPCL TM): PROJECT_CREATED_RECEIVER ← only when status_id == 14
        TPI / Contractor are NOT notified here — they fire only after TM approves (status 8).
        """
        await db.refresh(project, ["asset"])

        # ── Load creator first so creator_name is available for TM template ──
        try:
            creator = await db.scalar(select(User).where(User.id == creator_id))
        except Exception:
            logger.exception(
                "PROJECT_CREATION_NOTIF | Failed to load creator",
                extra={"creator_id": creator_id, "project_id": project.id}
            )
            creator = None

        #  Draft save (status 3) — fire NOTHING, return immediately
        if project.status_id != 14:
            logger.info(
                "PROJECT_CREATION_NOTIF | Draft save — no notification fired",
                extra={"project_id": project.id, "status_id": project.status_id}
            )
            return

        context = {
            "asset": project.asset.asset_name if project.asset else "DRS",
            "project_id": str(project.project_id),
            "date": datetime.now().strftime("%d-%m-%Y"),
            "creator_name": creator.full_name if creator else "BPCL Engineer",
        }

        # ── 1. Notify ACTOR (EO) — only on final submit ───────────────────────
        try:
            if creator:
                await NotificationOrchestrator.notify(
                    db=db,
                    template_key="PROJECT_CREATED_ACTOR",
                    recipients=[{
                        "user_id": creator.id,
                        "role": creator.role.value,
                        "name": creator.full_name,
                        "mobile": normalize_mobile_for_sms(None),
                        "email": creator.email,
                    }],
                    context=context,
                    project_id=project.id,
                )
                logger.info(
                    "PROJECT_CREATION_NOTIF | ACTOR notified",
                    extra={"project_id": project.id, "creator_id": creator_id}
                )
            else:
                logger.warning(
                    "PROJECT_CREATION_NOTIF | Creator not found — ACTOR notify skipped",
                    extra={"creator_id": creator_id, "project_id": project.id}
                )
        except Exception:
            logger.exception(
                "PROJECT_CREATION_NOTIF | ACTOR notify failed — continuing to TM",
                extra={"project_id": project.id}
            )

        # ── 2. Notify RECEIVER (all TMs) — isolated try so ACTOR crash won't block TM ─
        try:
            tm_result = await db.execute(select(User).where(User.role == UserRole.TM))
            tm_recipients = [
                {
                    "user_id": tm.id,
                    "role": tm.role.value,
                    "name": tm.full_name,
                    "mobile": normalize_mobile_for_sms(None),
                    "email": tm.email,
                }
                for tm in tm_result.scalars()
            ]

            if not tm_recipients:
                logger.warning(
                    "PROJECT_CREATION_NOTIF | No TM users found in DB — TM notify skipped",
                    extra={"project_id": project.id}
                )
                return

            await NotificationOrchestrator.notify(
                db=db,
                template_key="PROJECT_CREATED_RECEIVER",
                recipients=tm_recipients,
                context=context,
                project_id=project.id,
            )
            logger.info(
                "PROJECT_CREATION_NOTIF | TM notified successfully",
                extra={"project_id": project.id, "tm_count": len(tm_recipients)}
            )

        except Exception:
            logger.exception(
                "PROJECT_CREATION_NOTIF | TM notify failed",
                extra={"project_id": project.id}
            )

    async def _send_tpi_assignment_notification(
            self,
            db: AsyncSession,
            project: Project,
            tpi_engineer_id: int
    ) -> None:
        """
        TPI assignment notification — fired from assign_personnel only (not at creation).
        - Receiver (TPI): PROJECT_ASSIGNED_RECEIVER
        """
        try:
            await db.refresh(project, ["asset"])
            context = {
                "asset": project.asset.asset_name if project.asset else "DRS",
                "project_id": str(project.project_id),
                "date": datetime.now().strftime("%d-%m-%Y"),
            }

            tpi = await db.scalar(
                select(TpiEngineer)
                .where(TpiEngineer.id == tpi_engineer_id)
                .options(selectinload(TpiEngineer.user))
            )

            if tpi and tpi.user:
                await NotificationOrchestrator.notify(
                    db=db,
                    template_key="PROJECT_ASSIGNED_RECEIVER",
                    recipients=[{
                        "user_id": tpi.user.id,
                        "role": tpi.user.role.value,
                        "name": tpi.user.full_name,
                        "mobile": normalize_mobile_for_sms(tpi.mobile_number),
                        "email": tpi.user.email,
                    }],
                    context=context,
                    project_id=project.id,
                )
                logger.info(
                    "TPI_ASSIGNMENT_NOTIF | TPI notified",
                    extra={"project_id": project.id, "tpi_engineer_id": tpi_engineer_id}
                )
            else:
                logger.warning(
                    "TPI_ASSIGNMENT_NOTIF | TPI or tpi.user not found — skipped",
                    extra={"project_id": project.id, "tpi_engineer_id": tpi_engineer_id}
                )
        except Exception:
            logger.exception(
                "TPI_ASSIGNMENT_NOTIF | Failed",
                extra={"project_id": project.id, "tpi_engineer_id": tpi_engineer_id}
            )

    async def _send_contractor_assignment_notification(
            self,
            db: AsyncSession,
            project: Project,
            contractor_id: int
    ) -> None:
        """
        Contractor assignment notification — fired from assign_personnel only (not at creation).
        - Receiver (Contractor): PROJECT_ASSIGNED_RECEIVER
        """
        try:
            await db.refresh(project, ["asset"])
            context = {
                "asset": project.asset.asset_name if project.asset else "DRS",
                "project_id": str(project.project_id),
                "date": datetime.now().strftime("%d-%m-%Y"),
            }

            contractor = await db.scalar(
                select(Contractor)
                .where(Contractor.id == contractor_id)
                .options(selectinload(Contractor.user))
            )

            if contractor and contractor.user:
                await NotificationOrchestrator.notify(
                    db=db,
                    template_key="PROJECT_ASSIGNED_RECEIVER",
                    recipients=[{
                        "user_id": contractor.user.id,
                        "role": contractor.user.role.value,
                        "name": contractor.user.full_name,
                        "mobile": normalize_mobile_for_sms(contractor.mobile_number),
                        "email": contractor.user.email,
                    }],
                    context=context,
                    project_id=project.id,
                )
                logger.info(
                    "CONTRACTOR_ASSIGNMENT_NOTIF | Contractor notified",
                    extra={"project_id": project.id, "contractor_id": contractor_id}
                )
            else:
                logger.warning(
                    "CONTRACTOR_ASSIGNMENT_NOTIF | Contractor or contractor.user not found — skipped",
                    extra={"project_id": project.id, "contractor_id": contractor_id}
                )
        except Exception:
            logger.exception(
                "CONTRACTOR_ASSIGNMENT_NOTIF | Failed",
                extra={"project_id": project.id, "contractor_id": contractor_id}
            )

    async def _send_supervisor_assignment_notification(
            self,
            db: AsyncSession,
            project: Project,
            supervisor_id: int,
            assigner_id: int
    ) -> None:
        """
        Supervisor assignment notification.
        - Actor    (Contractor who assigned): SUPERVISOR_ASSIGNED_ACTOR
        - Receiver (Supervisor)             : SUPERVISOR_ASSIGNED_RECEIVER
        """
        try:
            await db.refresh(project, ["asset"])

            supervisor = await db.scalar(
                select(Supervisor)
                .where(Supervisor.id == supervisor_id)
                .options(selectinload(Supervisor.user))
            )
            if not supervisor or not supervisor.user:
                logger.warning(
                    "SUPERVISOR_ASSIGNMENT_NOTIF | Supervisor or supervisor.user not found — aborted",
                    extra={"project_id": project.id, "supervisor_id": supervisor_id}
                )
                return

            assigner = await db.scalar(
                select(User)
                .where(User.id == assigner_id)
                .options(selectinload(User.contractor))
            )
            if not assigner:
                logger.warning(
                    "SUPERVISOR_ASSIGNMENT_NOTIF | Assigner not found — ACTOR notify skipped",
                    extra={"project_id": project.id, "assigner_id": assigner_id}
                )

            context = {
                "asset": project.asset.asset_name if project.asset else "DRS",
                "project_id": str(project.project_id),
                "date": datetime.now().strftime("%d-%m-%Y"),
                "supervisor_id": supervisor.user.full_name or f"ID-{supervisor.id}",
            }

            # ── ACTOR (Contractor who assigned) ───────────────────────────────
            if assigner:
                try:
                    mobile = assigner.contractor.mobile_number if assigner.contractor else None
                    await NotificationOrchestrator.notify(
                        db=db,
                        template_key="SUPERVISOR_ASSIGNED_ACTOR",
                        recipients=[{
                            "user_id": assigner.id,
                            "role": assigner.role.value,
                            "name": assigner.full_name,  # assigner IS User — no .user
                            "mobile": normalize_mobile_for_sms(mobile),
                            "email": assigner.email,
                        }],
                        context=context,
                        project_id=project.id,
                    )
                    logger.info(
                        "SUPERVISOR_ASSIGNMENT_NOTIF | ACTOR notified",
                        extra={"project_id": project.id, "assigner_id": assigner_id}
                    )
                except Exception:
                    logger.exception(
                        "SUPERVISOR_ASSIGNMENT_NOTIF | ACTOR notify failed — continuing to RECEIVER",
                        extra={"project_id": project.id}
                    )

            # ── RECEIVER (Supervisor) ─────────────────────────────────────────
            try:
                await NotificationOrchestrator.notify(
                    db=db,
                    template_key="SUPERVISOR_ASSIGNED_RECEIVER",
                    recipients=[{
                        "user_id": supervisor.user.id,
                        "role": "SUPERVISOR",
                        "name": supervisor.user.full_name,  # added
                        "mobile": normalize_mobile_for_sms(supervisor.mobile_number),
                        "email": supervisor.user.email,
                    }],
                    context=context,
                    project_id=project.id,
                )
                logger.info(
                    "SUPERVISOR_ASSIGNMENT_NOTIF | RECEIVER (Supervisor) notified",
                    extra={"project_id": project.id, "supervisor_id": supervisor_id}
                )
            except Exception:
                logger.exception(
                    "SUPERVISOR_ASSIGNMENT_NOTIF | RECEIVER notify failed",
                    extra={"project_id": project.id}
                )

        except Exception:
            logger.exception(
                "SUPERVISOR_ASSIGNMENT_NOTIF | Outer failure",
                extra={"project_id": project.id, "supervisor_id": supervisor_id}
            )

    async def _send_project_submission_notification(
            self,
            db: AsyncSession,
            project: Project,
            submitter_id: int
    ) -> None:
        """
        Draft → Final Submit (status 3 → 14) by EO.
        - Actor  (EO) : PROJECT_CREATED_ACTOR
        - Receiver (TM): PROJECT_CREATED_RECEIVER
        TPI / Contractor NOT notified here — only after TM approves.
        """
        # expire_on_commit=False keeps scalar columns in memory after commit;
        # a full db.refresh(project) without an attribute list would try to
        # synchronously reload relationships (contractor, sites, …) that use
        # the default lazy="select" strategy, which is illegal in async and
        # raises the "greenlet_spawn" error.

        # ── Load submitter ────────────────────────────────────────────────────
        try:
            await db.refresh(project, ["asset"])
            submitter = await db.scalar(select(User).where(User.id == submitter_id))
        except Exception:
            logger.exception(
                "PROJECT_SUBMISSION_NOTIF | Failed to load submitter",
                extra={"submitter_id": submitter_id, "project_id": project.id}
            )
            submitter = None

        # Load asset explicitly — project.asset is an unloaded relationship after
        # db.refresh() and accessing it would trigger a forbidden async lazy-load.
        _asset = await db.get(Asset, project.asset_id)
        context = {
            "asset": _asset.asset_name if _asset else "N/A",
            "project_id": str(project.project_id),
            "date": datetime.now().strftime("%d-%m-%Y"),
            "creator_name": submitter.full_name if submitter else "BPCL Engineer",  # for TM template
        }

        # ── 1. Notify ACTOR (EO) ──────────────────────────────────────────────
        try:
            if submitter:
                await NotificationOrchestrator.notify(
                    db=db,
                    template_key="PROJECT_CREATED_ACTOR",
                    recipients=[{
                        "user_id": submitter.id,
                        "role": submitter.role.value,
                        "name": submitter.full_name,
                        "mobile": normalize_mobile_for_sms(None),
                        "email": submitter.email,
                    }],
                    context=context,
                    project_id=project.id,
                )
                logger.info(
                    "PROJECT_SUBMISSION_NOTIF | ACTOR (EO) notified",
                    extra={"project_id": project.id, "submitter_id": submitter_id}
                )
            else:
                logger.warning(
                    "PROJECT_SUBMISSION_NOTIF | Submitter not found — ACTOR notify skipped",
                    extra={"submitter_id": submitter_id, "project_id": project.id}
                )
        except Exception:
            logger.exception(
                "PROJECT_SUBMISSION_NOTIF | ACTOR notify failed — continuing to TM",
                extra={"project_id": project.id}
            )

        # ── 2. Notify RECEIVER (TM) — isolated try ────────────────────────────
        try:
            tm_result = await db.execute(select(User).where(User.role == UserRole.TM))
            tm_recipients = [
                {
                    "user_id": tm.id,
                    "role": tm.role.value,
                    "name": tm.full_name,
                    "mobile": normalize_mobile_for_sms(None),
                    "email": tm.email,
                }
                for tm in tm_result.scalars()
            ]

            if not tm_recipients:
                logger.warning(
                    "PROJECT_SUBMISSION_NOTIF | No TM users found — TM notify skipped",
                    extra={"project_id": project.id}
                )
                return

            await NotificationOrchestrator.notify(
                db=db,
                template_key="PROJECT_CREATED_RECEIVER",
                recipients=tm_recipients,
                context=context,
                project_id=project.id,
            )
            logger.info(
                "PROJECT_SUBMISSION_NOTIF | TM notified successfully",
                extra={"project_id": project.id, "tm_count": len(tm_recipients)}
            )

        except Exception:
            logger.exception(
                "PROJECT_SUBMISSION_NOTIF | TM notify failed",
                extra={"project_id": project.id}
            )

    async def _send_project_resubmission_notification(
            self,
            db: AsyncSession,
            project: Project,
            submitter_id: int
    ) -> None:
        """
        Rework → Resubmit (status 6 → 14) by EO.
        - Actor  (EO) : PROJECT_RESUBMITTED_ACTOR
        - Receiver (TM): PROJECT_RESUBMITTED_RECEIVER
        """
        # expire_on_commit=False keeps scalar columns in memory after commit;
        # a full db.refresh(project) would trigger synchronous lazy-loading of
        # relationships → greenlet_spawn error in async context.

        try:
            await db.refresh(project, ["asset"])
            submitter = await db.scalar(select(User).where(User.id == submitter_id))
        except Exception:
            logger.exception(
                "PROJECT_RESUBMISSION_NOTIF | Failed to load submitter",
                extra={"submitter_id": submitter_id, "project_id": project.id}
            )
            submitter = None

        # Load asset explicitly — project.asset is an unloaded relationship after
        # db.refresh() and accessing it would trigger a forbidden async lazy-load.
        _asset = await db.get(Asset, project.asset_id)
        context = {
            "asset": _asset.asset_name if _asset else "N/A",
            "project_id": str(project.project_id),
            "date": datetime.now().strftime("%d-%m-%Y"),
            "creator_name": submitter.full_name if submitter else "BPCL Engineer",
        }

        # ── 1. Notify ACTOR (EO) ──────────────────────────────────────────────
        try:
            if submitter:
                await NotificationOrchestrator.notify(
                    db=db,
                    template_key="PROJECT_RESUBMITTED_ACTOR",
                    recipients=[{
                        "user_id": submitter.id,
                        "role": submitter.role.value,
                        "name": submitter.full_name,
                        "mobile": normalize_mobile_for_sms(None),
                        "email": submitter.email,
                    }],
                    context=context,
                    project_id=project.id,
                )
                logger.info(
                    "PROJECT_RESUBMISSION_NOTIF | ACTOR (EO) notified",
                    extra={"project_id": project.id}
                )
            else:
                logger.warning(
                    "PROJECT_RESUBMISSION_NOTIF | Submitter not found — ACTOR skipped",
                    extra={"submitter_id": submitter_id, "project_id": project.id}
                )
        except Exception:
            logger.exception(
                "PROJECT_RESUBMISSION_NOTIF | ACTOR notify failed — continuing to TM",
                extra={"project_id": project.id}
            )

        # ── 2. Notify RECEIVER (TM) — isolated try ────────────────────────────
        try:
            tm_result = await db.execute(select(User).where(User.role == UserRole.TM))
            tm_recipients = [
                {
                    "user_id": tm.id,
                    "role": tm.role.value,
                    "name": tm.full_name,
                    "mobile": normalize_mobile_for_sms(None),
                    "email": tm.email,
                }
                for tm in tm_result.scalars()
            ]

            if not tm_recipients:
                logger.warning(
                    "PROJECT_RESUBMISSION_NOTIF | No TM users found — TM notify skipped",
                    extra={"project_id": project.id}
                )
                return

            await NotificationOrchestrator.notify(
                db=db,
                template_key="PROJECT_RESUBMITTED_RECEIVER",
                recipients=tm_recipients,
                context=context,
                project_id=project.id,
            )
            logger.info(
                "PROJECT_RESUBMISSION_NOTIF | TM notified successfully",
                extra={"project_id": project.id, "tm_count": len(tm_recipients)}
            )

        except Exception:
            logger.exception(
                "PROJECT_RESUBMISSION_NOTIF | TM notify failed",
                extra={"project_id": project.id}
            )

    async def send_project_update_submitted_notification(
            self, db: AsyncSession, project: Project, submitter_id: int
    ) -> None:
        """
        Sr. 8 / Sr. 12 / Sr. 21 — EO submits update on already-approved project.
        ACTOR: EO → PROJECT_UPDATE_SUBMITTED_ACTOR
        RECEIVER: all TMs → PROJECT_UPDATE_SUBMITTED_RECEIVER
        """
        if project.status_id != 14:
            logger.debug("PROJECT_UPDATE_NOTIF | Skipped non-14 status", extra={"project_id": project.id})
            return

        #  Extract ALL primitives before session closes — no lazy load, no refresh
        project_db_id = project.id
        project_external_id = str(project.project_id)
        asset_name = project.asset.asset_name if project.asset else "N/A"
        today_str = datetime.now().strftime("%d-%m-%Y")

        #  Fresh session for all DB ops — no greenlet error
        async with AsyncSessionLocal() as notif_db:
            try:
                submitter = await notif_db.scalar(select(User).where(User.id == submitter_id))
            except Exception:
                logger.exception("PROJECT_UPDATE_NOTIF | Failed to load submitter", extra={
                    "project_id": project_db_id, "submitter_id": submitter_id
                })
                submitter = None

            if not submitter:
                logger.warning("PROJECT_UPDATE_NOTIF | Submitter not found, skipping", extra={
                    "project_id": project_db_id, "submitter_id": submitter_id
                })
                return

            context = {
                "asset": asset_name,
                "project_id": project_external_id,
                "date": today_str,
                "recipient_name": submitter.full_name,
            }

            # 1. ACTOR — EO
            try:
                await NotificationOrchestrator.notify(
                    db=notif_db,
                    template_key="PROJECT_UPDATE_SUBMITTED_ACTOR",
                    recipients=[{
                        "user_id": submitter.id,
                        "role": submitter.role.value,
                        "name": submitter.full_name,
                        "mobile": normalize_mobile_for_sms(None),
                        "email": submitter.email,
                    }],
                    context=context,
                    project_id=project_db_id,
                )
                logger.info("PROJECT_UPDATE_NOTIF | ACTOR EO notified", extra={"project_id": project_db_id})
            except Exception:
                logger.exception("PROJECT_UPDATE_NOTIF | ACTOR failed", extra={"project_id": project_db_id})

            # 2. RECEIVER — all TMs
            try:
                tm_result = await notif_db.execute(select(User).where(User.role == UserRole.TM))
                tm_recipients = [
                    {
                        "user_id": tm.id,
                        "role": tm.role.value,
                        "name": tm.full_name,
                        "mobile": normalize_mobile_for_sms(None),
                        "email": tm.email,
                    }
                    for tm in tm_result.scalars()
                ]
                if tm_recipients:
                    await NotificationOrchestrator.notify(
                        db=notif_db,
                        template_key="PROJECT_UPDATE_SUBMITTED_RECEIVER",
                        recipients=tm_recipients,
                        context=context,
                        project_id=project_db_id,
                    )
                    logger.info(
                        "PROJECT_UPDATE_NOTIF | TM receivers notified",
                        extra={"project_id": project_db_id, "tm_count": len(tm_recipients)}
                    )
                else:
                    logger.warning("PROJECT_UPDATE_NOTIF | No TMs found", extra={"project_id": project_db_id})
            except Exception:
                logger.exception("PROJECT_UPDATE_NOTIF | TM failed", extra={"project_id": project_db_id})

    async def send_project_update_rework_submitted_notification(
            self, db: AsyncSession, project: Project, submitter_id: int
    ) -> None:
        if project.status_id != 14:
            return
        await db.refresh(project, ["asset"])

        #  Use fresh session — avoids ALL post-commit greenlet issues
        async with AsyncSessionLocal() as fresh_db:
            try:
                submitter = await fresh_db.scalar(
                    select(User).where(User.id == submitter_id)
                )
                asset = await fresh_db.get(Asset, project.asset_id)
                context = {
                    "asset": asset.assetname if asset else "NA",
                    "project_id": str(project.project_id),
                    "date": datetime.now().strftime("%d-%m-%Y"),
                }
                if submitter:
                    await NotificationOrchestrator.notify(
                        db=fresh_db,
                        template_key="PROJECT_UPDATE_RESUBMITTED_ACTOR",
                        recipients=[{
                            "user_id": submitter.id,
                            "role": submitter.role.value,
                            "name": submitter.full_name,
                            "mobile": normalize_mobile_for_sms(None),
                            "email": submitter.email,
                        }],
                        context=context,
                        project_id=project.id,
                    )
                tms = await fresh_db.execute(
                    select(User).where(User.role == UserRole.TM)
                )
                tm_recipients = [
                    {"user_id": tm.id, "role": tm.role.value, "name": tm.full_name,
                     "mobile": normalize_mobile_for_sms(None), "email": tm.email}
                    for tm in tms.scalars()
                ]
                if tm_recipients:
                    await NotificationOrchestrator.notify(
                        db=fresh_db,
                        template_key="PROJECT_UPDATE_RESUBMITTED_RECEIVER",
                        recipients=tm_recipients,
                        context=context,
                        project_id=project.id,
                    )
            except Exception:
                logger.exception(
                    "PROJECT_UPDATE_REWORK_SUBMIT_NOTIF | Failed",
                    extra={"project_id": project.id}
                )

    async def _send_personnel_unassignment_notification(
            self,
            db: AsyncSession,
            project: Project,
            *,
            role: str,
            old_person_id: int,
    ) -> None:
        ROLE_CONFIG = {
            "contractor": (Contractor, "CONTRACTOR_UNASSIGN_NOTIF"),
            "tpi": (TpiEngineer, "TPI_UNASSIGN_NOTIF"),
            "supervisor": (Supervisor, "SUPERVISOR_UNASSIGN_NOTIF"),
        }

        cfg = ROLE_CONFIG.get(role)
        if not cfg:
            logger.error("PERSONNEL_UNASSIGN_NOTIF | Unknown role '%s'", role)
            return

        model_cls, log_tag = cfg

        try:
            asset = await db.get(Asset, project.asset_id)

            person = await db.scalar(
                select(model_cls)
                .where(model_cls.id == old_person_id)
                .options(selectinload(model_cls.user))
            )
            user = getattr(person, "user", None) if person else None

            if not person or not user:
                logger.warning(
                    "%s | person/user not found — skipped | old_person_id=%s",
                    log_tag, old_person_id,
                )
                return

            await NotificationOrchestrator.notify(
                db=db,
                template_key="PROJECT_PERSONNEL_UNASSIGNED",
                recipients=[{
                    "user_id": user.id,
                    "role": user.role.value,
                    "name": user.full_name,
                    "mobile": normalize_mobile_for_sms(
                        getattr(person, "mobile_number", None)
                    ),
                    "email": user.email,
                }],
                context={
                    "asset": asset.asset_name if asset else "N/A",
                    "project_id": str(project.project_id),
                    "date": datetime.now().strftime("%d-%m-%Y"),
                    "recipient_name": user.full_name,
                },
                project_id=project.id,
            )
            logger.info("%s | notified | old_person_id=%s", log_tag, old_person_id)

        except Exception:
            logger.exception("%s | Failed | old_person_id=%s", log_tag, old_person_id)
    async def get_projects_for_user(
            self,
            db: AsyncSession,
            *,
            user: User,
            asset_id: Optional[int] = None,
            search: Optional[str] = None,
            asset_name: Optional[str] = None,
            status_name: Optional[str] = None,
            skip: int = 0,
            limit: int = 100
    ) -> List[Project]:
        """List API with advanced filtering, pagination, and dynamic details injection."""
        try:
            query = self._apply_eager_loading(select(self.model))

            if user.role not in [UserRole.ADMIN, UserRole.TM]:
                if user.role == UserRole.BPCL_ENGINEER:
                    query = query.where(self.model.created_by == user.id)
                elif user.role == UserRole.CONTRACTOR:
                    query = query.join(Contractor).where(Contractor.user_id == user.id)
                elif user.role == UserRole.TPI_ENGINEER:
                    query = query.join(TpiEngineer).where(TpiEngineer.user_id == user.id)
                elif user.role == UserRole.SUPERVISOR:
                    query = query.join(Supervisor).where(Supervisor.user_id == user.id)

            if asset_id:
                query = query.where(self.model.asset_id == asset_id)
            if asset_name:
                query = query.join(Asset).where(Asset.asset_name.ilike(f"%{asset_name}%"))
            if status_name:
                query = query.join(Status).where(Status.status_name.ilike(f"%{status_name}%"))
            if search:
                query = query.where(
                    or_(
                        self.model.project_name.ilike(f"%{search}%"),
                        self.model.project_id.ilike(f"%{search}%")
                    )
                )

            query = query.where(self.model.is_deleted == 0).order_by(self.model.id.desc()).offset(skip).limit(limit)

            result = await db.execute(query)
            projects = result.unique().scalars().all()
            for proj in projects:
                self._hydrate_project_response(proj)
            return projects
        except Exception as e:
            logger.error(f"Error in get_projects_for_user: {str(e)}", exc_info=True)
            raise e

    async def delete_draft_project(self, db: AsyncSession, *, pk_id: int, actor_id: int):
        """
        Deletes a project ONLY if it is in 'Draft' status.
        Prevents deletion of live/assigned projects to protect the audit trail.
        """
        project = await self.get(db, pk_id=pk_id)
        if not project:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

        if project.status_id != 3:
            logger.warning(
                f"DELETE BLOCKED: User {actor_id} attempted to delete live project {project.project_id} "
                f"in status {project.status_id}."
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This project has already been submitted and cannot be deleted. It can only be archived by an administrator."
            )

        logger.info(f"Deleting draft project ID {pk_id}")
        await self.delete(db, pk_id=pk_id, actor_id=actor_id)
        await db.commit()

    async def get_project_with_status(self, db: AsyncSession, pk_id: int) -> Project | None:
        """
        Fetches a single, fully detailed project including its document set and comment history.
        The object is detached from the session before being returned to prevent unintended writes.
        """
        logger.debug("GET_PROJECT_WITH_STATUS | pk_id=%s", pk_id)
        try:
            query = self._apply_eager_loading(select(self.model)).where(self.model.id == pk_id)
            result = await db.execute(query)
            project = result.unique().scalar_one_or_none()

            if not project:
                logger.debug("GET_PROJECT_WITH_STATUS | pk_id=%s not found", pk_id)
                return None

            history = await comment_service.get_for_owner(db, owner_type='project', owner_id=pk_id)
            project.comments = history
            project.last_remark = history[-1].text if history else None

            # Derive BPCL (EO) and TM remarks from history
            project.remarks = next(
                (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.BPCL_ENGINEER),
                None
            )
            project.tm_remark = next(
                (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.TM),
                None
            )

            await self._load_documents(db, project)
            self._hydrate_project_response(project)
            db.expunge(project)

            return project

        except Exception as e:
            logger.error(f"Failed to fetch detailed project for ID {pk_id}: {str(e)}", exc_info=True)
            raise e

    async def get_by_project_id(self, db: AsyncSession, *, project_id: str) -> Project | None:
        """
        Fetches a project by its string-based project_id (e.g., GAS-GA01-DRS-001).
        This is a simplified version of get_project_with_status that omits comment history.
        """
        logger.debug("GET_BY_PROJECT_ID | project_id=%s", project_id)
        query = self._apply_eager_loading(select(self.model)).where(
            self.model.project_id == project_id,
            self.model.is_deleted == 0
        )
        result = await db.execute(query)
        project = result.unique().scalar_one_or_none()

        if not project:
            logger.debug("GET_BY_PROJECT_ID | project_id=%s not found", project_id)
            return None

        await self._load_documents(db, project)
        self._hydrate_project_response(project)
        db.expunge(project)

        return project

    async def get_edit_history(
            self,
            db: AsyncSession,
            *,
            project_id: int,
            history_type: str = "all",
            page: int = 1,
            per_page: int = 20,
            sort_by: str = "date",
            sort_order: str = "desc",
            user_role: Optional[UserRole] = None,
            include_related_assignments: bool = True,
    ) -> tuple[list[schemas.ProjectEditHistoryOut], int]:
        """
        Retrieves partitioned edit history for a project.

        MODIFICATIONS MADE FOR PRODUCTION:
        1. Added 'actor_lookup' block after row execution to resolve Unique IDs for the 'Last Update By' column.
        2. Added 'supervisor_unique_id_lookup' to resolve SUP IDs for names in history strings.
        3. In the final 'items' list, wrapped name values in '_extract_person_name_from_history_value'
           to remove bracketed IDs for a clean UI.
        4. Added 'updated_by_unique_id' mapping to the schema output.
        """
        logger.debug(
            "GET_EDIT_HISTORY | project_id=%s history_type=%s page=%s per_page=%s sort_by=%s sort_order=%s user_role=%s",
            project_id, history_type, page, per_page, sort_by, sort_order, user_role,
        )
        # TM should be able to see full project + PESO history for a project.
        effective_user_role = None if user_role == UserRole.TM else user_role

        stmt = select(ProjectEditHistory, User.full_name, User.role).join(
            User, User.id == ProjectEditHistory.updated_by_id, isouter=True
        ).where(ProjectEditHistory.project_id == project_id)

        count_stmt = select(func.count(ProjectEditHistory.id)).join(
            User, User.id == ProjectEditHistory.updated_by_id, isouter=True
        ).where(ProjectEditHistory.project_id == project_id)

        # --- Partitioning Logic ---
        if history_type == self.PROJECT_HISTORY_TYPE:
            stmt = stmt.where(ProjectEditHistory.history_type == self.PROJECT_HISTORY_TYPE)
            count_stmt = count_stmt.where(ProjectEditHistory.history_type == self.PROJECT_HISTORY_TYPE)

        elif history_type == self.SUPERVISOR_HISTORY_TYPE:
            stmt = stmt.where(ProjectEditHistory.history_type == self.SUPERVISOR_HISTORY_TYPE)
            count_stmt = count_stmt.where(ProjectEditHistory.history_type == self.SUPERVISOR_HISTORY_TYPE)

        elif history_type == self.PESO_HISTORY_TYPE:
            stmt = stmt.where(ProjectEditHistory.history_type == self.PESO_HISTORY_TYPE)
            count_stmt = count_stmt.where(ProjectEditHistory.history_type == self.PESO_HISTORY_TYPE)

        if effective_user_role is not None:
            if include_related_assignments:
                assignment_fields = ["Contractor Assigned", "TPI Assigned", "Assign supervisor"]
                stmt = stmt.where(
                    or_(
                        User.role == effective_user_role,
                        ProjectEditHistory.field_name.in_(assignment_fields),
                    )
                )
                count_stmt = count_stmt.where(
                    or_(
                        User.role == effective_user_role,
                        ProjectEditHistory.field_name.in_(assignment_fields),
                    )
                )
            else:
                stmt = stmt.where(User.role == effective_user_role)
                count_stmt = count_stmt.where(User.role == effective_user_role)

        # Label updated to match Figma 'Assign supervisor'
        pending_supervisor_condition = and_(
            ProjectEditHistory.field_name == "Assign supervisor",
            or_(
                ProjectEditHistory.updated_value.is_(None),
                ProjectEditHistory.updated_value == "Unassigned",
                ProjectEditHistory.updated_value == "Supervisor Assignment Pending",
            ),
        )
        if history_type != self.PESO_HISTORY_TYPE:
            stmt = stmt.where(~pending_supervisor_condition)
            count_stmt = count_stmt.where(~pending_supervisor_condition)

        sort_map = {
            "date": ProjectEditHistory.created_date,
            "last_updated_by": func.lower(func.coalesce(User.full_name, "")),
            "field_name": func.lower(ProjectEditHistory.field_name),
            "id": ProjectEditHistory.id,
            "user_role": User.role,
        }
        sort_column = sort_map.get(sort_by, ProjectEditHistory.created_date)
        if sort_order == "asc":
            stmt = stmt.order_by(sort_column.asc(), ProjectEditHistory.id.asc())
        else:
            stmt = stmt.order_by(sort_column.desc(), ProjectEditHistory.id.desc())

        offset = (page - 1) * per_page
        stmt = stmt.offset(offset).limit(per_page)

        total_count = (await db.execute(count_stmt)).scalar_one()
        rows = (await db.execute(stmt)).all()

        # --- 1. RESOLVE ACTOR UNIQUE IDs (For "Last update by" column) ---
        actor_ids = {entry.updated_by_id for entry, _, _ in rows}
        actor_lookup: dict[int, str] = {}
        if actor_ids:
            # Check Contractors
            c_res = await db.execute(
                select(Contractor.user_id, Contractor.contractor_unique_id)
                .where(Contractor.user_id.in_(actor_ids))
            )
            for uid, unique_id in c_res.all():
                actor_lookup[uid] = unique_id
            # Check TPIs
            t_res = await db.execute(
                select(TpiEngineer.user_id, TpiEngineer.tpi_unique_id)
                .where(TpiEngineer.user_id.in_(actor_ids))
            )
            for uid, unique_id in t_res.all():
                actor_lookup[uid] = unique_id

        # --- 2. BUILD LOOKUPS FOR VALUES (To resolve names to IDs) ---
        contractor_names = {
                               self._extract_person_name_from_history_value(entry.previous_value)
                               for entry, _, _ in rows
                               if entry.field_name == "Contractor Assigned" and entry.previous_value
                           } | {
                               self._extract_person_name_from_history_value(entry.updated_value)
                               for entry, _, _ in rows
                               if entry.field_name == "Contractor Assigned" and entry.updated_value
                           }

        tpi_names = {
                        self._extract_person_name_from_history_value(entry.previous_value)
                        for entry, _, _ in rows
                        if entry.field_name == "TPI Assigned" and entry.previous_value
                    } | {
                        self._extract_person_name_from_history_value(entry.updated_value)
                        for entry, _, _ in rows
                        if entry.field_name == "TPI Assigned" and entry.updated_value
                    }

        supervisor_names = {
                               self._extract_person_name_from_history_value(entry.previous_value)
                               for entry, _, _ in rows
                               if entry.field_name == "Assign supervisor" and entry.previous_value
                           } | {
                               self._extract_person_name_from_history_value(entry.updated_value)
                               for entry, _, _ in rows
                               if entry.field_name == "Assign supervisor" and entry.updated_value
                           }

        contractor_names.discard(None)
        tpi_names.discard(None)
        supervisor_names.discard(None)

        contractor_unique_id_lookup: dict[str, str] = {}
        if contractor_names:
            result = await db.execute(
                select(Contractor.contractor_name, Contractor.contractor_unique_id)
                .where(Contractor.contractor_name.in_(contractor_names))
            )
            contractor_unique_id_lookup = {row[0]: row[1] for row in result.all()}

        tpi_unique_id_lookup: dict[str, str] = {}
        if tpi_names:
            result = await db.execute(
                select(TpiEngineer.engineer_name, TpiEngineer.tpi_unique_id)
                .where(TpiEngineer.engineer_name.in_(tpi_names))
            )
            tpi_unique_id_lookup = {row[0]: row[1] for row in result.all()}

        supervisor_unique_id_lookup: dict[str, str] = {}
        if supervisor_names:
            result = await db.execute(
                select(Supervisor.full_name, Supervisor.supervisor_unique_id)
                .where(Supervisor.full_name.in_(supervisor_names))
            )
            supervisor_unique_id_lookup = {row[0]: row[1] for row in result.all()}

        # Build document-id lookup
        doc_paths = {
            p.strip()
            for entry, _, _ in rows
            for p in (entry.previous_document_path, entry.updated_document_path)
            if p and str(p).strip()
        }
        doc_basenames = {os.path.basename(p) for p in doc_paths}
        document_id_lookup: dict[str, str] = {}
        if doc_paths or doc_basenames:
            result = await db.execute(
                select(Document.id, Document.file_key, Document.file_name)
                .where(
                    or_(
                        Document.file_key.in_(list(doc_paths)) if doc_paths else False,
                        Document.file_name.in_(list(doc_basenames)) if doc_basenames else False,
                    ),
                    Document.is_deleted == 0,
                )
            )
            for doc_id, file_key, file_name in result.all():
                doc_id_str = str(doc_id)
                if file_key:
                    document_id_lookup[str(file_key).strip()] = doc_id_str
                if file_name:
                    document_id_lookup[str(file_name).strip()] = doc_id_str

        # Filter out supervisor assignment side-effect rows
        filtered_rows = []
        skip_next_supervisor = False
        for idx, (entry, user_name, user_role_val) in enumerate(rows):
            if entry.field_name == "Contractor Assigned" and entry.updated_value in ("Unassigned", None):
                if idx + 1 < len(rows):
                    next_entry = rows[idx + 1][0]
                    if next_entry.field_name == "Assign supervisor" and next_entry.updated_value in ("Unassigned",
                                                                                                     None):
                        skip_next_supervisor = True
            elif skip_next_supervisor and entry.field_name == "Assign supervisor" and entry.updated_value in (
                    "Unassigned", None):
                skip_next_supervisor = False
                continue
            filtered_rows.append((entry, user_name, user_role_val))

        items = [
            schemas.ProjectEditHistoryOut(
                id=entry.id,
                history_type=entry.history_type,
                field_name=entry.field_name,
                # --- Requirement: Clean name (No ID in string) ---
                previous_value=(
                    self._format_scmh_value(entry.previous_value)
                    if entry.field_name == "DRS Capacity (SCMH)"
                    else self._extract_person_name_from_history_value(
                        self._format_assignment_history_value(entry.field_name, entry.previous_value)
                    )
                ),
                updated_value=(
                    self._format_scmh_value(entry.updated_value)
                    if entry.field_name == "DRS Capacity (SCMH)"
                    else self._extract_person_name_from_history_value(
                        self._format_assignment_history_value(entry.field_name, entry.updated_value)
                    )
                ),
                previous_validity=entry.previous_value if entry.history_type == self.PESO_HISTORY_TYPE else None,
                new_validity=entry.updated_value if entry.history_type == self.PESO_HISTORY_TYPE else None,
                previous_document_path=entry.previous_document_path,
                updated_document_path=entry.updated_document_path,
                view_document=entry.updated_document_path if entry.history_type == self.PESO_HISTORY_TYPE else None,
                updated_by=user_name,
                updated_by_id=entry.updated_by_id,
                updated_by_role=user_role_val.value if user_role_val is not None else None,
                # --- Requirement: Last update by actor ID (CON-001) ---
                updated_by_unique_id=actor_lookup.get(entry.updated_by_id),
                created_date=entry.created_date,
                previous_contractor_unique_id=(
                    self._extract_unique_id_from_history_value(entry.previous_value)
                    or contractor_unique_id_lookup.get(
                        self._extract_person_name_from_history_value(entry.previous_value) or "")
                    if entry.field_name == "Contractor Assigned" and entry.previous_value
                    else None
                ),
                contractor_unique_id=(
                    self._extract_unique_id_from_history_value(entry.updated_value)
                    or contractor_unique_id_lookup.get(
                        self._extract_person_name_from_history_value(entry.updated_value) or "")
                    if entry.field_name == "Contractor Assigned" and entry.updated_value
                    else None
                ),
                previous_tpi_unique_id=(
                    self._extract_unique_id_from_history_value(entry.previous_value)
                    or tpi_unique_id_lookup.get(
                        self._extract_person_name_from_history_value(entry.previous_value) or "")
                    if entry.field_name == "TPI Assigned" and entry.previous_value
                    else None
                ),
                tpi_unique_id=(
                    self._extract_unique_id_from_history_value(entry.updated_value)
                    or tpi_unique_id_lookup.get(self._extract_person_name_from_history_value(entry.updated_value) or "")
                    if entry.field_name == "TPI Assigned" and entry.updated_value
                    else None
                ),
                # Resolving Supervisor IDs from either String or Lookup dict
                previous_supervisor_unique_id=(
                    self._extract_unique_id_from_history_value(entry.previous_value)
                    or supervisor_unique_id_lookup.get(
                        self._extract_person_name_from_history_value(entry.previous_value) or "")
                    if entry.field_name == "Assign supervisor" else None
                ),
                supervisor_unique_id=(
                    self._extract_unique_id_from_history_value(entry.updated_value)
                    or supervisor_unique_id_lookup.get(
                        self._extract_person_name_from_history_value(entry.updated_value) or "")
                    if entry.field_name == "Assign supervisor" else None
                ),
                previous_document_id=(
                        self._extract_document_id_from_path(entry.previous_document_path)
                        or document_id_lookup.get((entry.previous_document_path or "").strip())
                        or document_id_lookup.get(os.path.basename((entry.previous_document_path or "").strip()))
                ),
                updated_document_id=(
                        self._extract_document_id_from_path(entry.updated_document_path)
                        or document_id_lookup.get((entry.updated_document_path or "").strip())
                        or document_id_lookup.get(os.path.basename((entry.updated_document_path or "").strip()))
                ),
            )
            for entry, user_name, user_role_val in filtered_rows
        ]

        logger.debug(
            "GET_EDIT_HISTORY_RESULT | project_id=%s total=%s returned=%s",
            project_id, total_count, len(items),
        )
        return items, total_count
    # async def get_edit_history(
    #         self,
    #         db: AsyncSession,
    #         *,
    #         project_id: int,
    #         history_type: str = "all",
    #         page: int = 1,
    #         per_page: int = 20,
    #         sort_by: str = "date",
    #         sort_order: str = "desc",
    #         user_role: Optional[UserRole] = None,
    #         include_related_assignments: bool = True,
    # ) -> tuple[list[schemas.ProjectEditHistoryOut], int]:
    #     logger.debug(
    #         "GET_EDIT_HISTORY | project_id=%s history_type=%s page=%s per_page=%s sort_by=%s sort_order=%s user_role=%s",
    #         project_id, history_type, page, per_page, sort_by, sort_order, user_role,
    #     )
    #     # TM should be able to see full project + PESO history for a project.
    #     effective_user_role = None if user_role == UserRole.TM else user_role
    #
    #     stmt = select(ProjectEditHistory, User.full_name, User.role).join(
    #         User, User.id == ProjectEditHistory.updated_by_id, isouter=True
    #     ).where(ProjectEditHistory.project_id == project_id)
    #
    #     count_stmt = select(func.count(ProjectEditHistory.id)).join(
    #         User, User.id == ProjectEditHistory.updated_by_id, isouter=True
    #     ).where(ProjectEditHistory.project_id == project_id)
    #
    #     # --- CHANGE START: Partitioning Logic ---
    #     if history_type == self.PROJECT_HISTORY_TYPE:
    #         # Strictly show ONLY 'project' type; this stops supervisor rows from appearing here
    #         stmt = stmt.where(ProjectEditHistory.history_type == self.PROJECT_HISTORY_TYPE)
    #         count_stmt = count_stmt.where(ProjectEditHistory.history_type == self.PROJECT_HISTORY_TYPE)
    #
    #     elif history_type == self.SUPERVISOR_HISTORY_TYPE:
    #         # Strictly show ONLY 'supervisor' type for the Site Dashboard
    #         stmt = stmt.where(ProjectEditHistory.history_type == self.SUPERVISOR_HISTORY_TYPE)
    #         count_stmt = count_stmt.where(ProjectEditHistory.history_type == self.SUPERVISOR_HISTORY_TYPE)
    #
    #     elif history_type == self.PESO_HISTORY_TYPE:
    #         stmt = stmt.where(ProjectEditHistory.history_type == self.PESO_HISTORY_TYPE)
    #         count_stmt = count_stmt.where(ProjectEditHistory.history_type == self.PESO_HISTORY_TYPE)
    #     # --- CHANGE END ---
    #
    #     if effective_user_role is not None:
    #         if include_related_assignments:
    #             # Added 'Assign supervisor' to this list to ensure visibility context
    #             assignment_fields = ["Contractor Assigned", "TPI Assigned", "Assign supervisor"]
    #             stmt = stmt.where(
    #                 or_(
    #                     User.role == effective_user_role,
    #                     ProjectEditHistory.field_name.in_(assignment_fields),
    #                 )
    #             )
    #             count_stmt = count_stmt.where(
    #                 or_(
    #                     User.role == effective_user_role,
    #                     ProjectEditHistory.field_name.in_(assignment_fields),
    #                 )
    #             )
    #         else:
    #             stmt = stmt.where(User.role == effective_user_role)
    #             count_stmt = count_stmt.where(User.role == effective_user_role)
    #
    #     # --- CHANGE: Label updated to match Figma 'Assign supervisor' ---
    #     pending_supervisor_condition = and_(
    #         ProjectEditHistory.field_name == "Assign supervisor",
    #         or_(
    #             ProjectEditHistory.updated_value.is_(None),
    #             ProjectEditHistory.updated_value == "Unassigned",
    #             ProjectEditHistory.updated_value == "Supervisor Assignment Pending",
    #         ),
    #     )
    #     if history_type != self.PESO_HISTORY_TYPE:
    #         stmt = stmt.where(~pending_supervisor_condition)
    #         count_stmt = count_stmt.where(~pending_supervisor_condition)
    #
    #     sort_map = {
    #         "date": ProjectEditHistory.created_date,
    #         "last_updated_by": func.lower(func.coalesce(User.full_name, "")),
    #         "field_name": func.lower(ProjectEditHistory.field_name),
    #         "id": ProjectEditHistory.id,
    #         "user_role": User.role,
    #     }
    #     sort_column = sort_map.get(sort_by, ProjectEditHistory.created_date)
    #     if sort_order == "asc":
    #         stmt = stmt.order_by(sort_column.asc(), ProjectEditHistory.id.asc())
    #     else:
    #         stmt = stmt.order_by(sort_column.desc(), ProjectEditHistory.id.desc())
    #
    #     offset = (page - 1) * per_page
    #     stmt = stmt.offset(offset).limit(per_page)
    #
    #     total_count = (await db.execute(count_stmt)).scalar_one()
    #     rows = (await db.execute(stmt)).all()
    #
    #     # Build lookups for contractor and TPI unique IDs by name
    #     contractor_names = {
    #                            self._extract_person_name_from_history_value(entry.previous_value)
    #                            for entry, _, _ in rows
    #                            if entry.field_name == "Contractor Assigned" and entry.previous_value
    #                        } | {
    #                            self._extract_person_name_from_history_value(entry.updated_value)
    #                            for entry, _, _ in rows
    #                            if entry.field_name == "Contractor Assigned" and entry.updated_value
    #                        }
    #
    #     tpi_names = {
    #                     self._extract_person_name_from_history_value(entry.previous_value)
    #                     for entry, _, _ in rows
    #                     if entry.field_name == "TPI Assigned" and entry.previous_value
    #                 } | {
    #                     self._extract_person_name_from_history_value(entry.updated_value)
    #                     for entry, _, _ in rows
    #                     if entry.field_name == "TPI Assigned" and entry.updated_value
    #                 }
    #
    #     # --- NEW: Lookup for Supervisor Names/IDs ---
    #     supervisor_names = {
    #                            self._extract_person_name_from_history_value(entry.previous_value)
    #                            for entry, _, _ in rows
    #                            if entry.field_name == "Assign supervisor" and entry.previous_value
    #                        } | {
    #                            self._extract_person_name_from_history_value(entry.updated_value)
    #                            for entry, _, _ in rows
    #                            if entry.field_name == "Assign supervisor" and entry.updated_value
    #                        }
    #
    #     contractor_names.discard(None)
    #     tpi_names.discard(None)
    #     supervisor_names.discard(None)
    #
    #     contractor_unique_id_lookup: dict[str, str] = {}
    #     if contractor_names:
    #         result = await db.execute(
    #             select(Contractor.contractor_name, Contractor.contractor_unique_id)
    #             .where(Contractor.contractor_name.in_(contractor_names))
    #         )
    #         contractor_unique_id_lookup = {row[0]: row[1] for row in result.all()}
    #
    #     tpi_unique_id_lookup: dict[str, str] = {}
    #     if tpi_names:
    #         result = await db.execute(
    #             select(TpiEngineer.engineer_name, TpiEngineer.tpi_unique_id)
    #             .where(TpiEngineer.engineer_name.in_(tpi_names))
    #         )
    #         tpi_unique_id_lookup = {row[0]: row[1] for row in result.all()}
    #
    #     # --- NEW: Supervisor ID Lookup Query ---
    #     supervisor_unique_id_lookup: dict[str, str] = {}
    #     if supervisor_names:
    #         result = await db.execute(
    #             select(Supervisor.full_name, Supervisor.supervisor_unique_id)
    #             .where(Supervisor.full_name.in_(supervisor_names))
    #         )
    #         supervisor_unique_id_lookup = {row[0]: row[1] for row in result.all()}
    #
    #     # Build document-id lookup for history rows where document path stores file key/file name.
    #     doc_paths = {
    #         p.strip()
    #         for entry, _, _ in rows
    #         for p in (entry.previous_document_path, entry.updated_document_path)
    #         if p and str(p).strip()
    #     }
    #     doc_basenames = {os.path.basename(p) for p in doc_paths}
    #     document_id_lookup: dict[str, str] = {}
    #     if doc_paths or doc_basenames:
    #         result = await db.execute(
    #             select(Document.id, Document.file_key, Document.file_name)
    #             .where(
    #                 or_(
    #                     Document.file_key.in_(list(doc_paths)) if doc_paths else False,
    #                     Document.file_name.in_(list(doc_basenames)) if doc_basenames else False,
    #                 ),
    #                 Document.is_deleted == 0,
    #             )
    #         )
    #         for doc_id, file_key, file_name in result.all():
    #             doc_id_str = str(doc_id)
    #             if file_key:
    #                 document_id_lookup[str(file_key).strip()] = doc_id_str
    #             if file_name:
    #                 document_id_lookup[str(file_name).strip()] = doc_id_str
    #
    #     # Filter out supervisor assignment rows that are a side-effect of contractor removal
    #     filtered_rows = []
    #     skip_next_supervisor = False
    #     for idx, (entry, user_name, user_role_val) in enumerate(rows):
    #         if (
    #                 entry.field_name == "Contractor Assigned"
    #                 and entry.updated_value in ("Unassigned", None)
    #         ):
    #             # If the next row is a supervisor unassignment, skip it
    #             if idx + 1 < len(rows):
    #                 next_entry = rows[idx + 1][0]
    #                 # Update label here too
    #                 if (
    #                         next_entry.field_name == "Assign supervisor"
    #                         and next_entry.updated_value in ("Unassigned", None)
    #                 ):
    #                     skip_next_supervisor = True
    #         elif skip_next_supervisor and entry.field_name == "Assign supervisor" and entry.updated_value in (
    #                 "Unassigned", None):
    #             skip_next_supervisor = False
    #             continue
    #         filtered_rows.append((entry, user_name, user_role_val))
    #
    #     items = [
    #         schemas.ProjectEditHistoryOut(
    #             id=entry.id,
    #             history_type=entry.history_type,
    #             field_name=entry.field_name,
    #             previous_value=(
    #                 self._format_scmh_value(entry.previous_value)
    #                 if entry.field_name == "DRS Capacity (SCMH)"
    #                 else self._ensure_assignment_value_has_id(
    #                     entry.field_name,
    #                     self._format_assignment_history_value(entry.field_name, entry.previous_value),
    #                     contractor_unique_id_lookup,
    #                     tpi_unique_id_lookup,
    #                     supervisor_unique_id_lookup,  # Passed lookup dict here
    #                 )
    #             ),
    #             updated_value=(
    #                 self._format_scmh_value(entry.updated_value)
    #                 if entry.field_name == "DRS Capacity (SCMH)"
    #                 else self._ensure_assignment_value_has_id(
    #                     entry.field_name,
    #                     self._format_assignment_history_value(entry.field_name, entry.updated_value),
    #                     contractor_unique_id_lookup,
    #                     tpi_unique_id_lookup,
    #                     supervisor_unique_id_lookup,  # Passed lookup dict here
    #                 )
    #             ),
    #             previous_validity=entry.previous_value if entry.history_type == self.PESO_HISTORY_TYPE else None,
    #             new_validity=entry.updated_value if entry.history_type == self.PESO_HISTORY_TYPE else None,
    #             previous_document_path=entry.previous_document_path,
    #             updated_document_path=entry.updated_document_path,
    #             view_document=entry.updated_document_path if entry.history_type == self.PESO_HISTORY_TYPE else None,
    #             updated_by=user_name,
    #             updated_by_id=entry.updated_by_id,
    #             updated_by_role=user_role_val.value if user_role_val is not None else None,
    #             created_date=entry.created_date,
    #             previous_contractor_unique_id=(
    #                 self._extract_unique_id_from_history_value(entry.previous_value)
    #                 or contractor_unique_id_lookup.get(
    #                     self._extract_person_name_from_history_value(entry.previous_value) or "")
    #                 if entry.field_name == "Contractor Assigned" and entry.previous_value
    #                 else None
    #             ),
    #             contractor_unique_id=(
    #                 self._extract_unique_id_from_history_value(entry.updated_value)
    #                 or contractor_unique_id_lookup.get(
    #                     self._extract_person_name_from_history_value(entry.updated_value) or "")
    #                 if entry.field_name == "Contractor Assigned" and entry.updated_value
    #                 else None
    #             ),
    #             previous_tpi_unique_id=(
    #                 self._extract_unique_id_from_history_value(entry.previous_value)
    #                 or tpi_unique_id_lookup.get(
    #                     self._extract_person_name_from_history_value(entry.previous_value) or "")
    #                 if entry.field_name == "TPI Assigned" and entry.previous_value
    #                 else None
    #             ),
    #             tpi_unique_id=(
    #                 self._extract_unique_id_from_history_value(entry.updated_value)
    #                 or tpi_unique_id_lookup.get(self._extract_person_name_from_history_value(entry.updated_value) or "")
    #                 if entry.field_name == "TPI Assigned" and entry.updated_value
    #                 else None
    #             ),
    #             # Populated these specific fields for the Site Dashboard modal
    #             previous_supervisor_unique_id=self._extract_unique_id_from_history_value(
    #                 entry.previous_value) if entry.field_name == "Assign supervisor" else None,
    #             supervisor_unique_id=self._extract_unique_id_from_history_value(
    #                 entry.updated_value) if entry.field_name == "Assign supervisor" else None,
    #             previous_document_id=(
    #                     self._extract_document_id_from_path(entry.previous_document_path)
    #                     or document_id_lookup.get((entry.previous_document_path or "").strip())
    #                     or document_id_lookup.get(os.path.basename((entry.previous_document_path or "").strip()))
    #             ),
    #             updated_document_id=(
    #                     self._extract_document_id_from_path(entry.updated_document_path)
    #                     or document_id_lookup.get((entry.updated_document_path or "").strip())
    #                     or document_id_lookup.get(os.path.basename((entry.updated_document_path or "").strip()))
    #             ),
    #         )
    #         for entry, user_name, user_role_val in filtered_rows
    #     ]
    #
    #     logger.debug(
    #         "GET_EDIT_HISTORY_RESULT | project_id=%s total=%s returned=%s",
    #         project_id, total_count, len(items),
    #     )
    #     return items, total_count

    async def get_dashboard_data(
            self,
            db: AsyncSession,
            *,
            user: User,
            asset_id: Optional[int] = None,
    ) -> dict:
        """
        Retrieves aggregated counts and consolidated activity feed.
        Counts only activities from in-progress projects (excludes Draft and Completed).
        Each project counted ONCE based on its current activity stage.
        """
        try:
            from app.modules.sites.models import Site, SitePersonnelAssociation

            status_lookup = await db.execute(
                select(Status.id, Status.status_name).where(
                    Status.status_name.ilike("in progress")
                )
            )
            status_row = status_lookup.first()
            status_in_progress = status_row[0] if status_row else None

            base_conditions = [self.model.is_deleted == 0]

            if status_in_progress is not None:
                base_conditions.append(self.model.status_id == status_in_progress)
            else:
                # Fallback: exclude Draft (3) and Completed (10)
                base_conditions.append(self.model.status_id.not_in([3, 10]))

            if asset_id:
                base_conditions.append(self.model.asset_id == asset_id)

            if user.role == UserRole.BPCL_ENGINEER:
                base_conditions.append(self.model.created_by == user.id)
                project_ids_query = select(self.model.id).where(and_(*base_conditions))

            elif user.role == UserRole.CONTRACTOR:
                contractor_subq = (
                    select(Contractor.id)
                    .where(Contractor.user_id == user.id)
                    .scalar_subquery()
                )
                base_conditions.append(self.model.contractor_id == contractor_subq)
                project_ids_query = select(self.model.id).where(and_(*base_conditions))

            elif user.role == UserRole.TPI_ENGINEER:
                # DRS: tpi assigned on project row
                # Steel: tpi assigned via site_personnel_associations
                tpi_via_project_subq = (
                    select(TpiEngineer.id)
                    .where(TpiEngineer.user_id == user.id)
                )
                tpi_via_site_subq = (
                    select(Site.project_id)
                    .join(SitePersonnelAssociation, SitePersonnelAssociation.site_id == Site.id)
                    .where(
                        SitePersonnelAssociation.role == UserRole.TPI_ENGINEER,
                        SitePersonnelAssociation.user_id == user.id,
                        Site.is_deleted == 0,
                    )
                )
                base_conditions.append(
                    or_(
                        self.model.tpi_engineer_id.in_(tpi_via_project_subq),  # DRS
                        self.model.id.in_(tpi_via_site_subq),  # Steel
                    )
                )
                project_ids_query = select(self.model.id).where(and_(*base_conditions))

            elif user.role == UserRole.SUPERVISOR:
                # DRS: supervisor assigned on project row
                # Steel: supervisor assigned via site_personnel_associations
                sup_via_project_subq = (
                    select(Supervisor.id)
                    .where(Supervisor.user_id == user.id)
                )
                sup_via_site_subq = (
                    select(Site.project_id)
                    .join(SitePersonnelAssociation, SitePersonnelAssociation.site_id == Site.id)
                    .where(
                        SitePersonnelAssociation.role == UserRole.SUPERVISOR,
                        SitePersonnelAssociation.user_id == user.id,
                        Site.is_deleted == 0,
                    )
                )
                base_conditions.append(
                    or_(
                        self.model.supervisor_id.in_(sup_via_project_subq),  # DRS
                        self.model.id.in_(sup_via_site_subq),  # Steel
                    )
                )
                project_ids_query = select(self.model.id).where(and_(*base_conditions))

            else:
                # ADMIN / TM — see all
                project_ids_query = select(self.model.id).where(and_(*base_conditions))

            project_ids_result = await db.execute(project_ids_query)
            project_ids = list(set(project_ids_result.scalars().all()))
            logger.info(f"Dashboard: Found {len(project_ids)} unique in-progress project IDs for user {user.id}")

            if not project_ids:
                return {"counts": {"install_drs": 0, "equipment": 0, "pneumatic_test": 0, "nitrogen_purging": 0,
                                   "commissioning": 0}, "activities": []}

            projects_query = (
                select(self.model)
                .options(
                    joinedload(self.model.asset),
                    selectinload(self.model.sites).options(
                        selectinload(Site.install_drs_activities),
                        selectinload(Site.equipments),
                        selectinload(Site.pneumatic_test_activities),
                        selectinload(Site.nitrogen_purging_activities),
                        selectinload(Site.commissioning_activities),
                    ),
                )
                .where(self.model.id.in_(project_ids))
            )
            projects_result = await db.execute(projects_query)
            projects_list = projects_result.unique().scalars().all()
            logger.info(f"Dashboard: Loaded {len(projects_list)} project objects from database")

            activity_counts: dict[str, set] = {
                "install_drs": set(),
                "equipment": set(),
                "pneumatic_test": set(),
                "nitrogen_purging": set(),
                "commissioning": set(),
            }
            seen_project_ids: set = set()

            for project in projects_list:
                if project.id in seen_project_ids:
                    logger.warning(f"Dashboard: Duplicate project detected {project.id}")
                    continue
                seen_project_ids.add(project.id)
                self._inject_activity_status(project)
                current_activity = project.current_activity.lower() if project.current_activity else ""

                if "install drs" in current_activity:
                    activity_counts["install_drs"].add(project.id)
                elif "install equipment" in current_activity:
                    activity_counts["equipment"].add(project.id)
                elif "pneumatic testing" in current_activity:
                    activity_counts["pneumatic_test"].add(project.id)
                elif "nitrogen purging" in current_activity:
                    activity_counts["nitrogen_purging"].add(project.id)
                elif "commissioning" in current_activity:
                    activity_counts["commissioning"].add(project.id)

            final_counts = {k: len(v) for k, v in activity_counts.items()}
            total_counted = sum(final_counts.values())
            logger.info(
                f"Dashboard: Activity counts {final_counts}, Total: {total_counted}, Expected: {len(project_ids)}")

            site_ids_res = await db.execute(
                select(Site.id).where(
                    Site.project_id.in_(project_ids),
                    Site.is_deleted == 0,
                )
            )
            site_ids = site_ids_res.scalars().all()

            if not site_ids:
                return {"counts": final_counts, "activities": []}

            all_recent_activities = []
            excluded_statuses = [3, 9, 10]

            activity_tables = [
                (InstallDRS, "Install DRS"),
                (Equipment, "Install equipment"),
                (PneumaticTest, "Pneumatic testing"),
                (NitrogenPurging, "Nitrogen Purging"),
                (Commissioning, "Commissioning"),
            ]

            for model, label in activity_tables:
                stmt = (
                    select(model)
                    .options(
                        joinedload(model.site),
                        joinedload(model.status),
                    )
                    .where(
                        model.site_id.in_(site_ids),
                        model.is_deleted == 0,
                        model.status_id.not_in(excluded_statuses),
                    )
                )
                res = await db.execute(stmt)
                records = res.scalars().all()
                for rec in records:
                    all_recent_activities.append({
                        "activity": label,
                        "activity_status": rec.status.status_name if rec.status else "Unknown",
                        "site_name": rec.site.site_name if rec.site else "Unknown",
                        "site_id": rec.site.site_id if rec.site else "Unknown",
                    })

            all_recent_activities.sort(key=lambda x: x["site_name"], reverse=True)
            return {"counts": final_counts, "activities": all_recent_activities}

        except Exception as e:
            logger.error(f"Error in get_dashboard_data: {str(e)}", exc_info=True)
            raise

    async def _apply_activity_filter(self, db: AsyncSession, query: Select, activity_names: List[str]) -> Select:
        """
        Filter projects by activity names (e.g., 'Install DRS', 'Create Equipment', 'Commissioning').
        Matches projects that have ANY of the specified activities (OR logic).
        Returns the query with activity filter applied, or the original query if filtering fails.

        Uses a savepoint to prevent transaction abort if query execution fails.
        """
        if not activity_names:
            return query

        try:
            # Normalize activity names for matching
            normalized_activities = [name.lower().strip() for name in activity_names]

            # Create a savepoint to isolate this operation
            async with db.begin_nested():
                try:
                    # Create a simpler query to avoid eager loading issues
                    simple_query = select(self.model).where(self.model.is_deleted == 0).distinct()
                    result = await db.execute(simple_query)
                    projects = result.unique().scalars().all()
                except Exception as exe:
                    logger.debug(f"Failed to execute activity filter query: {str(exe)}")
                    # Savepoint will rollback automatically
                    return query

            matched_project_ids = set()
            for project in projects:
                # Inject activity status to compute current_activity
                self._inject_activity_status(project)
                current_activity_normalized = project.current_activity.lower().strip() if project.current_activity else ""

                # Check if any of the requested activities match
                for activity_name in normalized_activities:
                    if activity_name in current_activity_normalized or current_activity_normalized in activity_name:
                        matched_project_ids.add(project.id)
                        break

            # Return filtered query with matched project IDs
            if matched_project_ids:
                return query.where(self.model.id.in_(matched_project_ids))
            else:
                # Return empty result if no matches
                return query.where(self.model.id.in_([]))
        except Exception as e:
            logger.error(f"Unexpected error in _apply_activity_filter: {str(e)}")
            # Return original query if anything fails - prevent transaction errors
            return query

    async def _apply_activity_status_filter(self, db: AsyncSession, query: Select, status_names: List[str]) -> Select:
        """
        Filter projects by activity status (e.g., 'In Progress', 'Completed', 'Yet to start', 'Pending').
        Matches projects that have ANY of the specified activity statuses (OR logic).
        Returns the query with status filter applied, or the original query if filtering fails.

        Uses a savepoint to prevent transaction abort if query execution fails.
        """
        if not status_names:
            return query

        try:
            # Normalize status names for matching
            normalized_statuses = [status.lower().strip() for status in status_names]

            # Create a savepoint to isolate this operation
            async with db.begin_nested():
                try:
                    # Create a simpler query to avoid eager loading issues
                    simple_query = select(self.model).where(self.model.is_deleted == 0).distinct()
                    result = await db.execute(simple_query)
                    projects = result.unique().scalars().all()
                except Exception as exe:
                    logger.debug(f"Failed to execute activity status filter query: {str(exe)}")
                    # Savepoint will rollback automatically
                    return query

            matched_project_ids = set()
            for project in projects:
                # Inject activity status
                self._inject_activity_status(project)
                activity_status_normalized = project.activity_status.lower().strip() if project.activity_status else ""

                # Check if any of the requested statuses match
                for status_name in normalized_statuses:
                    if status_name in activity_status_normalized or activity_status_normalized in status_name:
                        matched_project_ids.add(project.id)
                        break

            # Return filtered query with matched project IDs
            if matched_project_ids:
                return query.where(self.model.id.in_(matched_project_ids))
            else:
                # Return empty result if no matches
                return query.where(self.model.id.in_([]))
        except Exception as e:
            logger.error(f"Unexpected error in _apply_activity_status_filter: {str(e)}")
            # Return original query if anything fails - prevent transaction errors
            return query

    async def get_project_for_display(self, db: AsyncSession, pk_id: int) -> ProjectDisplayOut | None:
        """
        Fetches a project and transforms its data into a Label-Value pair format
        suitable for a UI display card.
        """
        project = await self.get_project_with_status(db, pk_id=pk_id)
        if not project:
            return None

        details_list = []

        details_list.append(LabelValuePair(label="Project ID", value=project.project_id))
        details_list.append(LabelValuePair(label="Project Name", value=project.project_name))
        if project.target_date:
            details_list.append(
                LabelValuePair(label="Project Target Date", value=project.target_date.strftime("%d %b %Y"))
            )

        if project.project_details:
            details = project.project_details

            if details.get("asset_type") == "STEEL_PIPELINE":
                segments = details.get("pipeline_segments", [])
                if segments:
                    diameters = ", ".join([str(s.get("diameter_inch")) for s in segments])
                    details_list.append(LabelValuePair(label="Diameter(s) of Pipeline", value=f"{diameters} inch"))
                if details.get("total_target_length"):
                    details_list.append(
                        LabelValuePair(label="Total Target Length", value=f"{details['total_target_length']:.3f} KM")
                    )

            elif details.get("asset_type") == "DRS":
                if details.get("demand_scm"):
                    details_list.append(LabelValuePair(label="Demand (SCM)", value=details["demand_scm"]))
                if details.get("street_address"):
                    full_address = f"{details['street_address']}, {details['city']}, {details['pincode']}"
                    details_list.append(LabelValuePair(label="Location", value=full_address))

        return ProjectDisplayOut(
            project_details=details_list,
            status=project.status_name
        )

    def build_project_display_response(self, project: Project) -> ProjectDisplayResponse:
        """Build the project-display API payload from a loaded project ORM object."""
        # Ensure equipment_activities is available on the primary site before injecting activity status
        sites = sorted(
            [s for s in (project.sites or []) if getattr(s, "is_deleted", 0) == 0],
            key=lambda s: s.id,
        )
        primary_site = sites[0] if sites else None

        # If equipment_activities not already attached by router, use empty list (JSON-based approach)
        if primary_site and not hasattr(primary_site, "equipment_activities"):
            setattr(primary_site, "equipment_activities", [])

        # Log install_drs data from site
        all_earthing_civil_approved = False
        if primary_site:
            install_drs_data = getattr(primary_site, "install_drs_activities", [])
            if install_drs_data:
                # Filter Earthing and Civil work records
                earthing_civil_work = [rec for rec in install_drs_data if getattr(rec, "sub_activity_type", None) in ('Earthing', 'Civil work') and getattr(rec, "is_deleted", None) == 0]
                
                if earthing_civil_work:
                    # Check if both Earthing and Civil work sub_activity_types exist
                    sub_activity_types = {getattr(rec, "sub_activity_type", None) for rec in earthing_civil_work}
                    if 'Earthing' in sub_activity_types and 'Civil work' in sub_activity_types:
                        # Both exist, check if all have status_id == 9
                        all_earthing_civil_approved = all(getattr(rec, "status_id", None) == 9 for rec in earthing_civil_work)
                    # else: remains False if either is missing

        self._inject_activity_status(project)

        # Use persisted project progress from projects table.
        overall_site_progress = int(getattr(project, "progress_percent", 0) or 0)

        geo_area = project.geo_area
        geo_city = project.city if getattr(project, "city", None) else None
        area_name = project.area_name
        geo_area_obj = ProjectDisplayGeoArea(
            area=area_name,
            city=geo_city,
            geo_area_name=getattr(geo_area, "ga_area_name", None) if geo_area else None,
        )

        project_status_name = None
        if getattr(project, "status", None):
            project_status_name = getattr(project.status, "status_name", None)

        details = project.project_details or {}
        demand_scm_raw = getattr(project, "demand_scm", None)
        if demand_scm_raw is None and isinstance(details, dict):
            demand_scm_raw = details.get("demand_scm")

        demand_scm_value = None
        if isinstance(demand_scm_raw, Decimal):
            demand_scm_value = int(demand_scm_raw) if demand_scm_raw == demand_scm_raw.to_integral_value() else float(
                demand_scm_raw)
        elif isinstance(demand_scm_raw, (int, float)):
            demand_scm_value = int(demand_scm_raw) if float(demand_scm_raw).is_integer() else float(demand_scm_raw)
        elif isinstance(demand_scm_raw, str):
            try:
                parsed = float(demand_scm_raw)
                demand_scm_value = int(parsed) if parsed.is_integer() else parsed
            except ValueError:
                demand_scm_value = None

        is_peso_applicable, is_peso_available, peso_valid_upto = extract_peso_from_details(
            details,
            fallback_available=bool(project.peso_doc_path),
        )

        if isinstance(details, dict):
            # New key is site_activity (support legacy aliases too).
            site_activity_payload = (
                    details.get("site_activity")
                    or details.get("site_activty")
                    or details.get("equipment")
            )
            if site_activity_payload is not None:
                setattr(project, "site_activity", site_activity_payload)

        # Use provisional_extended_target_date if present, else fallback to project.target_date
        target_date = getattr(project, "provisional_extended_target_date", None) or project.target_date
        return ProjectDisplayResponse(
            project=ProjectDisplayProject(
                id=project.id,
                project_id=project.project_id,
                project_name=project.project_name,
                demand_scm=demand_scm_value,
                area_name=area_name,
                geo_area=geo_area_obj,
                start_date=project.start_date,
                target_date=target_date,
                status_name=project_status_name,
                is_peso_applicable=is_peso_applicable,
                is_peso_available=is_peso_available,
                peso_valid_upto=peso_valid_upto,
                peso_document=getattr(project, "peso_document", None),
            ),
            site=ProjectDisplaySite(
                id=primary_site.id if primary_site else None,
                site_id=primary_site.site_id if primary_site else None,
                site_name=primary_site.site_name if primary_site else None,
                current_activity=getattr(project, "current_activity", None),
                activity_status=getattr(project, "activity_status", None),
            ),
            overall_site_progress=overall_site_progress,
            enable_install_drs=all_earthing_civil_approved,
        )

    async def get_project_summary_by_type(
            self,
            db: AsyncSession,
            *,
            asset_type: str,
            user: User,
            pk_id: Optional[int] = None
    ) -> schemas.ProjectSummaryOut:
        """
        Fixed: Handles None project gracefully.
        """
        # Get RBAC-aware project
        project = await self.get_project_with_rbac(db, pk_id=pk_id, user=user)

        if not project:
            raise HTTPException(404, "Project not found or access denied.")

        # Hydrate project to populate provisional_extended_target_date
        self._hydrate_project_response(project)

        # Safe asset check — already eager loaded
        asset_name = project.asset.asset_name if project.asset else ""
        if asset_type.lower() not in asset_name.lower():
            raise HTTPException(404, "Project not found or access denied.")

        # Your existing Steel calc (unchanged + safe)
        available_lengths_dict = None
        total_length = None
        is_steel = "STEEL" in asset_type.upper()

        if is_steel and project.project_details:
            try:
                details = project.project_details
                segments = details.get("pipeline_segments", [])

                budget = {}
                for seg in segments:
                    dia = float(seg.get("diameter_inch", 0))
                    if dia:
                        budget[dia] = budget.get(dia, 0) + float(seg.get("length_km", 0))

                # Use eager-loaded sites — no extra query
                allocated = {}
                for site in (project.sites or []):
                    if site.is_deleted:
                        continue
                    sd = site.site_details or {}
                    dia = float(sd.get("diameter_inch", 0))
                    if dia:
                        allocated[dia] = allocated.get(dia, 0) + float(sd.get("length_km", 0))

                available_lengths_dict = {
                    str(int(dia)) if dia == int(dia) else str(dia): round(total - allocated.get(dia, 0), 3)
                    for dia, total in budget.items()
                }
                total_length = float(details.get("total_target_length") or sum(budget.values()))
            except Exception as e:
                logger.debug(f"Available lengths calc failed: {e}")

        # Response (unchanged)
        # Use provisional_extended_target_date if present, else fallback to project.target_date
        target_date = getattr(project, "provisional_extended_target_date", None) or project.target_date
        details_kwargs = {
            "project_id": project.project_id,
            "project_name": project.project_name,
            "status": project.status.status_name if project.status else "Unknown",
            "start_date": project.start_date,
            "target_date": target_date,
        }

        if is_steel:
            details_kwargs["total_target_length"] = total_length
        else:
            details_kwargs["area"] = project.area_name or (project.geo_area.ga_area_name if project.geo_area else None)

        return schemas.ProjectSummaryOut(
            project_details=schemas.ProjectSummaryDetails(**details_kwargs),
            available_length=available_lengths_dict if is_steel else None
        )

    async def get_project_with_rbac(
            self,
            db: AsyncSession,
            pk_id: Optional[int] = None,
            project_id: Optional[str] = None,
            user: User = None
    ) -> Optional[Project]:
        """
        Production single project fetch — 1 indexed query with RBAC.
        Replaces get_project_with_status + _check_project_access.
        """
        if pk_id is None and project_id is None:
            raise ValueError("pk_id or project_id required")

        # Reuse your existing RBAC logic from list_projects
        from app.core.filters import ProjectFilterParams
        params = ProjectFilterParams(_user_role=user.role.value if user else None)
        query = build_project_base_query(self.model, params, user)

        # Indexed filter (PK or project_id)
        if pk_id is not None:
            query = query.where(self.model.id == pk_id)
        else:
            query = query.where(self.model.project_id == project_id)

        # Your existing eager loading
        query = self._apply_eager_loading(query)

        result = await db.execute(query)
        project = result.unique().scalar_one_or_none()
        if project:
            db.expunge(project)
        return project


service = ProjectService(Project)
