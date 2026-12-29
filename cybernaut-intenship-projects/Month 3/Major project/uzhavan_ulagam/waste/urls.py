from django.urls import path

from waste import views

app_name = "waste"

urlpatterns = [
    path("", views.waste_store_view, name="store"),
    path("lots/<int:pk>/", views.waste_lot_detail_view, name="lot_detail"),
    path("requests/", views.feed_requests_list_view, name="requests_list"),
    path("requests/<int:pk>/action/", views.feed_request_action_view, name="request_action"),
    path("manure/", views.manure_market_view, name="manure_market"),
    path("manure/new/", views.manure_create_view, name="manure_create"),
    path("manure/<int:pk>/", views.manure_detail_view, name="manure_detail"),
    path("manure/orders/", views.manure_orders_view, name="manure_orders"),
    path("manure/orders/<int:pk>/action/", views.manure_order_action_view, name="manure_order_action"),
]
