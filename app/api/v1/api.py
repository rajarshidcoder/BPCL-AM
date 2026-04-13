from fastapi import APIRouter
# Import models early to ensure SQLAlchemy can resolve relationships
from app.modules.auth.models import RefreshToken, TokenBlacklist, UsedOTP
from app.modules.users.models import User
from app.modules.geoarea.models import GeoArea
from app.modules.status.models import Status
from app.modules.assets.models import Asset
from app.modules.contractors.models import Contractor
from app.modules.tpi_engineers.models import TpiEngineer
from app.modules.supervisor.models import Supervisor
from app.modules.projects.models import Project
from app.modules.documents.models import Document
from app.modules.webhooks.models import WebhookEvent
from app.modules.auth.router import router as auth_router
from app.modules.users.router import router as users_router

from app.modules.assets.router import router as assets_router

from app.modules.contractors.router import router as contractors_router
from app.modules.tpi_engineers.router import router as tpi_engineers_router
from app.modules.projects.router import router as projects_router

from app.modules.status.router import router as status_router
from app.modules.supervisor.router import router as supervisor_router
from app.modules.geoarea.router import router as geoarea_router

from app.modules.equipments.routes import router as equipment_router
from app.modules.install_drs.routes import router as install_drs_router
from app.modules.toolbox_talk.routes import router as toolbox_router
from app.modules.nitrogen_purging.routes import router as nitrogen_purging_router
from app.modules.pneumatic_test.routes import router as pneumatic_test_router
from app.modules.commissioning.routes import router as commissioning_router
from app.modules.sites.router import router as sites_router
from app.modules.material_consumption.router import router as material_consumption_router
from app.modules.reviews.workflow_routes import router as workflow_router
from app.modules.comments.router import router as comments_router
from app.modules.notifications.router import router as notifications_router

from app.modules.documents.router import router as documents_router
from app.modules.pin_code.router import router as pincode_router
from app.modules.OCR.router import router as ocr_router 
from app.modules.export.router import router as export_router
from app.core.messaging.producer import router as producer_router
from app.modules.activities.router import router as activities_router
api_router = APIRouter()
api_router.include_router(auth_router, prefix="/auth", tags=["auth"])
api_router.include_router(users_router, prefix="/users", tags=["users"])
api_router.include_router(assets_router, prefix="/assets", tags=["assets"])

api_router.include_router(contractors_router, prefix="/contractors", tags=["contractors"])
api_router.include_router(tpi_engineers_router, prefix="/tpi-engineers", tags=["tpi-engineers"])
api_router.include_router(projects_router, prefix="/projects", tags=["projects"])
api_router.include_router(sites_router, prefix="/sites", tags=["sites"])
api_router.include_router(activities_router, prefix="/activities", tags=["activities"])
api_router.include_router(status_router, prefix="/status", tags=["status"])

api_router.include_router(supervisor_router, prefix="/supervisor", tags=["supervisor"])
api_router.include_router(geoarea_router, prefix="/geoarea", tags=["geoarea"])

api_router.include_router(equipment_router, prefix="/equipments", tags=["equipments"])
api_router.include_router(install_drs_router, prefix="/install-drs", tags=["install-drs"])
api_router.include_router(toolbox_router, prefix="/toolbox-talks", tags=["toolbox-talks"])
api_router.include_router(nitrogen_purging_router, prefix="/nitrogen-purging", tags=["nitrogen-purging"])
api_router.include_router(pneumatic_test_router, prefix="/pneumatic-tests", tags=["pneumatic-tests"])
api_router.include_router(commissioning_router, prefix="/commissioning", tags=["commissioning"])
api_router.include_router(material_consumption_router, prefix="/material-consumptions", tags=["material-consumptions"])
api_router.include_router(workflow_router, prefix="/reviews", tags=["Reviews"])
api_router.include_router(comments_router, prefix="/comments", tags=["comments"])
api_router.include_router(notifications_router)

# Import and include test router for notifications
from app.modules.notifications.test_router import router as notifications_test_router
api_router.include_router(notifications_test_router, prefix="/notifications")

api_router.include_router(ocr_router, prefix="/ocr", tags=["ocr"])
api_router.include_router(documents_router, prefix="/documents", tags=["documents"])
api_router.include_router(pincode_router, prefix="/pin-codes", tags=["pin-codes"])
api_router.include_router(export_router, prefix="/export", tags=["export"])
api_router.include_router(producer_router, prefix="/test-queue", tags=["Service Bus Testing"])
