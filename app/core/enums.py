from enum import Enum
from typing import Literal
class UserRole(str, Enum):
    """
    Defines the application's internal, standardized roles.
    These are mapped from the client's external system during authentication.
    """
    ADMIN ="ADMIN"
    TM = "TM"
    BPCL_ENGINEER = "BPCL_ENGINEER"
    CONTRACTOR = "CONTRACTOR"
    SUPERVISOR = "SUPERVISOR"
    TPI_ENGINEER = "TPI_ENGINEER"

class ProjectPermissions:
    """
    Encapsulates all permissions related to the high-level Project resource.
    """
    CREATE = "project:create"
    READ_ALL = "project:read_all"
    READ_ASSIGNED = "project:read_assigned"
    ASSIGN_CONTRACTOR = "project:assign_contractor"
    ASSIGN_TPI = "project:assign_tpi"
    ASSIGN_SUPERVISOR = "project:assign_supervisor"
    CLOSE = "project:close"
class SitePermissions:
    """
    Encapsulates all permissions related to the high-level Project resource.
    """
    CREATE = "site:create"
    READ_ALL = "site:read_all"
    READ_ASSIGNED = "site:read_assigned"
    ASSIGN_TPI = "site:assign_tpi"
    ASSIGN_SUPERVISOR = "site:assign_supervisor"
    CLOSE = "site:close"
class ActivityPermissions:
    """
    Defines generic and specific permissions for the core workflow activities.
    This provides granular control over the submission and review process.
    """
    READ = "activity:read"
    APPROVE = "activity:approve"
    REJECT = "activity:reject"

    SUBMIT_TOOLBOX_TALK = "activity:submit_toolbox_talk"
    SUBMIT_INSTALL_DRS = "activity:submit_install_drs"
    SUBMIT_CREATE_EQUIPMENT = "activity:submit_create_equipment"
    SUBMIT_PNEUMATIC_TEST = "activity:submit_pneumatic_test"
    SUBMIT_NITROGEN_PURGING = "activity:submit_nitrogen_purging"
    SUBMIT_COMMISSIONING = "activity:submit_commissioning"

class UserManagementPermissions:
    """
    Groups permissions related to administrative user and vendor management.
    """
    MANAGE_USERS = "user:manage"
    MANAGE_CONTRACTORS = "contractor:manage"
    APPROVE_SUPERVISOR = "supervisor:approve"

class DocumentPermissions:
    """
    Controls access to the file upload and metadata management system.
    """
    UPLOAD = "document:upload"
    READ = "document:read"


class MaterialConsumptionPermissions:
    """
    Controls access to the Material Consumption submission and approval workflow.
    """
    CREATE = "material_consumption:create"
    READ = "material_consumption:read"
    UPDATE = "material_consumption:update"
    DELETE = "material_consumption:delete"
    APPROVE = "material_consumption:approve"
    REJECT = "material_consumption:reject"

class OCRPermissions:
    """
    Controls access to OCR (Optical Character Recognition) functionality.
    """
    PROCESS_IMAGE = "ocr:process_image"

class DRSActivityType(str, Enum):
    INSTALL_DRS = "Install DRS"
    CREATE_EQUIPMENT = "Create Equipment"
    PNEUMATIC_TEST = "Pneumatic Test"
    NITROGEN_PURGING = "Nitrogen Purging"
    COMMISSIONING = "Commissioning"
class InstallDRSSubActivity(str, Enum):
    CIVIL_WORK = "Civil work"
    EARTHING = "Earthing"
    DRS_INSTALLATION = "DRS Installation"
class SubEquipmentType(str, Enum):
    METER = "Meter"
    REGULATOR = "Regulator"
    GAUGE = "Gauge"
    # FIRE_EXTINGUISHER = "Fire extinguisher"
    GDS = "GDS"
    FILTER = "Filter"

class EquipmentType(str, Enum):
    JOINTS = "Joints"
    BENDS = "Bends"
    VALVES = "Valves"
    TEES = "Tees"
    ELBOW = "Elbow"
    REDUCER = "Reducer"
    TEST_LEAD_POINT = "Test Lead Point"
    PIPELINE = "Pipeline"

class ValveType(str, Enum):
    BALL_VALVE = "Ball Valve"
    GLOBE_VALVE = "Globe Valve"
    PLUG_VALVE = "Plug Valve"
    BUTTERFLY_VALVE = "Butterfly Valve"

class TPIAction(str, Enum):
    APPROVE = "approve"
    REWORK = "rework"
class GpsSource(str, Enum):
    SYSTEM_GPS = "system_gps"
    ARROW_DEVICE = "arrow_device"
    MANUAL = "manual"