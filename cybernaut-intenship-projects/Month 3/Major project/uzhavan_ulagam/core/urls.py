from django.urls import path

from core import views

app_name = "core"

urlpatterns = [
    path("", views.landing_view, name="landing"),
    path("explore/", views.explore_view, name="explore"),
    path("login/", views.login_view, name="login"),
    path("register/", views.register_view, name="register"),
    path("pending-approval/", views.pending_approval_view, name="pending_approval"),
    path("profile/", views.profile_view, name="profile"),
    path("logout/", views.logout_view, name="logout"),
    path("dashboard/", views.dashboard_redirect, name="dashboard"),
    path("dashboard/farmer/", views.farmer_home, name="farmer_home"),
    path("dashboard/buyer/", views.buyer_home, name="buyer_home"),
    path("dashboard/transporter/", views.transporter_home, name="transporter_home"),
    path("dashboard/waste-manager/", views.waste_home, name="waste_home"),
    path("dashboard/farm-owner/", views.farm_home, name="farm_home"),
    path("dashboard/admin/", views.admin_home, name="admin_home"),
    path("dashboard/admin/vendors/", views.admin_vendors_view, name="admin_vendors"),
    path("dashboard/admin/vendors/<int:profile_id>/action/", views.admin_vendor_action_view, name="admin_vendor_action"),
    path("notifications/", views.notifications_view, name="notifications"),
    path("audit-logs/", views.audit_logs_view, name="audit_logs"),
    path("reports/export/<str:report_type>/", views.export_csv_view, name="export_csv"),
]
