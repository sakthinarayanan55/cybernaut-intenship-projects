from django.urls import path

from farm_ops import views

app_name = "farm_ops"

urlpatterns = [
    path("", views.dashboard_view, name="dashboard"),
    path("unit/add/", views.add_unit_view, name="add_unit"),
    path("unit/<int:pk>/delete/", views.delete_unit_view, name="delete_unit"),
    path("equipment/add/", views.add_equipment_view, name="add_equipment"),
    path("equipment/<int:pk>/toggle/", views.toggle_equipment_view, name="toggle_equipment"),
    path("equipment/<int:pk>/delete/", views.delete_equipment_view, name="delete_equipment"),
    path("stock/add/", views.add_stock_view, name="add_stock"),
    path("stock/<int:pk>/status/", views.update_stock_status_view, name="update_stock_status"),
    path("stock/<int:pk>/delete/", views.delete_stock_view, name="delete_stock"),
]
