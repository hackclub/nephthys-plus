import os

from piccolo.conf.apps import AppConfig

CURRENT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))

APP_CONFIG = AppConfig(
    app_name="knowledge",
    migrations_folder_path=os.path.join(CURRENT_DIRECTORY, "migrations"),
    migration_dependencies=[],
    commands=[],
)
