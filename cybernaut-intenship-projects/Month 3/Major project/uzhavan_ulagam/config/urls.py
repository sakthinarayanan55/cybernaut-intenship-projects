"""URL configuration for உழவன் உலகம் (Uzhavan Ulagam)."""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from core.views import assistant_api_view, poll_status_view, set_language_view
from waste.views import cron_expire_view

urlpatterns = [
    path("admin/", admin.site.urls),
    path("lang/", set_language_view, name="set_language"),
    path("api/poll/", poll_status_view, name="api_poll"),
    path("api/assistant/", assistant_api_view, name="api_assistant"),
    path("api/cron/expire/", cron_expire_view, name="cron_expire"),
    path("", include("core.urls")),
    path("market/", include("market.urls")),
    path("waste/", include("waste.urls")),
    path("transport/", include("transport.urls")),
    path("payments/", include("payments.urls")),
    path("irrigation/", include("irrigation.urls")),
    path("farm-manage/", include("farm_ops.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler403 = "core.views.error_403"
handler404 = "core.views.error_404"
handler500 = "core.views.error_500"
