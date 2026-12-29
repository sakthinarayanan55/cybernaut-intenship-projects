from django.contrib import admin

from irrigation.models import CropCultivation, FarmLand, IrrigationMotor


@admin.register(FarmLand)
class FarmLandAdmin(admin.ModelAdmin):
    list_display = ("name", "farmer", "area_acres", "village_area", "water_source", "soil_type")
    list_filter = ("water_source",)
    search_fields = ("name", "village_area", "farmer__username")


@admin.register(IrrigationMotor)
class IrrigationMotorAdmin(admin.ModelAdmin):
    list_display = ("name", "farmer", "land", "motor_type", "hp_rating", "is_running", "last_started_at")
    list_filter = ("motor_type", "is_running")
    search_fields = ("name", "farmer__username", "land__name")


@admin.register(CropCultivation)
class CropCultivationAdmin(admin.ModelAdmin):
    list_display = ("crop_name", "farmer", "land", "area_acres", "irrigation_method", "status", "planted_date")
    list_filter = ("status", "irrigation_method")
    search_fields = ("crop_name", "farmer__username", "land__name")
