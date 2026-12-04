"""URL routing for VolunteerConnect - Live Shift Planner."""
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home_redirect_view, name="home"),
    path("login/", views.login_view, name="login"),
    path("register/", views.register_view, name="register"),
    path("logout/", views.logout_view, name="logout"),
    # Dedicated role webpages
    path("volunteer/", views.dashboard_view, name="volunteer_portal"),
    path("board/", views.dashboard_view, name="dashboard"),
    path("schedule/", views.my_schedule_view, name="my_schedule"),
    path("zone-portal/", views.zone_control_view, name="zone_control"),
    path("zone-control/", views.zone_control_view, name="zone_control_alias"),
    path("organizer-portal/", views.organizer_console_view, name="organizer_console"),
    path("organizer/", views.organizer_console_view, name="organizer_alias"),
    path("admin-portal/", views.admin_console_view, name="admin_console"),
    path("admin-console/", views.admin_console_view, name="admin_console_alias"),
    path("operations/", views.operations_view, name="operations"),
    path("shifts/<str:code>/", views.shift_detail_view, name="shift_detail"),
    path("audit/", views.audit_log_view, name="audit_log"),
    # Live polling & JSON mutation endpoints
    path("api/csrf-token/", views.api_csrf_token, name="api_csrf_token"),
    path("api/live-state/", views.api_live_state, name="api_live_state"),
    path("api/zones/create/", views.api_create_zone, name="api_create_zone"),
    path("api/zones/<str:code>/update/", views.api_update_zone, name="api_update_zone"),
    path("api/events/create/", views.api_create_event, name="api_create_event"),
    path("api/events/<str:code>/update/", views.api_update_event, name="api_update_event"),
    path("api/shifts/create/", views.api_create_shift, name="api_create_shift"),
    path("api/shifts/<str:code>/update/", views.api_update_shift, name="api_update_shift"),
    path("api/signups/create/", views.api_create_signup, name="api_create_signup"),
    path("api/signups/<str:code>/review/", views.api_review_signup, name="api_review_signup"),
    path("api/signups/<str:code>/withdraw/", views.api_withdraw_signup, name="api_withdraw_signup"),
    path("api/attendance/<str:code>/mark/", views.api_mark_attendance, name="api_mark_attendance"),
    path("api/volunteers/<str:code>/roles/", views.api_update_volunteer_roles, name="api_update_volunteer_roles"),
    path("api/admin/users/create/", views.api_admin_create_user, name="api_admin_create_user"),
    path("api/admin/users/<str:code>/update/", views.api_admin_update_user, name="api_admin_update_user"),
    path("api/admin/users/<str:code>/delete/", views.api_admin_delete_user, name="api_admin_delete_user"),
    path("api/announcements/create/", views.api_create_announcement, name="api_create_announcement"),
    path("api/announcements/<str:code>/delete/", views.api_delete_announcement, name="api_delete_announcement"),
    path("api/export/roster.csv", views.export_roster_csv, name="export_roster_csv"),
]
