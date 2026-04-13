from app.core.enums import (
    UserRole,
    ProjectPermissions,
    ActivityPermissions,
    UserManagementPermissions,
    DocumentPermissions,
    MaterialConsumptionPermissions,
    OCRPermissions, SitePermissions
)

# This dictionary is the single source of truth for the entire RBAC system.
# It maps each internal UserRole to a set of specific permissions, defining
# exactly what each role is authorized to do within the application.
ROLE_PERMISSIONS = {

    UserRole.ADMIN: {
        perm
        for perm_class in [
            ProjectPermissions,
            ActivityPermissions,
            UserManagementPermissions,
            DocumentPermissions,
            MaterialConsumptionPermissions,
        ]
        for perm in perm_class.__dict__.values()
        if isinstance(perm, str) and not perm.startswith("__")
    },

    UserRole.TM: {
        ProjectPermissions.READ_ALL,
        ActivityPermissions.READ,
        DocumentPermissions.READ,
    },

    UserRole.BPCL_ENGINEER: {
        ProjectPermissions.CREATE,
        ProjectPermissions.READ_ALL,
        ProjectPermissions.ASSIGN_CONTRACTOR,
        ProjectPermissions.ASSIGN_TPI,
        ProjectPermissions.CLOSE,
        ActivityPermissions.READ,
        DocumentPermissions.UPLOAD,
        DocumentPermissions.READ,
        SitePermissions.ASSIGN_TPI,

    },

    UserRole.CONTRACTOR: {
        ProjectPermissions.READ_ASSIGNED,
        SitePermissions.CREATE,
        SitePermissions.ASSIGN_SUPERVISOR,
        SitePermissions.CLOSE,
        ProjectPermissions.ASSIGN_SUPERVISOR,
        ActivityPermissions.READ,
        ActivityPermissions.SUBMIT_TOOLBOX_TALK,
        ActivityPermissions.SUBMIT_INSTALL_DRS,
        ActivityPermissions.SUBMIT_PNEUMATIC_TEST,
        ActivityPermissions.SUBMIT_NITROGEN_PURGING,
        ActivityPermissions.SUBMIT_CREATE_EQUIPMENT,
        ActivityPermissions.SUBMIT_COMMISSIONING,
        DocumentPermissions.UPLOAD,
        DocumentPermissions.READ,
        MaterialConsumptionPermissions.CREATE,
        MaterialConsumptionPermissions.UPDATE,
        MaterialConsumptionPermissions.DELETE,
        OCRPermissions.PROCESS_IMAGE,
    },

    UserRole.SUPERVISOR: {
        ProjectPermissions.READ_ASSIGNED,
        ActivityPermissions.READ,
        ActivityPermissions.SUBMIT_CREATE_EQUIPMENT,
        ActivityPermissions.SUBMIT_TOOLBOX_TALK,
        DocumentPermissions.UPLOAD,
        DocumentPermissions.READ,
        OCRPermissions.PROCESS_IMAGE,
    },

    UserRole.TPI_ENGINEER: {
        ProjectPermissions.READ_ASSIGNED,
        ActivityPermissions.READ,
        ActivityPermissions.APPROVE,
        ActivityPermissions.REJECT,
        DocumentPermissions.READ,
        MaterialConsumptionPermissions.APPROVE,
        MaterialConsumptionPermissions.REJECT,
    },
}
 