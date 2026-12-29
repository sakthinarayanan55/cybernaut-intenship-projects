from django.urls import path

from irrigation import views

app_name = "irrigation"

urlpatterns = [
    path("", views.dashboard_view, name="dashboard"),
    path("land/add/", views.add_land_view, name="add_land"),
    path("land/<int:pk>/delete/", views.delete_land_view, name="delete_land"),
    path("motor/add/", views.add_motor_view, name="add_motor"),
    path("motor/<int:pk>/toggle/", views.toggle_motor_view, name="toggle_motor"),
    path("motor/<int:pk>/delete/", views.delete_motor_view, name="delete_motor"),
    path("cultivation/add/", views.add_cultivation_view, name="add_cultivation"),
    path("cultivation/<int:pk>/status/", views.update_cultivation_status_view, name="update_cultivation_status"),
    path("cultivation/<int:pk>/delete/", views.delete_cultivation_view, name="delete_cultivation"),
]
