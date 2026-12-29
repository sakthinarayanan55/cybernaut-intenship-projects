from django.contrib import admin

from farm_ops.models import FarmEquipment, FarmUnit, LivestockBatch


@admin.register(FarmUnit)
class FarmUnitAdmin(admin.ModelAdmin):
    list_display = ("name", "owner", "farm_type", "unit_type", "capacity", "area_sqft")
    list_filter = ("farm_type", "unit_type")
    search_fields = ("name", "owner__username", "village_area")


@admin.register(LivestockBatch)
class LivestockBatchAdmin(admin.ModelAdmin):
    list_display = ("batch_name", "owner", "unit", "count", "daily_feed_kg", "health_status")
    list_filter = ("health_status",)
    search_fields = ("batch_name", "owner__username", "unit__name")


@admin.register(FarmEquipment)
class FarmEquipmentAdmin(admin.ModelAdmin):
    list_display = ("name", "owner", "unit", "equipment_type", "quantity", "is_running")
    list_filter = ("equipment_type", "is_running")
    search_fields = ("name", "owner__username", "unit__name")
