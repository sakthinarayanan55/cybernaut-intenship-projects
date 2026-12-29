from django.contrib import admin

from waste.models import FarmRequest, ManureListing, ManureOrder, WasteLot


@admin.register(WasteLot)
class WasteLotAdmin(admin.ModelAdmin):
    list_display = ("readable_id", "vegetable", "available_qty_kg", "disposition", "status", "source", "created_at")
    list_filter = ("disposition", "status", "source", "vegetable")
    search_fields = ("readable_id", "village_area")


@admin.register(FarmRequest)
class FarmRequestAdmin(admin.ModelAdmin):
    list_display = ("readable_id", "waste_lot", "farm_owner", "qty_kg", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("readable_id", "farm_owner__username")


@admin.register(ManureListing)
class ManureListingAdmin(admin.ModelAdmin):
    list_display = ("readable_id", "category", "manure_type", "unit", "farm_owner", "price_per_kg", "available_qty_kg", "is_active")
    list_filter = ("category", "manure_type", "is_active")


@admin.register(ManureOrder)
class ManureOrderAdmin(admin.ModelAdmin):
    list_display = ("readable_id", "manure_listing", "farmer_buyer", "qty_kg", "total_price", "status")
    list_filter = ("status",)
