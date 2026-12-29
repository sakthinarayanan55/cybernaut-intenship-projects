from django.contrib import admin

from transport.models import LocationPing, Trip, Vehicle, VehicleBooking


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ("vehicle_number", "name", "vehicle_type", "capacity_kg", "rent_per_10km", "transporter", "is_available", "is_active")
    list_filter = ("vehicle_type", "is_available", "is_active")
    search_fields = ("vehicle_number", "name", "location", "transporter__username")


@admin.register(VehicleBooking)
class VehicleBookingAdmin(admin.ModelAdmin):
    list_display = ("readable_id", "vehicle", "renter", "owner", "booking_date", "total_price", "status", "payment_status")
    list_filter = ("status", "payment_status")
    search_fields = ("readable_id", "vehicle__vehicle_number", "renter__username", "owner__username")


@admin.register(Trip)
class TripAdmin(admin.ModelAdmin):
    list_display = ("readable_id", "service_type", "transporter", "vehicle", "status", "assigned_at")
    list_filter = ("service_type", "status")
    search_fields = ("readable_id", "pickup_area", "drop_area")


@admin.register(LocationPing)
class LocationPingAdmin(admin.ModelAdmin):
    list_display = ("trip", "lat", "lng", "source", "recorded_at")
    list_filter = ("source",)
