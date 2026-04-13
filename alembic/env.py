
import sys, os
import importlib
import pkgutil
from logging.config import fileConfig
from sqlalchemy import engine_from_config, pool, create_engine
from alembic import context

# ensure app importable
sys.path.append(os.getcwd())

from app.core.database import Base
from app.core.config import settings
from app.modules.users.models import User
from app.modules.geoarea.models import *
from app.modules.status.models import Status


from app.modules.assets.models import Asset

from app.modules.contractors.models import Contractor
from app.modules.tpi_engineers.models import TpiEngineer


from app.modules.supervisor.models import Supervisor
from app.modules.projects.models import Project
from app.modules.sites.models import Site
from app.modules.notifications.models import Notification
from app.modules.install_drs.models import InstallDRS
from app.modules.equipments.models import Equipment, SubEquipment
from app.modules.toolbox_talk.models import ToolboxTalk
from app.modules.nitrogen_purging.models import NitrogenPurging
from app.modules.pneumatic_test.models import PneumaticTest
from app.modules.commissioning.models import Commissioning
from app.modules.comments.models import Comment
from app.modules.material_consumption.models import MaterialConsumption
from app.modules.documents.models import Document
from app.modules.webhooks.models import WebhookEvent
from app.modules.pin_code.models import PincodeMaster
from app.modules.auth.models import *
from app.modules.activities.models import *


# Import any other models like forms, etc.

# Auto-import ALL models from all modules so Alembic can detect them
# import app.modules
# for importer, module_name, is_pkg in pkgutil.iter_modules(app.modules.__path__):
#     try:
#         # Import the models.py from each module if it exists
#         importlib.import_module(f"app.modules.{module_name}.models")
#     except ModuleNotFoundError:
#         # Skip if module doesn't have models.py
#         pass

config = context.config
# fileConfig(config.config_file_name)
if config.config_file_name is not None:
    try:
        fileConfig(config.config_file_name)
    except KeyError:
        pass


# use settings for URL
config.set_main_option("sqlalchemy.url", settings.database_url.replace('+asyncpg', ''))

target_metadata = Base.metadata

def run_migrations_offline():
    url = config.get_main_option("sqlalchemy.url")
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()

def run_migrations_online():
    # use a sync engine for migrations (alembic does not run autogenerate against AsyncEngine)
    url = config.get_main_option("sqlalchemy.url")
    connectable = create_engine(url)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
