# Piccolo config for the knowledge base's own database. Run its migrations with:
#   PICCOLO_CONF=knowledge.piccolo_conf piccolo migrations forwards knowledge
from piccolo.conf.apps import AppRegistry

from knowledge import config
from knowledge.tables import DB

config.require_database_url()

APP_REGISTRY = AppRegistry(apps=["knowledge.piccolo_app"])
__all__ = ["APP_REGISTRY", "DB"]
