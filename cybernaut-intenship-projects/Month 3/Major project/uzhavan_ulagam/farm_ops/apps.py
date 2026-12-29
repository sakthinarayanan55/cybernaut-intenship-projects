from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class FarmOpsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "farm_ops"
    verbose_name = _("Farm Operations Management")
