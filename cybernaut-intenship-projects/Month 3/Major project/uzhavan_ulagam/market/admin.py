from django.contrib import admin

from market.models import Listing, Order


@admin.register(Listing)
class ListingAdmin(admin.ModelAdmin):
    list_display = (
        "readable_id",
        "vegetable",
        "farmer",
        "grade",
        "price_per_kg",
        "available_qty_kg",
        "reserved_qty_kg",
        "status",
        "expires_at",
    )
    list_filter = ("status", "grade", "vegetable", "waste_moved")
    search_fields = ("readable_id", "farmer__username", "village_area")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("readable_id", "listing", "buyer", "qty_kg", "total_price", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("readable_id", "buyer__username", "listing__readable_id")
