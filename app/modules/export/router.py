"""
Export API Routes
Unified CSV export endpoint with filter support
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_, func
from datetime import datetime, date
from typing import Optional
import io
import pandas as pd

from app.core.database import get_db
from app.modules.projects.models import Project
from app.modules.equipments.models import Equipment
from app.modules.assets.models import Asset
from app.modules.geoarea.models import GeoArea
from app.modules.status.models import Status
from app.modules.users.models import User
from .service import ExportService
from .enums import ExportModule
from app.modules.auth.service import get_current_active_user

router = APIRouter()


@router.get("")
async def export_unified(
    module_type: str = Query(..., description="Type of module to export: projects, equipments, activities, etc."),
    # Common filters
    asset_type: Optional[str] = Query(None, description="Filter by Asset Type"),
    geo_area: Optional[str] = Query(None, description="Filter by Geo Area"),
    status: Optional[str] = Query(None, description="Filter by Status"),
    search: Optional[str] = Query(None, description="Search term"),
    # Equipment/Activity specific filters
    activity_date: Optional[date] = Query(None, description="Filter by activity date"),
    site_id: Optional[int] = Query(None, description="Filter by site ID"),
    status_id: Optional[int] = Query(None, description="Filter by status ID"),
    start_date: Optional[date] = Query(None, description="Filter by start date"),
    end_date: Optional[date] = Query(None, description="Filter by end date"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
) -> StreamingResponse:
    """
    Unified CSV export endpoint with filter support.
    
    Query Parameters:
        module_type: Type of data to export (projects, equipments, activities, etc.)
        
        Common Filters:
        - asset_type: Filter by asset type name
        - geo_area: Filter by geo area ID/name/code
        - status: Filter by status ID or name
        - search: Search by name or ID
        
        Equipment/Activity Filters:
        - activity_date: Exact activity date
        - site_id: Site ID
        - status_id: Status ID
        - start_date: Start date range
        - end_date: End date range
    
    Returns:
        CSV file download
        
    Examples:
        GET /api/v1/export?module_type=projects&status=In Progress
        GET /api/v1/export?module_type=equipments&site_id=5&start_date=2026-01-01
        GET /api/v1/export?module_type=projects&asset_type=DRS&geo_area=Mumbai
    """
    try:
        if not module_type or not module_type.strip():
            raise HTTPException(status_code=400, detail="module_type is required")

        module_type = module_type.strip().lower()

        if start_date and end_date and start_date > end_date:
            raise HTTPException(status_code=400, detail="start_date cannot be after end_date")

        if site_id is not None and site_id <= 0:
            raise HTTPException(status_code=400, detail="site_id must be a positive integer")

        if status_id is not None and status_id <= 0:
            raise HTTPException(status_code=400, detail="status_id must be a positive integer")

        supported = {
            "projects",
            "project",
            "equipments",
            "equipment",
            "activities",
            "activity",
            ExportModule.INSTALL_DRS.value,
            "install_drs",
            ExportModule.NITROGEN_PURGING.value,
            "nitrogen_purging",
            ExportModule.PNEUMATIC_TESTS.value,
            "pneumatic_test",
            "pneumatic-tests",
            "pneumatic_tests",
            ExportModule.COMMISSIONING.value,
            "commission",
            "commissioning",
            ExportModule.SITES.value,
            "site",
            "sites",
        }

        if module_type not in supported:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Unsupported module_type: {module_type}. Supported: projects, equipments, install-drs, "
                    "nitrogen-purging, pneumatic-test, commissioning, sites"
                ),
            )
        
        # Route to appropriate handler
        if module_type in ["projects", "project"]:
            try:
                csv_bytes = await _export_projects(
                    db, current_user, asset_type, geo_area, status, search
                )
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Error exporting projects: {str(e)}")
        elif module_type in ["equipments", "equipment", "activities", "activity"]:
            try:
                csv_bytes = await _export_equipments(
                    db, current_user, activity_date, site_id, status_id,
                    start_date, end_date, search
                )
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Error exporting equipments: {str(e)}")
        elif module_type in ["install-drs", "install_drs"]:
            try:
                csv_bytes = await _export_activity_model(
                    db=db,
                    current_user=current_user,
                    model_path="app.modules.install_drs.models",
                    model_name="InstallDRS",
                    date_field="installation_date",
                    activity_date=activity_date,
                    site_id=site_id,
                    status_id=status_id,
                    start_date=start_date,
                    end_date=end_date,
                    search=search,
                )
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Error exporting install-drs: {str(e)}")
        elif module_type in ["nitrogen-purging", "nitrogen_purging"]:
            try:
                csv_bytes = await _export_activity_model(
                    db=db,
                    current_user=current_user,
                    model_path="app.modules.nitrogen_purging.models",
                    model_name="NitrogenPurging",
                    date_field="activity_date",
                    activity_date=activity_date,
                    site_id=site_id,
                    status_id=status_id,
                    start_date=start_date,
                    end_date=end_date,
                    search=search,
                )
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Error exporting nitrogen-purging: {str(e)}")
        elif module_type in ["pneumatic-test", "pneumatic_test", "pneumatic-tests", "pneumatic_tests"]:
            try:
                csv_bytes = await _export_activity_model(
                    db=db,
                    current_user=current_user,
                    model_path="app.modules.pneumatic_test.models",
                    model_name="PneumaticTest",
                    date_field="activity_date",
                    activity_date=activity_date,
                    site_id=site_id,
                    status_id=status_id,
                    start_date=start_date,
                    end_date=end_date,
                    search=search,
                )
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Error exporting pneumatic-test: {str(e)}")
        elif module_type in ["commission", "commissioning"]:
            try:
                csv_bytes = await _export_activity_model(
                    db=db,
                    current_user=current_user,
                    model_path="app.modules.commissioning.models",
                    model_name="Commissioning",
                    date_field="activity_date",
                    activity_date=activity_date,
                    site_id=site_id,
                    status_id=status_id,
                    start_date=start_date,
                    end_date=end_date,
                    search=search,
                )
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Error exporting commissioning: {str(e)}")
        elif module_type in ["site", "sites"]:
            try:
                csv_bytes = await _export_sites(
                    db=db,
                    current_user=current_user,
                    site_id=site_id,
                    search=search,
                )
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Error exporting sites: {str(e)}")
        
        if not csv_bytes:
            raise HTTPException(
                status_code=404,
                detail=f"No records found for {module_type}"
            )
        
        # Generate filename
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{module_type}_export_{timestamp}.csv"
        
        return StreamingResponse(
            io.BytesIO(csv_bytes),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; filename={filename}",
                "Cache-Control": "no-cache, no-store, must-revalidate"
            }
        )
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error exporting {module_type}: {str(e)}")


async def _export_projects(
    db: AsyncSession,
    current_user: User,
    asset_type: Optional[str],
    geo_area: Optional[str],
    status: Optional[str],
    search: Optional[str]
) -> bytes:
    """Export projects with filters matching the GET /projects API"""
    from app.modules.contractors.models import Contractor
    from app.modules.tpi_engineers.models import TpiEngineer
    from app.modules.supervisor.models import Supervisor
    from app.core.enums import UserRole
    
    query = select(Project).where(Project.is_deleted == 0)
    
    # Apply filters (same as GET /projects)
    if asset_type:
        query = query.join(Asset, Project.asset_id == Asset.id).where(
            Asset.asset_name.ilike(f"%{asset_type}%")
        )
    
    if geo_area:
        query = query.join(GeoArea, Project.geo_area_id == GeoArea.id)
        if geo_area.isdigit():
            query = query.where(or_(
                GeoArea.id == int(geo_area),
                GeoArea.geo_area_code == int(geo_area)
            ))
        else:
            query = query.where(GeoArea.name.ilike(f"%{geo_area}%"))
    
    if status:
        query = query.join(Status, Project.status_id == Status.id)
        if status.isdigit():
            query = query.where(Status.id == int(status))
        else:
            query = query.where(Status.status_name.ilike(f"%{status}%"))
    
    if search:
        query = query.where(or_(
            Project.project_name.ilike(f"%{search}%"),
            Project.project_id.ilike(f"%{search}%")
        ))
    
    # Role-based filtering (same as GET /projects)
    if current_user.role not in [UserRole.ADMIN, UserRole.TM]:
        if current_user.role == UserRole.BPCL_ENGINEER:
            query = query.where(Project.created_by == current_user.id)
        elif current_user.role == UserRole.CONTRACTOR:
            query = query.join(Contractor, Project.contractor_id == Contractor.id).where(
                Contractor.user_id == current_user.id
            )
        elif current_user.role == UserRole.TPI_ENGINEER:
            query = query.join(TpiEngineer, Project.tpi_engineer_id == TpiEngineer.id).where(
                TpiEngineer.user_id == current_user.id
            )
        elif current_user.role == UserRole.SUPERVISOR:
            query = query.join(Supervisor, Project.supervisor_id == Supervisor.id).where(
                Supervisor.user_id == current_user.id
            )
    
    # Execute query with eager loading for relationships
    query = ExportService._apply_eager_loading(query, model=Project, exclude_fields=[])
    
    result = await db.execute(query)
    records = result.unique().scalars().all()
    
    if not records:
        return None
    
    # Convert filtered records to CSV (excluding unwanted columns)
    exclude_columns = [
        'project_details', 
        'peso_doc_path', 
        'project_document_paths',
        'id',
        'is_active',
        'is_deleted'
    ]
    return ExportService.export_records_to_csv(records, Project, exclude_fields=exclude_columns)


async def _export_equipments(
    db: AsyncSession,
    current_user: User,
    activity_date: Optional[date],
    site_id: Optional[int],
    status_id: Optional[int],
    start_date: Optional[date],
    end_date: Optional[date],
    search: Optional[str]
) -> bytes:
    """Export equipments with filters matching the GET /equipments API"""
    from app.core.enums import UserRole
    from app.modules.sites.models import Site
    from app.modules.projects.models import Project
    from app.modules.contractors.models import Contractor
    from app.modules.tpi_engineers.models import TpiEngineer
    from app.modules.supervisor.models import Supervisor

    query = select(Equipment).where(Equipment.is_deleted == 0)
    
    # Apply filters (same as GET /equipments)
    if site_id:
        query = query.where(Equipment.site_id == site_id)
    if activity_date:
        query = query.where(Equipment.activity_date == activity_date)
    if status_id:
        query = query.where(Equipment.status_id == status_id)
    if start_date:
        query = query.where(Equipment.activity_date >= start_date)
    if end_date:
        query = query.where(Equipment.activity_date <= end_date)
    if search:
        query = query.where(Equipment.equipment_number.ilike(f"%{search}%"))

    # Role-based filtering (align with project visibility)
    if current_user.role not in [UserRole.ADMIN, UserRole.TM]:
        query = query.join(Site, Equipment.site_id == Site.id).join(Project, Site.project_id == Project.id)

        query = _apply_project_role_filter(
            query,
            current_user=current_user,
            project_model=Project,
            contractor_model=Contractor,
            tpi_engineer_model=TpiEngineer,
            supervisor_model=Supervisor,
        )
    
    # Execute query with eager loading for relationships
    from sqlalchemy.orm import selectinload, joinedload

    query = query.options(
        joinedload(Equipment.status),
        joinedload(Equipment.site).options(joinedload(Site.geo_area), joinedload(Site.project)),
        selectinload(Equipment.sub_equipments),
    )
    
    result = await db.execute(query)
    records = result.unique().scalars().all()
    
    if not records:
        return None
    
    # Convert filtered records to CSV
    return ExportService.export_records_to_csv(records, Equipment, exclude_fields=["sub_equipments"])


def _apply_project_role_filter(
    query,
    *,
    current_user: User,
    project_model: type[Project],
    contractor_model,
    tpi_engineer_model,
    supervisor_model,
):
    from app.core.enums import UserRole
    from sqlalchemy import false

    if current_user.role == UserRole.BPCL_ENGINEER:
        return query.where(project_model.created_by == current_user.id)

    if current_user.role == UserRole.CONTRACTOR:
        return query.join(contractor_model, project_model.contractor_id == contractor_model.id).where(
            contractor_model.user_id == current_user.id
        )

    if current_user.role == UserRole.TPI_ENGINEER:
        return query.join(tpi_engineer_model, project_model.tpi_engineer_id == tpi_engineer_model.id).where(
            tpi_engineer_model.user_id == current_user.id
        )

    if current_user.role == UserRole.SUPERVISOR:
        return query.join(supervisor_model, project_model.supervisor_id == supervisor_model.id).where(
            supervisor_model.user_id == current_user.id
        )

    # Default deny for unexpected roles to avoid leaking data
    return query.where(false())


async def _export_sites(
    *,
    db: AsyncSession,
    current_user: User,
    site_id: Optional[int],
    search: Optional[str],
) -> bytes:
    from app.core.enums import UserRole
    from app.modules.sites.models import Site
    from app.modules.projects.models import Project
    from app.modules.contractors.models import Contractor
    from app.modules.tpi_engineers.models import TpiEngineer
    from app.modules.supervisor.models import Supervisor

    query = select(Site).where(Site.is_deleted == 0)

    if site_id:
        query = query.where(Site.id == site_id)
    if search:
        query = query.where(or_(Site.site_id.ilike(f"%{search}%"), Site.site_name.ilike(f"%{search}%")))

    query = query.join(Project, Site.project_id == Project.id)
    if current_user.role not in [UserRole.ADMIN, UserRole.TM]:
        query = _apply_project_role_filter(
            query,
            current_user=current_user,
            project_model=Project,
            contractor_model=Contractor,
            tpi_engineer_model=TpiEngineer,
            supervisor_model=Supervisor,
        )

    result = await db.execute(query)
    records = result.unique().scalars().all()
    if not records:
        return None
    return ExportService.export_records_to_csv(records, Site, exclude_fields=["personnel"])


async def _export_activity_model(
    *,
    db: AsyncSession,
    current_user: User,
    model_path: str,
    model_name: str,
    date_field: str,
    activity_date: Optional[date],
    site_id: Optional[int],
    status_id: Optional[int],
    start_date: Optional[date],
    end_date: Optional[date],
    search: Optional[str],
) -> bytes:
    from app.core.enums import UserRole
    from app.modules.sites.models import Site
    from app.modules.projects.models import Project
    from app.modules.contractors.models import Contractor
    from app.modules.tpi_engineers.models import TpiEngineer
    from app.modules.supervisor.models import Supervisor
    from sqlalchemy.orm import joinedload, selectinload
    from sqlalchemy.inspection import inspect as sqlalchemy_inspect

    module = __import__(model_path, fromlist=[model_name])
    model = getattr(module, model_name)

    query = select(model).where(model.is_deleted == 0)
    if site_id:
        query = query.where(model.site_id == site_id)
    if status_id:
        query = query.where(model.status_id == status_id)

    # Date filters (only if model has the field)
    if hasattr(model, date_field):
        date_attr = getattr(model, date_field)
        if activity_date:
            query = query.where(date_attr == activity_date)
        if start_date:
            query = query.where(date_attr >= start_date)
        if end_date:
            query = query.where(date_attr <= end_date)

    # Role-based filtering via project assignment
    query = query.join(Site, model.site_id == Site.id).join(Project, Site.project_id == Project.id)
    if current_user.role not in [UserRole.ADMIN, UserRole.TM]:
        query = _apply_project_role_filter(
            query,
            current_user=current_user,
            project_model=Project,
            contractor_model=Contractor,
            tpi_engineer_model=TpiEngineer,
            supervisor_model=Supervisor,
        )

    # Eager-load relationships to avoid async lazy-loading during CSV generation.
    # Note: ExportService accesses relationships (including via FK -> relationship mapping),
    # so we must ensure these are loaded.
    exclude_fields = ["site", "status"]
    query = ExportService._apply_eager_loading(query, model=model, exclude_fields=exclude_fields)

    result = await db.execute(query)
    records = result.unique().scalars().all()
    if not records:
        return None

    # Avoid relationship columns leaking as object reprs
    return ExportService.export_records_to_csv(records, model, exclude_fields=exclude_fields)

