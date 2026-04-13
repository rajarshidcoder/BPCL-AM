from __future__ import annotations
import logging
from datetime import datetime, date

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, joinedload
from sqlalchemy import select, Select, func
from typing import List, Optional, Dict
from app.modules.comments.service import service as comment_service
from starlette import status

from app.modules.common.base_service import BaseService
from app.core.enums import UserRole
from app.modules.users.models import User
from app.modules.projects.models import Project
from app.modules.notifications.service import NotificationService
from .models import Site, SitePersonnelAssociation
from .schemas import SiteCreate, SiteUpdate, SiteDisplayOut, LabelValuePair, ActivityCard, ActivityGroup, \
    SteelActivityDashboardOut
from ..comments.schemas import CommentCreate
from ..supervisor.models import Supervisor
from ..tpi_engineers.models import TpiEngineer
from ..documents.models import Document
from ..documents.schemas import DocumentOut
from app.modules.projects.service import service as project_service
from app.modules.activities.models import SiteActivity, MasterActivity
from app.modules.activities.service import activity_slug
from app.modules.assets.models import Asset
from app.modules.equipments.models import Equipment
from app.modules.utils.dashboard_helpers import (
    get_layout_for_asset, build_activity_dashboard,
)

logger = logging.getLogger(__name__)

PRE_CONSTRUCTION_REQUIRED_DOCS = {
    'noc_authority_approval': 'NOC/Authority Approval',
    'material_test_certificate': 'Material Test Certificate',
    'welder_qualification_test': 'Welder Qualification Test',
    'welding_procedure_specification': 'Welding Procedure Specification',
    'electrode_qualification_test_report': 'Electrode Qualification Test Report',
    'undertaking_by_contractor_for_destructive_testing': 'Undertaking by Contractor for Destructive Testing'
}


def _get_effective_project_end_date(project: Project) -> Optional[date]:
    """Prefer provisional_extended_target_date from details; fallback to target_date."""
    details = getattr(project, "project_details", None) or {}
    provisional_raw = details.get("provisional_extended_target_date")

    if isinstance(provisional_raw, date):
        return provisional_raw
    if isinstance(provisional_raw, str) and provisional_raw:
        try:
            return date.fromisoformat(provisional_raw)
        except ValueError:
            pass

    return project.target_date

def normalize_document_category(key: str) -> str:
    import re
    # Replace slash and space with underscore, and then camel to snake
    s = key.replace('/', '_').replace(' ', '_')
    s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', s)
    return re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1).lower().replace('__', '_')


class SiteService(BaseService[Site, SiteCreate, SiteUpdate]):
    async def _load_documents(self, db: AsyncSession, site: Site):
        """Load and attach documents for a Site, categorized using the
        site's `pre_construction_docs` mapping where available.

        This queries `Document` rows with owner_type='site' and owner_id=site.id,
        then categorizes them into the site's `site_documents` structure.
        """
        try:
            result = await db.execute(
                select(Document)
                .where(Document.owner_type == "site")
                .where(Document.owner_id == site.id)
                .where(Document.is_deleted == 0)
            )
            documents = result.scalars().all()

            # Default category buckets matching Site CategorizedDocuments
            categorized_docs = {
                'rou_site_image': [],
                'rou_clearance_report': [],
                'noc_authority_approval': [],
                'material_test_certificate': [],
                'welder_qualification_test': [],
                'welding_procedure_specification': [],
                'electrode_qualification_test_report': [],
                'undertaking_by_contractor_for_destructive_testing': [],
                'other': []
            }

            # Use the site's pre_construction_docs mapping (paths) if present
            docs_map = site.pre_construction_docs or {}
            if isinstance(docs_map, list):
                docs_map = {'other': docs_map}

            # Build mapping from stored paths -> category
            doc_category_map: dict[str, str] = {}
            for category, paths in docs_map.items():
                normalized = normalize_document_category(category)
                if normalized not in categorized_docs:
                    categorized_docs[normalized] = []
                if isinstance(paths, list):
                    for p in paths:
                        doc_category_map[p] = normalized

            # Categorize documents by matching file_key/file_name against mapped paths
            for doc in documents:
                matched = None
                for path, cat in doc_category_map.items():
                    try:
                        if doc.file_key == path or doc.file_name == path or path in (doc.file_key or '') or (doc.file_key or '').endswith(path):
                            matched = cat
                            break
                    except Exception:
                        continue

                if matched:
                    categorized_docs[matched].append(doc)
                else:
                    categorized_docs['other'].append(doc)

            # Convert ORM models to schema objects
            converted = {}
            for cat, docs in categorized_docs.items():
                converted[cat] = [DocumentOut.model_validate(d) for d in docs]

            site.site_documents = converted

        except Exception as e:
            logger.error(f"Error loading site documents for site {site.id}: {str(e)}", exc_info=True)
            site.site_documents = {
                'rou_site_image': [],
                'rou_clearance_report': [],
                'noc_authority_approval': [],
                'material_test_certificate': [],
                'welder_qualification_test': [],
                'welding_procedure_specification': [],
                'electrode_qualification_test_report': [],
                'undertaking_by_contractor_for_destructive_testing': [],
                'other': []
            }


    def _apply_eager_loading(self, query: Select) -> Select:
        query = super()._apply_eager_loading(query)
        return query.options(
            joinedload(self.model.geo_area),
            joinedload(self.model.status),
            joinedload(self.model.project).options(joinedload(Project.supervisor)),

            # --- THE FIX FOR PERSONNEL LIST ---
            selectinload(self.model.personnel).options(
                # Load the User object linked to the association
                joinedload(SitePersonnelAssociation.user).options(
                    # Load the profiles attached to that User
                    selectinload(User.supervisor),
                    selectinload(User.tpi_engineer),
                    selectinload(User.contractor),
                    selectinload(User.specialized_assets)
                )
            ),
            selectinload(self.model.install_drs_activities),
            selectinload(self.model.nitrogen_purging_activities),
            selectinload(self.model.toolbox_talks),
            selectinload(self.model.equipments),
            selectinload(self.model.pneumatic_test_activities),
            selectinload(self.model.commissioning_activities)
        )

    async def _calc_available_length(
            self, db: AsyncSession, project: Project, site_details: dict, exclude_site_id: Optional[int] = None
    ) -> float:
        """Calculate remaining length for the diameter specified in *site_details*.
        Returns the remaining (budgeted – already allocated) length in km.
        """
        asset_name = project.asset.asset_name.upper() if project.asset else ""
        if "STEEL" not in asset_name:
            return 0.0

        project_segments = (project.project_details or {}).get("pipeline_segments", [])
        if not project_segments:
            raise ValueError(f"Project {project.project_id} has no defined pipeline segments.")

        # Build budget dict: diameter → total length
        project_budget = {
            float(seg.get("diameter_inch")): float(seg.get("length_km"))
            for seg in project_segments
        }

        dia = float(site_details.get("diameter_inch", 0))
        if dia not in project_budget:
            raise ValueError(f"Diameter {dia}-inch is not budgeted for this project.")

        # Sum allocated lengths for this diameter across all sites (excluding the current one if needed)
        existing_sites = await self.get_by_project(db, project_id=project.id)
        allocated = 0.0
        for s in existing_sites:
            if exclude_site_id and s.id == exclude_site_id:
                continue
            s_details = s.site_details or {}
            s_dia = float(s_details.get("diameter_inch", 0))
            if s_dia == dia:
                allocated += float(s_details.get("length_km", 0))

        remaining = project_budget[dia] - allocated
        return round(remaining, 3)

    async def _validate_steel_pipeline_constraints(
            self, db: AsyncSession, project: Project, obj_in: SiteCreate, exclude_site_id: Optional[int] = None
    ):
        """
        Validates pipeline sites against Project budget and chainage overlaps,
        correctly isolating validation per pipe diameter.
        """
        if "STEEL" not in (project.asset.asset_name.upper() if project.asset else ""):
            return

        project_segments = (project.project_details or {}).get("pipeline_segments", [])
        if not project_segments:
            raise ValueError(f"Project {project.project_id} has no pipeline segments budgeted.")

        project_budget = {float(s["diameter_inch"]): float(s["length_km"]) for s in project_segments}
        new_details = obj_in.site_details or {}
        new_diameter = float(new_details.get("diameter_inch", 0))

        if new_diameter not in project_budget:
            raise ValueError(f"Diameter {new_diameter}-inch is not budgeted for this project.")

        # Fetch all other sites ONCE
        existing_sites_query = select(Site).where(Site.project_id == project.id, Site.is_deleted == 0)
        if exclude_site_id:
            existing_sites_query = existing_sites_query.where(Site.id != exclude_site_id)

        existing_sites = (await db.execute(existing_sites_query)).scalars().all()

        # Group existing sites by diameter for efficient processing
        sites_by_diameter: Dict[float, List[Site]] = {}
        for site in existing_sites:
            s_dia = float((site.site_details or {}).get("diameter_inch", 0))
            if s_dia not in sites_by_diameter:
                sites_by_diameter[s_dia] = []
            sites_by_diameter[s_dia].append(site)

        # 1. VALIDATE OVERLAP (Only against sites with the SAME diameter)
        new_start = new_details.get("chainage_from")
        new_end = new_details.get("chainage_to")

        if new_start is not None and new_end is not None:
            # Get only the sites that match the new site's diameter
            relevant_sites = sites_by_diameter.get(new_diameter, [])
            for site in relevant_sites:
                ex_details = site.site_details or {}
                ex_start = ex_details.get("chainage_from")
                ex_end = ex_details.get("chainage_to")

                # The overlap check now runs ONLY on the correct subset of sites
                if all(isinstance(v, (int, float)) for v in [ex_start, ex_end]):
                    if not (new_end <= ex_start or new_start >= ex_end):
                        raise ValueError(
                            f"Chainage overlap with Site {site.site_id} ({ex_start}-{ex_end} KM) of the same diameter.")

        # 2. VALIDATE BUDGET
        # Calculate total allocated length for each diameter
        allocated_lengths = {
            dia: sum(float((s.site_details or {}).get("length_km", 0)) for s in site_list)
            for dia, site_list in sites_by_diameter.items()
        }

        current_allocated = allocated_lengths.get(new_diameter, 0)
        budgeted_length = project_budget.get(new_diameter, 0)
        new_length = float(new_details.get("length_km", 0))

        if (current_allocated + new_length) > (budgeted_length + 0.001):  # Use tolerance for float comparison
            raise ValueError(
                f"Length for {new_diameter}-inch pipe exceeds project budget. "
                f"Remaining: {budgeted_length - current_allocated:.3f} KM, "
                f"Requested: {new_length:.3f} KM."
            )

    async def _validate_site_dates(self, project: Project, start_date: Optional[datetime], target_date: Optional[datetime]):
        """
        Validates that site dates are within the project's start and target dates.
        """
        proj_start = project.start_date
        proj_target = _get_effective_project_end_date(project)

        if not proj_start or not proj_target:
            # If project dates are not set, we might want to skip validation or enforce them.
            # Based on the requirement, we'll skip if not set, but log it.
            logger.warning(f"Project {project.project_id} is missing start_date or target_date. Skipping site date validation.")
            return

        if start_date:
            s_date = start_date.date() if isinstance(start_date, datetime) else start_date
            if s_date < proj_start:
                raise ValueError(f"Site start date ({s_date}) cannot be before project start date ({proj_start}).")
            if s_date > proj_target:
                raise ValueError(f"Site start date ({s_date}) cannot be after project target date ({proj_target}).")

        if target_date:
            t_date = target_date.date() if isinstance(target_date, datetime) else target_date
            if t_date < proj_start:
                raise ValueError(f"Site target date ({t_date}) cannot be before project start date ({proj_start}).")
            if t_date > proj_target:
                raise ValueError(f"Site target date ({t_date}) cannot be after project target date ({proj_target}).")

        if start_date and target_date:
            if start_date > target_date:
                raise ValueError("Site start date cannot be after site target date.")

    async def create_site(self, db: AsyncSession, *, obj_in: SiteCreate, actor: User) -> Site:
        """
        Creates a new Site, atomically assigning a supervisor and setting the initial status.
        """
        logger.info(
            f"Site Creation: User {actor.id} for Project ID {obj_in.project_id} with is_final_submit={obj_in.is_final_submit}.")

        create_data = obj_in.model_dump()
        is_final_submit = create_data.pop("is_final_submit", False)
        supervisor_id = create_data.pop("supervisor_id", None)
        supervisor_user_id = None
        remarks = create_data.pop("remarks", None)

        try:
            project = await db.scalar(
                select(Project).options(joinedload(Project.asset)).where(Project.id == obj_in.project_id))
            if not project:
                raise ValueError(f"Parent project with ID {obj_in.project_id} not found.")

            asset_name = project.asset.asset_name.upper() if project.asset else ""
            is_steel = "STEEL" in asset_name

            if "DRS" in asset_name:
                raise ValueError("Manual site creation is not permitted for DRS projects.")

            # Validate Site Dates against Project Dates
            await self._validate_site_dates(project, obj_in.start_date, obj_in.target_date)

            if supervisor_id:
                supervisor_profile = await db.get(Supervisor, supervisor_id)
                if not supervisor_profile or not supervisor_profile.user_id:
                    raise ValueError(
                        f"Supervisor profile with ID {supervisor_id} not found or is not linked to an active user.")
                supervisor_user_id = supervisor_profile.user_id

            if is_final_submit:
                if not supervisor_id:
                    raise ValueError("A Supervisor ID is mandatory when submitting a new site.")

                create_data['status_id'] = 13
                logger.info(
                    f"Site will be submitted. Supervisor {supervisor_id} validated. Status set to 13 (Submitted to EO).")
            else:
                # Handle draft defaults
                if not create_data.get("site_name"):
                    create_data["site_name"] = project.project_name
                if not create_data.get("geo_area_id"):
                    create_data["geo_area_id"] = project.geo_area_id

                create_data['status_id'] = 3
                logger.info("Site will be saved as a draft. Status set to 3.")

            if is_steel:
                logger.debug("Applying Steel Pipeline validation and auto-calculation.")
                site_details = create_data.get("site_details", {})
                # site_details['is_approved'] = is_approved
                create_data['site_details'] = site_details
                chainage_from = site_details.get("chainage_from")
                chainage_to = site_details.get("chainage_to")

                if chainage_from is not None and chainage_to is not None:
                    calculated_length = abs(float(chainage_to) - float(chainage_from))
                    site_details['length_km'] = round(calculated_length, 3)
                elif is_final_submit:
                    raise ValueError("Chainage From and Chainage To are mandatory for pipeline sites.")

                if is_final_submit:
                    await self._validate_steel_pipeline_constraints(db, project, SiteCreate(**create_data))

            # Ensure is_approved is stored in site_details (for non-steel sites or as fallback)
            # if 'is_approved' not in create_data.get('site_details', {}):
            #     site_details = create_data.get("site_details", {})
            #     site_details['is_approved'] = is_approved
            #     create_data['site_details'] = site_details

            site_count = await db.scalar(
                select(func.count(self.model.id)).where(self.model.project_id == obj_in.project_id))
            generated_site_id = f"{project.project_id}-{str(site_count + 1).zfill(3)}"
            create_data['site_id'] = generated_site_id

            new_site = Site(**create_data)
            new_site.created_by = actor.id
            new_site.updated_by = actor.id

            db.add(new_site)
            await db.flush()

            if supervisor_user_id:
                association = SitePersonnelAssociation(site_id=new_site.id, user_id=supervisor_user_id,
                                                       role=UserRole.SUPERVISOR, created_by=actor.id)
                db.add(association)
                logger.info(f"Associating User ID {supervisor_user_id} as Supervisor with new Site ID {new_site.id}.")

            if remarks:
                await comment_service.create(
                    db,
                    actor_id=actor.id,
                    obj_in=CommentCreate(
                        text=f"Initial Site Submission: {remarks}",
                        owner_type='site',
                        owner_id=new_site.id
                    )
                )

            logger.info(f"Site Creation Success: Site ID {new_site.id} ({generated_site_id}) committed.")
            site_response = await self.get(db, pk_id=new_site.id, with_relations=True)
            self._hydrate_site_response(site_response)
            return site_response

        except (ValueError, IntegrityError) as e:
            await db.rollback()
            logger.error(f"Site Creation Failed for Project {obj_in.project_id}: {str(e)}")
            raise ValueError(str(e))  # Re-raise as ValueError for the router to catch as 400
        except Exception as e:
            await db.rollback()
            logger.exception(f"An unexpected error occurred during site creation for Project {obj_in.project_id}")
            raise HTTPException(status_code=500, detail="An unexpected internal error occurred.")

    async def update_site(self, db: AsyncSession, *, db_obj: Site, obj_in: SiteUpdate, actor: User) -> Site:
        """Updates an existing Site with strict enforcement of constraints and locking."""
        logger.info(f"Site Update: User {actor.id} for Site ID {db_obj.id}.")
        try:
            project = await db.scalar(
                select(Project).options(joinedload(Project.asset)).where(Project.id == db_obj.project_id)
            )
            if not project: raise HTTPException(400, "Project context missing.")

            if "DRS" in project.asset.asset_name.upper():
                raise HTTPException(403, "DRS sites are managed automatically and cannot be modified.")

            if db_obj.status_id in [13, 18, 21] and actor.role == UserRole.CONTRACTOR:
                raise HTTPException(403, "This site is currently locked for review.")

            update_data = obj_in.model_dump(exclude_unset=True)

            # Validate Site Dates against Project Dates (if updated)
            new_start = update_data.get("start_date", db_obj.start_date)
            new_target = update_data.get("target_date", db_obj.target_date)
            if "start_date" in update_data or "target_date" in update_data:
                await self._validate_site_dates(project, new_start, new_target)

            is_final_submit = update_data.pop("is_final_submit", False)
            # is_approved = update_data.pop("is_approved", None)

            new_supervisor_id = update_data.pop("supervisor_id", None)
            remarks = update_data.pop("remarks", None)

            current_details = (db_obj.site_details or {}).copy()
            # if is_approved is not None:
            #     current_details['is_approved'] = is_approved
            if "site_details" in update_data:
                incoming_site_details = update_data.pop("site_details")
                current_details.update(incoming_site_details)
                
                needs_recalc = ("chainage_from" in incoming_site_details or "chainage_to" in incoming_site_details) and "length_km" not in incoming_site_details
                if needs_recalc and current_details.get("chainage_from") is not None and current_details.get("chainage_to") is not None:
                    current_details['length_km'] = round(
                        abs(float(current_details["chainage_to"]) - float(current_details["chainage_from"])), 3)

                if is_final_submit:
                    validation_payload = SiteCreate(
                        project_id=db_obj.project_id,
                        site_name=update_data.get("site_name", db_obj.site_name),
                        geo_area_id=update_data.get("geo_area_id", db_obj.geo_area_id),
                        site_details=current_details
                    )
                    await self._validate_steel_pipeline_constraints(db, project, validation_payload,
                                                                    exclude_site_id=db_obj.id)

                db_obj.site_details = current_details

            for field, value in update_data.items():
                if hasattr(db_obj, field): setattr(db_obj, field, value)

            if is_final_submit:
                if db_obj.status_id == 3:
                    db_obj.status_id = 13
                elif db_obj.status_id == 15:
                    db_obj.status_id = 21
                elif db_obj.status_id in [16, 19]:
                    db_obj.status_id = 18

            db_obj.updated_by = actor.id

            if new_supervisor_id:
                await self.assign_personnel(db, site_id=db_obj.id, profile_id=new_supervisor_id,
                                            role=UserRole.SUPERVISOR, actor_id=actor.id)

            if remarks:
                history = await comment_service.get_for_owner(db, owner_type="site", owner_id=db_obj.id)
                create_new = True
                if history:
                    last = history[-1]
                    # FIX: Only overwrite if DRAFT or REWORK and same author
                    if db_obj.status_id in [3, 15, 19] and last.created_by == actor.id:
                        last.text = remarks;
                        db.add(last);
                        create_new = False
                    elif last.text == remarks:
                        create_new = False
                if create_new:
                    await comment_service.create(db, actor_id=actor.id,
                                                 obj_in=CommentCreate(text=remarks, owner_type="site",
                                                                      owner_id=db_obj.id))

            await db.commit()
            site_response = await self.get(db, pk_id=db_obj.id, with_relations=True)
            self._hydrate_site_response(site_response)
            return site_response

        except (ValueError, IntegrityError) as e:
            await db.rollback()
            raise HTTPException(status_code=400, detail=str(e))
        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            logger.exception("Update failed")
            raise HTTPException(500, str(e))

    async def submit_pre_construction_documents(self, db: AsyncSession, pk_id: int, actor_id: int) -> Site:
        """
        Validates the presence of technical documents and transitions the site to TPI review.
        Status Flow:
        - Initial: 16 (Doc Pending) -> 18 (Submitted to TPI)
        - Rework:  19 (TPI Rework) -> 22 (Rework Submitted)
        """
        logger.info(f"DOC_SUBMISSION: Starting validation for Site ID {pk_id}")

        # 1. Fetch site with personnel (to verify TPI exists)
        query = select(self.model).options(selectinload(self.model.personnel)).where(self.model.id == pk_id)
        db_obj = await db.scalar(query)

        if not db_obj:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Site record not found.")

        # 2. STATE GUARD: Must be in a 'Contractor-owned' documentation state
        if db_obj.status_id not in [16, 19]:
            logger.warning(f"DOC_SUBMISSION: Blocked. Site {pk_id} is in status {db_obj.status_id}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Submission denied. Site is not in a 'Documentation Pending' or 'Rework' state."
            )

        # 3. DYNAMIC CONTENT VALIDATION
        docs_dict = db_obj.pre_construction_docs or {}
        
        uploaded_categories = set()
        if isinstance(docs_dict, dict):
            for key, file_list in docs_dict.items():
                if isinstance(file_list, list) and len(file_list) > 0:
                    norm_key = normalize_document_category(key)
                    uploaded_categories.add(norm_key)

        missing_docs = [req_name for req_key, req_name in PRE_CONSTRUCTION_REQUIRED_DOCS.items() if req_key not in uploaded_categories]

        if missing_docs:
            logger.warning(f"DOC_SUBMISSION: Blocked. Missing required docs {missing_docs} for Site {pk_id}")
            missing_docs_str = ", ".join(missing_docs)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot submit. You are missing the following required document(s): {missing_docs_str}."
            )

        # 4. STATUS TRANSITION LOGIC
        old_status = db_obj.status_id
        if db_obj.status_id == 16:
            db_obj.status_id = 18  # Documents Submitted to TPI
        elif db_obj.status_id == 19:
            db_obj.status_id = 22  # Documents Rework Submitted (The new ID)

        db_obj.are_pre_construction_docs_submitted = True
        db_obj.updated_by = actor_id

        # 5. comment remark  LOGGING
        await comment_service.create(db, actor_id=actor_id, obj_in=CommentCreate(
            text=f"Contractor Action: Technical documents submitted for TPI review (Transition {old_status} -> {db_obj.status_id}).",
            owner_type='site',
            owner_id=pk_id
        ))

        # 6. ATOMIC COMMIT
        try:
            await db.commit()
            logger.info(f"DOC_SUBMISSION: Success. Site {pk_id} moved to Status {db_obj.status_id}")
            site_response = await self.get(db, pk_id=pk_id, with_relations=True)
            self._hydrate_site_response(site_response)
            return site_response
        except Exception as e:
            await db.rollback()
            logger.exception(f"DOC_SUBMISSION: Database commit failed for Site {pk_id}")
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Failed to update site status.")

    async def get_with_history(self, db: AsyncSession, pk_id: int) -> Site | None:
        """
        Fetches the Site and populates 'comments' and 'last_remark'
        for the UI history popup and table view.
        """
        # 1. Fetch the Site with standard relations (Project, GeoArea, Status)
        site = await self.get(db, pk_id=pk_id, with_relations=True)

        if site:
            # 2. Fetch the polymorphic comments
            history = await comment_service.get_for_owner(
                db,
                owner_type='site',
                owner_id=pk_id
            )

            # 3. Attach to the object (Pydantic will read these)
            site.comments = history
            site.last_remark = history[-1].text if history else None

            site.remarks = next(
                (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.CONTRACTOR),
                None
            )

            try:
                await self._load_documents(db, site)
            except Exception:
                logger.debug(f"_load_documents failed for site {site.id} in get_with_history", exc_info=True)

            # 5. Hydrate site response fields for UI consumption
            try:
                self._hydrate_site_response(site)
            except Exception:
                logger.debug(f"_hydrate_site_response failed for site {site.id} in get_with_history", exc_info=True)

        return site

    async def assign_personnel(self, db: AsyncSession, *, site_id: int, profile_id: int, role: UserRole,
                               actor_id: int) -> Site:
        """
        Assigns personnel and handles automatic status transitions based on the site's current state.
        """
        logger.info(
            f"Assign Personnel: User {actor_id} assigning {role.value} (Profile ID: {profile_id}) to Site ID {site_id}.")
        try:
            site = await self.get(db, pk_id=site_id)
            if not site:
                logger.warning(f"Site not found with ID {site_id}")
                raise ValueError("Site not found")

            # --- Business Logic: Prevent assignment to DRS sites ---
            project = await db.scalar(
                select(Project).options(joinedload(Project.asset)).where(Project.id == site.project_id))
            if project and project.asset and "DRS" in project.asset.asset_name.upper():
                logger.warning(f"DRS site assignment blocked for Site ID {site_id}")
                raise ValueError("Site-level personnel assignment is not permitted for DRS projects.")


            if role == UserRole.SUPERVISOR:
                profile = await db.scalar(
                    select(Supervisor).options(joinedload(Supervisor.user)).where(Supervisor.id == profile_id))
                if not profile:
                    logger.warning(f"Supervisor with ID {profile_id} not found")
                    raise ValueError(f"Supervisor with ID {profile_id} not found.")
                user_id_to_assign, profile_user = profile.user_id, profile.user
            elif role == UserRole.TPI_ENGINEER:
                profile = await db.scalar(
                    select(TpiEngineer).options(joinedload(TpiEngineer.user)).where(TpiEngineer.id == profile_id))
                if not profile:
                    logger.warning(f"TPI Engineer with ID {profile_id} not found")
                    raise ValueError(f"TPI Engineer with ID {profile_id} not found.")
                user_id_to_assign, profile_user = profile.user_id, profile.user
            else:
                logger.warning(f"Unsupported role for assignment: {role.value}")
                raise ValueError(f"Assignment for role '{role.value}' is not supported.")

            if not user_id_to_assign or not profile_user:
                logger.warning(f"Profile {profile_id} not linked to user account")
                raise ValueError("The selected professional profile is not linked to a user account.")

            existing = await db.scalar(select(SitePersonnelAssociation).where(SitePersonnelAssociation.site_id == site_id,
                                                                              SitePersonnelAssociation.user_id == user_id_to_assign,
                                                                              SitePersonnelAssociation.role == role))
            if existing:
                logger.info(f"Personnel already assigned to Site {site_id}. Returning existing assignment.")
                site_response = await self.get(db, pk_id=site_id, with_relations=True)
                self._hydrate_site_response(site_response)
                return site_response

            association = SitePersonnelAssociation(site_id=site_id, user_id=user_id_to_assign, role=role,
                                                   created_by=actor_id)
            db.add(association)

            # --- Automatic State Transition Logic ---
            if role == UserRole.SUPERVISOR and site.status_id == 11:  # Supervisor Assignment Pending
                site.status_id = 13  # Submitted to EO
                logger.info(f"Supervisor assigned. Site {site_id} auto-transitioned to status 13 (Submitted to EO).")


            if role == UserRole.TPI_ENGINEER and site.status_id == 17:  # Yet to Assign TPI
                site.status_id = 16  # Document pending
                logger.info(f"TPI assigned. Site {site_id} auto-transitioned to status 16 (Document pending).")

            site.updated_by = actor_id
            await db.commit()
            await db.refresh(site)


            asset_type = project.asset.asset_name if project.asset else "Unknown"
            if role == UserRole.SUPERVISOR:
                if hasattr(NotificationService, 'create_supervisor_assignment_notification'):
                    await NotificationService.create_supervisor_assignment_notification(db=db, supervisor_id=profile_id,
                                                                                        project=project,
                                                                                        asset_type=asset_type)
            elif role == UserRole.TPI_ENGINEER:
                if hasattr(NotificationService, 'create_tpi_assignment_notification'):
                    await NotificationService.create_tpi_assignment_notification(db=db, tpi_engineer_id=profile_id,
                                                                                 project=project, asset_type=asset_type)

            logger.info(f"Personnel assignment successful for Site {site_id}")
            site_response = await self.get(db, pk_id=site_id, with_relations=True)
            self._hydrate_site_response(site_response)
            return site_response
        except ValueError as ve:
            await db.rollback()
            logger.error(f"Validation error in assign_personnel for Site {site_id}: {str(ve)}")
            raise ve
        except Exception as e:
            await db.rollback()
            logger.exception(f"Unexpected error in assign_personnel for Site {site_id}: {str(e)}")
            raise HTTPException(status_code=500, detail=f"Failed to assign personnel: {str(e)}")
    async def unassign_personnel(self, db: AsyncSession, *, site_id: int, user_id: int, role: UserRole,
                                 actor_id: int) -> Site:
        try:
            result = await db.execute(
                select(SitePersonnelAssociation)
                .where(
                    SitePersonnelAssociation.site_id == site_id,
                    SitePersonnelAssociation.user_id == user_id,
                    SitePersonnelAssociation.role == role
                )
            )
            association = result.scalar_one_or_none()

            if association:
                await db.delete(association)

                remaining_supervisors = await db.scalar(
                    select(func.count(SitePersonnelAssociation.id))
                    .where(SitePersonnelAssociation.site_id == site_id,
                           SitePersonnelAssociation.role == UserRole.SUPERVISOR)
                )

                site = await self.get(db, pk_id=site_id)
                if remaining_supervisors == 0 and site:
                    site.status_id = 1
                    site.updated_by = actor_id

                await db.commit()

                await db.refresh(site, ["project"])
                project = site.project
                await db.refresh(project, ["asset"])
                asset_type = project.asset.asset_name if project.asset else "Unknown"

                if role == UserRole.SUPERVISOR:
                    if hasattr(NotificationService, 'create_supervisor_unassignment_notification'):
                        await NotificationService.create_supervisor_unassignment_notification(
                            db=db, supervisor_id=user_id, project=project, asset_type=asset_type
                        )
                elif role == UserRole.TPI_ENGINEER:
                    if hasattr(NotificationService, 'create_tpi_unassignment_notification'):
                        await NotificationService.create_tpi_unassignment_notification(
                            db=db, tpi_engineer_id=user_id, project=project, asset_type=asset_type
                        )

            site_response = await self.get(db, pk_id=site_id, with_relations=True)
            self._hydrate_site_response(site_response)
            return site_response
        except Exception as e:
            logger.error(f"Error in unassign_personnel: {str(e)}", exc_info=True)
            await db.rollback()
            raise e


    async def get_by_project(self, db: AsyncSession, *, project_id: int) -> List[Site]:
        """Fetches all sites for a project with unique results."""
        try:
            query = self._apply_eager_loading(select(self.model)).where(
                self.model.project_id == project_id,
                self.model.is_deleted == 0
            )
            result = await db.execute(query)
            # We MUST use .unique() because we are doing joinedloads on the project
            sites = result.unique().scalars().all()
            #need
            # Populate documents and hydrate each site for callers that expect
            # categorized files and flattened fields.
            for site in sites:
                try:
                    await self._load_documents(db, site)
                except Exception:
                    logger.debug(f"_load_documents failed for site {site.id} in get_by_project", exc_info=True)
                try:
                    self._hydrate_site_response(site)
                    # After documents/response are hydrated, calculate approval
                    # site.is_approved = bool(hasattr(site, 'status_id') and site.status_id in APPROVED_SITE_STATUSES)
                except Exception:
                    logger.debug(f"_hydrate_site_response failed for site {site.id} in get_by_project", exc_info=True)

            return sites
        except Exception as e:
            logger.error(f"Error in get_by_project: {str(e)}", exc_info=True)
            raise e

    # async def hydrate_sites_with_comments(self, db: AsyncSession, sites: List[Site]):
    #     """
    #     Loads comments and last_remark for a list of sites.
    #     Used to centralize logic originally in the router.
    #     """
    #     for site in sites:
    #         try:
    #             history = await comment_service.get_for_owner(db, owner_type='site', owner_id=site.id)
    #             site.comments = history
    #             site.last_remark = history[-1].text if history else None
    #             site.is_approved = bool(hasattr(site, 'status_id') and site.status_id in APPROVED_SITE_STATUSES)
    #         except Exception as e:
    #             logger.debug(f"Failed to hydrate comments for site {site.id}: {str(e)}")
    #             site.comments = []
    #             site.last_remark = None

    def _hydrate_site_response(self, site: Site):
        """
        Injects/flattens nested data into the Site object for a clean API response.
        """
        if not site:
            return

        # 1. Basic field flattening
        site.status_name = site.status.status_name if site.status else "Unknown"
        site.geo_area_name = site.geo_area.ga_area_name if site.geo_area else "Unknown"
        
        # 2. Initial approval calculation (without comments)
        # site.is_approved = bool(hasattr(site, 'status_id') and site.status_id in APPROVED_SITE_STATUSES)

        from .schemas import SupervisorUserOut, TpiEngineerUserOut, SupervisorPersonnelOut, TpiPersonnelOut, SitePersonnelGrouped
        
        # Create simple lists of names for display
        supervisors = []
        tpis = []
        
        supervisor_out = None
        tpi_out = None
        
        if site.personnel:
            for p in site.personnel:
                if not getattr(p, 'user', None):
                    continue
                if p.role == UserRole.SUPERVISOR and supervisor_out is None:
                    supervisors.append(p.user.full_name)
                    profile = getattr(p.user, 'supervisor', None)
                    supervisor_out = SupervisorPersonnelOut(
                        id=profile.id if profile else p.user.id,
                        supervisor_unique_id=getattr(profile, 'supervisor_unique_id', ''),
                        full_name=p.user.full_name,
                        mobile_number=getattr(profile, 'mobile_number', ''),
                        email=p.user.email,
                        geo_area=profile.geo_area.ga_area_name if hasattr(profile, 'geo_area') and profile.geo_area else '',
                        asset_types=[a.asset_name for a in getattr(p.user, 'specialized_assets', [])] if hasattr(p.user, 'specialized_assets') else [],
                        user=SupervisorUserOut(
                            id=p.user.id,
                            email=p.user.email,
                            full_name=p.user.full_name,
                            role=p.user.role,
                            unique_id=getattr(profile, 'supervisor_unique_id', '')
                        )
                    )
                elif p.role == UserRole.TPI_ENGINEER and tpi_out is None:
                    tpis.append(p.user.full_name)
                    profile = getattr(p.user, 'tpi_engineer', None)
                    tpi_out = TpiPersonnelOut(
                        id=profile.id if profile else p.user.id,
                        tpi_unique_id=getattr(profile, 'tpi_unique_id', ''),
                        engineer_name=getattr(profile, 'engineer_name', p.user.full_name),
                        mobile_number=getattr(profile, 'mobile_number', ''),
                        agency_name=getattr(profile, 'agency_name', ''),
                        geo_area=profile.geo_area.ga_area_name if hasattr(profile, 'geo_area') and profile.geo_area else '',
                        asset_types=[a.asset_name for a in getattr(p.user, 'specialized_assets', [])] if hasattr(p.user, 'specialized_assets') else [],
                        user=TpiEngineerUserOut(
                            id=p.user.id,
                            full_name=p.user.full_name,
                            email=p.user.email,
                            role=p.user.role,
                        )
                    )

        site.personnel_grouped = SitePersonnelGrouped(
            supervisor=supervisor_out,
            tpi_engineer=tpi_out
        )
        site.assigned_supervisors = supervisors
        site.assigned_tpis = tpis

    async def get_site_with_details(self, db: AsyncSession, pk_id: int) -> Site | None:
        """
        Fetches a single site, fully loads its relationships, and hydrates it for the API response.
        """
        query = self._apply_eager_loading(select(self.model)).where(self.model.id == pk_id)
        result = await db.execute(query)
        site = result.unique().scalar_one_or_none()

        if site:
            # Load and attach documents so API responses include categorized files
            try:
                await self._load_documents(db, site)
            except Exception:
                logger.debug(f"_load_documents failed for site {site.id}", exc_info=True)

            db.expunge(site)
            self._hydrate_site_response(site)

        return site


    async def get_dashboard_list(self, db: AsyncSession, skip: int = 0, limit: int = 100) -> List[Site]:
        try:
            query = select(self.model).options(
                joinedload(self.model.geo_area),
                joinedload(self.model.status),
                joinedload(self.model.project).options(joinedload(Project.supervisor)),
                selectinload(self.model.personnel).joinedload(SitePersonnelAssociation.user),
                selectinload(self.model.install_drs_activities),
                selectinload(self.model.equipments),
                selectinload(self.model.pneumatic_test_activities),
                selectinload(self.model.nitrogen_purging_activities),
                selectinload(self.model.commissioning_activities)
            ).where(self.model.is_deleted == 0)

            query = query.order_by(self.model.id.desc()).offset(skip).limit(limit)
            result = await db.execute(query)
            sites = result.unique().scalars().all()

            for site in sites:
                # Populate documents for dashboard items as well
                try:
                    await self._load_documents(db, site)
                except Exception:
                    logger.debug(f"_load_documents failed for site {site.id} in dashboard list", exc_info=True)
                if site.project:
                    site.overall_progress = site.project.progress_percent
                    site.project_start_date = site.project.start_date
                    site.project_target_date = site.project.target_date

                    site_supervisors = [p.user.full_name for p in site.personnel if p.role == UserRole.SUPERVISOR]
                    if site_supervisors:
                        site.assigned_supervisor = ", ".join(site_supervisors)
                    elif site.project.supervisor:
                        site.assigned_supervisor = site.project.supervisor.full_name
                    else:
                        site.assigned_supervisor = "Unassigned"

                # Use equipment from JSON field if present, not from table
                if hasattr(site, 'site_details') and site.site_details:
                    equipment_json = site.site_details.get('equipment')
                    if equipment_json is not None:
                        site.equipments = equipment_json

                site.current_activity = "Site Construction"
                site.activity_status = "In Progress"

                # Calculate EO approval flag
                # site.is_approved = bool(hasattr(site, 'status_id') and site.status_id in APPROVED_SITE_STATUSES)

            return sites
        except Exception as e:
            logger.error(f"Error in get_dashboard_list: {str(e)}", exc_info=True)
            raise e

    async def get_site_for_display(self, db: AsyncSession, pk_id: int) -> SiteDisplayOut | None:
        """
        Fetches a site and transforms its data into a Label-Value pair format
        for a UI display card or activity dashboard header.
        """
        try:
            site = await self.get_site_with_details(db, pk_id=pk_id)
            if not site:
                logger.warning(f"Site not found for display with ID {pk_id}")
                return None

            details_list = []
            if site.project:
                details_list.append(LabelValuePair(label="Project ID", value=site.project.project_id))
                details_list.append(LabelValuePair(label="Project Name", value=site.project.project_name))
                details_list.append(LabelValuePair(label="Project Target Date", value=site.project.target_date.strftime("%d %b %Y")))

            details_list.append(LabelValuePair(label="Site ID", value=site.site_id))

            # --- Dates ---
            if site.start_date:
                details_list.append(LabelValuePair(label="Site Start Date", value=site.start_date.strftime("%d %b %Y")))
            if site.target_date:
                details_list.append(LabelValuePair(label="Site Target Date", value=site.target_date.strftime("%d %b %Y")))

            # --- Technical Details from JSONB ---
            if site.site_details:
                s_details = site.site_details
                if "chainage_from" in s_details:
                    details_list.append(LabelValuePair(label="Chainage From", value=f"{s_details['chainage_from']:.3f} KM"))
                if "chainage_to" in s_details:
                    details_list.append(LabelValuePair(label="Chainage To", value=f"{s_details['chainage_to']:.3f} KM"))
                if "diameter_inch" in s_details:
                    details_list.append(
                        LabelValuePair(label="Diameter of Pipeline", value=f"{s_details['diameter_inch']} inch"))

                # --- Available Length Calculation (per diameter) ---
                # try:
                #     # Build budget dict from project details
                #     project_segments = (site.project.project_details or {}).get("pipeline_segments", [])
                #     budget = {
                #         float(seg.get("diameter_inch")): float(seg.get("length_km"))
                #         for seg in project_segments
                #     }
                #     dia = float(s_details.get("diameter_inch", 0))
                #     # Sum allocated lengths for this diameter across all sites (including this one)
                #     allocated = 0.0
                #     all_sites = await self.get_by_project(db, project_id=site.project.id)
                #     for s in all_sites:
                #         sd = s.site_details or {}
                #         if float(sd.get("diameter_inch", 0)) == dia:
                #             allocated += float(sd.get("length_km", 0))
                #     remaining = round(budget.get(dia, 0) - allocated, 3)
                #     details_list.append(LabelValuePair(label="Available Length", value=f"{remaining:.3f} KM"))
                # except Exception as calc_err:
                #     logger.debug(f"Could not calculate available length for Site {pk_id}: {calc_err}")

            logger.info(f"Site display data retrieved successfully for Site ID {pk_id}")
            return SiteDisplayOut(
                site_details=details_list,
                status=site.status_name,
                status_id=site.status_id,
                # available_length_km=remaining if 'remaining' in locals() else None
            )
        except Exception as e:
            logger.exception(f"Error retrieving site display data for Site ID {pk_id}: {str(e)}")
            raise HTTPException(status_code=500, detail=f"Failed to retrieve site display: {str(e)}")

    async def get_activity_dashboard(self, db: AsyncSession, pk_id: int) -> dict:
        """
        Retrieves the dynamic activity dashboard using chainage-based site progress
        and asset-agnostic layout configuration constrainted by ASSET_LAYOUTS.
        """
        logger.info(f"Generating dynamic activity dashboard for Site ID {pk_id}.")
        try:
            # 1. Fetch the site, ensuring project and asset are loaded
            query = (
                select(self.model)
                .options(
                    joinedload(self.model.project).joinedload(Project.asset)
                )
                .where(self.model.id == pk_id)
            )
            site = (await db.execute(query)).unique().scalar_one_or_none()

            if not site:
                logger.warning(f"Site not found for dashboard with ID {pk_id}")
                raise ValueError("Site not found")

            # 2. Get Asset Layout Configuration
            asset_name = site.project.asset.asset_name if site.project and site.project.asset else "STEEL PIPELINE"
            layout = get_layout_for_asset(asset_name)

            if not layout:
                logger.error(f"No dashboard layout configured for asset type: {asset_name}")
                raise ValueError(f"No dashboard layout mapped for asset: {asset_name}")

            # 3. Generate Header Details
            header_details = []
            if site.project:
                header_details.append({"label": "Project ID", "value": site.project.project_id})
                header_details.append({"label": "Project Name", "value": site.project.project_name})
                if site.project.target_date:
                    header_details.append({"label": "Project Target Date", "value": site.project.target_date.strftime("%d %b %Y")})

            header_details.append({"label": "Site ID", "value": site.site_id})
            if site.start_date:
                header_details.append({"label": "Start Date", "value": site.start_date.strftime("%d %b %Y")})
            
            site_chainage_from = 0.0
            site_chainage_to = 0.0
            if site.site_details:
                s_details = site.site_details
                if "diameter_inch" in s_details:
                    header_details.append({"label": "Diameter of Pipeline", "value": f"{s_details['diameter_inch']} inch"})
                
                if "chainage_from" in s_details:
                    header_details.append({"label": "Chainage From", "value": str(s_details["chainage_from"])})
                    site_chainage_from = float(s_details["chainage_from"])
                
                if "chainage_to" in s_details:
                    header_details.append({"label": "Chainage To", "value": str(s_details["chainage_to"])})
                    site_chainage_to = float(s_details["chainage_to"])
            
            if getattr(site, "target_date", None):
                header_details.append({"label": "Site Target Date", "value": site.target_date.strftime("%d %b %Y")})
            
            if site.status and getattr(site.status, "status_name", None):
                header_details.append({"label": "Status", "value": site.status.status_name})

            # 4. Fetch all related activity records
            # - SiteActivities (Linear construction + Testing)
            sa_query = (
                select(SiteActivity)
                .options(joinedload(SiteActivity.master_activity))
                .where(
                    SiteActivity.site_id == site.id,
                    SiteActivity.is_deleted == 0
                )
            )
            site_activities = (await db.execute(sa_query)).scalars().all()

            # - Equipments (Non-linear)
            eq_query = select(Equipment).where(
                Equipment.site_id == site.id,
                Equipment.is_deleted == 0
            )
            equipments = (await db.execute(eq_query)).scalars().all()

            # 5. Build Dashboard Payload via Helper
            overall_progress, activity_groups = build_activity_dashboard(
                layout=layout,
                site_activities=site_activities,
                site_from=site_chainage_from,
                site_to=site_chainage_to,
                equipments=equipments,
            )

            logger.info(f"Activity dashboard generated successfully for Site ID {pk_id} (Progress: {overall_progress}%)")

            return {
                "project_and_site_details": header_details,
                "overall_site_progress": overall_progress,
                "activity_groups": activity_groups
            }

        except ValueError as ve:
            logger.error(f"Validation error in get_activity_dashboard for Site {pk_id}: {str(ve)}")
            raise HTTPException(status_code=404, detail=str(ve))
        except Exception as e:
            logger.exception(f"Unexpected error in get_activity_dashboard for Site {pk_id}: {str(e)}")
            raise HTTPException(status_code=500, detail=f"Failed to generate activity dashboard: {str(e)}")



    async def delete_draft_site(self, db: AsyncSession, *, pk_id: int, actor_id: int):
        """
        Deletes a site ONLY if it is in 'Draft' status (status_id = 3).
        Prevents deletion of live/assigned sites to protect the audit trail.
        Sets both is_deleted = 1 and is_active = 0.
        """
        # 1. Fetch the site
        site = await self.get(db, pk_id=pk_id)
        if not site:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Site not found")

        # 2. THE SECURITY CHECK: Only allow deletion of Draft sites (status_id = 3)
        if site.status_id != 3:
            logger.warning(
                f"DELETE BLOCKED: User {actor_id} attempted to delete live site {site.site_id} "
                f"in status {site.status_id}."
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This site has already been submitted and cannot be deleted. It can only be archived by an administrator."
            )

        # 3. Perform the soft delete with both flags
        logger.info(f"Deleting draft site ID {pk_id}")
        setattr(site, "is_deleted", 1)
        setattr(site, "is_active", 0)
        setattr(site, "updated_by", actor_id)
        await db.flush()
        await db.commit()

service = SiteService(Site)
