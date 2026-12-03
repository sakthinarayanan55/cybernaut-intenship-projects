"""ASGI config for VolunteerConnect - Live Shift Planner."""
import os
from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "volunteerconnect.settings")
application = get_asgi_application()

