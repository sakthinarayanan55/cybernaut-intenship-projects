"""Planner application configuration."""
from django.apps import AppConfig


class PlannerConfig(AppConfig):
    """App configuration for VolunteerConnect - Live Shift Planner."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "planner"
    verbose_name = "VolunteerConnect Live Shift Planner"

