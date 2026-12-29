from django.urls import path

from market import views

app_name = "market"

urlpatterns = [
    path("", views.market_browse_view, name="browse"),
    path("prices/", views.price_board_view, name="price_board"),
    path("meat-animals/", views.meat_animals_showcase_view, name="meat_animals"),
    path("listings/new/", views.listing_create_view, name="listing_create"),
    path("listings/<int:pk>/", views.listing_detail_view, name="listing_detail"),
    path("listings/<int:pk>/edit/", views.listing_edit_view, name="listing_edit"),
    path("listings/<int:pk>/delete/", views.listing_delete_view, name="listing_delete"),
    path("my-listings/", views.my_listings_view, name="my_listings"),
    path("orders/", views.orders_list_view, name="orders_list"),
    path("orders/<int:pk>/", views.order_detail_view, name="order_detail"),
    path("orders/<int:pk>/action/", views.order_action_view, name="order_action"),
    path("orders/<int:pk>/review/", views.submit_review_view, name="submit_review"),
]
