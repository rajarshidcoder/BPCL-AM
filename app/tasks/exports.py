import logging
from datetime import date, timedelta
import pandas as pd
from sqlalchemy import select, func, create_engine
from sqlalchemy.orm import joinedload, selectinload, sessionmaker
from azure.storage.blob import BlobServiceClient

from app.core.config import settings
from app.celery import celery_app

# Import all models at module level to resolve circular dependencies
# Import in correct order to avoid relationship resolution errors
from app.modules.geoarea.models import GeoArea
from app.modules.status.models import Status
from app.modules.assets.models import Asset
from app.modules.tpi_engineers.models import TpiEngineer
from app.modules.auth.models import RefreshToken
from app.modules.users.models import User
from app.modules.supervisor.models import Supervisor
from app.modules.contractors.models import Contractor
from app.modules.projects.models import Project
from app.modules.install_drs.models import InstallDRS
from app.modules.commissioning.models import Commissioning
from app.modules.nitrogen_purging.models import NitrogenPurging
from app.modules.pneumatic_test.models import PneumaticTest
from app.modules.toolbox_talk.models import ToolboxTalk
from app.modules.sites.models import Site
from app.modules.equipments.models import Equipment, SubEquipment

logger = logging.getLogger(__name__)

# Create a synchronous engine for Celery tasks
sync_engine = create_engine(
    settings.database_url.replace("+asyncpg", ""),  # Remove asyncpg driver
    echo=False,
    pool_pre_ping=True
)


@celery_app.task(name="export_daily_equipment_data")
def export_daily_equipment_data():
    """
    Scheduled Celery task to export equipment data created in the last 24 hours.

    Destination:
    - Container: bpcl-assets-media (from settings.AZURE_CONTAINER_NAME)
    - Path: DRS_ASSET_EQUIPMENT/asset_drs_{YYYYMMDD}.csv
    
    Production Configuration: Exports equipment created in the last 1 day
    """
    # Production: export last 1 day of data
    yesterday = date.today() - timedelta(days=1)
    logger.info(f"CELERY EXPORT: Starting equipment data export for {yesterday}.")

    try:
        # Use synchronous sessionmaker with the sync engine
        SyncSession = sessionmaker(bind=sync_engine, expire_on_commit=False)

        with SyncSession() as db:
            # 1. Fetch all Equipment created in the last day (not deleted)
            query = (
                select(Equipment)
                .options(
                    selectinload(Equipment.sub_equipments),
                    joinedload(Equipment.site).joinedload(Site.project)
                )
                .where(
                    func.date(Equipment.created_date) == yesterday,
                    Equipment.is_deleted == 0
                )
            )
            records = db.execute(query).unique().scalars().all()
            
            logger.info(f"CELERY EXPORT: Found {len(records)} equipment records.")

            if not records:
                logger.warning("CELERY EXPORT: No equipment records found in database.")
                return {"status": "no_data", "count": 0}

            # 2. Flatten data for CSV export
            export_data = []
            for eq in records:
                base_data = {
                    "equipment_id": eq.id,
                    "equipment_number": eq.equipment_number,
                    "project_id_str": eq.site.project.project_id if eq.site and eq.site.project else 'N/A',
                    "site_id_str": eq.site.site_id if eq.site else 'N/A',
                    "latitude": eq.latitude,
                    "longitude": eq.longitude,
                    "drs_capacity_scmh": eq.drs_capacity_scmh,
                    "created_at_iso": eq.created_date.isoformat()
                }

                # If there are sub-equipments, create a row for each one
                if eq.sub_equipments:
                    for sub in eq.sub_equipments:
                        row = base_data.copy()
                        row['sub_equipment_type'] = sub.sub_equipment_type
                        row['sub_equipment_serial'] = sub.serial_number
                        row['sub_equipment_capacity_scmh'] = sub.capacity_scmh
                        export_data.append(row)
                else:
                    # If no sub-equipments, just add the parent row
                    export_data.append(base_data)

            # 3. Generate CSV
            df = pd.DataFrame(export_data)
            csv_content = df.to_csv(index=False)

            # 4. Upload to Azure
            file_name = f"asset_drs_{yesterday.strftime('%Y%m%d')}.csv"
            blob_path = f"DRS_ASSET_EQUIPMENT/{file_name}"

            client = BlobServiceClient.from_connection_string(settings.AZURE_STORAGE_CONNECTION_STRING)
            blob_client = client.get_blob_client(container=settings.AZURE_CONTAINER_NAME, blob=blob_path)
            blob_client.upload_blob(csv_content, overwrite=True)

            logger.info(f"CELERY EXPORT: Success. Uploaded {len(records)} records to {blob_path}.")
            return {
                "status": "success",
                "count": len(records),
                "path": blob_path
            }

    except Exception as e:
        logger.error(f"CELERY EXPORT: A fatal error occurred during the daily equipment export: {str(e)}", exc_info=True)
        raise e
