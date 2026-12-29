"""
WSGI config for உழவன் உலகம் (Uzhavan Ulagam).
Exposes both `application` and `app` for Vercel Python runtime compatibility.
"""
import os
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()
app = application
