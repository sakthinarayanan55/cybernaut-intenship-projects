from django.urls import path

from transport import views

app_name = "transport"

urlpatterns = [
    path("", views.transport_directory_view, name="directory"),
    path("vehicles/add/", views.add_vehicle_view, name="add_vehicle"),
    path("vehicles/<int:pk>/book/", views.book_vehicle_view, name="book_vehicle"),
    path("vehicles/<int:pk>/toggle/", views.toggle_vehicle_availability_view, name="toggle_vehicle"),
    path("bookings/", views.bookings_list_view, name="bookings_list"),
    path("trips/", views.my_trips_view, name="my_trips"),
    path("assign/<str:service_type>/<int:target_id>/", views.assign_trip_view, name="assign_trip"),
    path("trips/<int:pk>/", views.trip_detail_view, name="trip_detail"),
    path("trips/<int:pk>/status/", views.trip_status_action_view, name="trip_status"),
    path("trips/<int:pk>/ping/", views.trip_ping_api, name="trip_ping"),
    path("trips/<int:pk>/state/", views.trip_state_api, name="trip_state"),
]
