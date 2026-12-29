from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class IrrigationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "irrigation"
    verbose_name = _("Irrigation & Farm Land")
