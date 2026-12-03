"""Django Admin registrations for operational inspection."""
from django.contrib import admin

from .models import (
    Announcement,
    Attendance,
    AuditLog,
    Event,
    LiveSyncState,
    Shift,
    Signup,
    Volunteer,
    Zone,
)


@admin.register(Zone)
class ZoneAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "is_active", "updated_at")
    search_fields = ("code", "name")


@admin.register(Volunteer)
class VolunteerAdmin(admin.ModelAdmin):
    list_display = ("volunteer_code", "display_name", "role", "is_role_approved", "is_active_member")
    list_filter = ("role", "is_role_approved", "is_active_member")
    search_fields = ("volunteer_code", "display_name", "user__username")


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "event_date", "status")
    list_filter = ("status", "event_date")
    search_fields = ("code", "title")


@admin.register(Shift)
class ShiftAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "zone", "required_role", "start_time", "capacity", "status", "version")
    list_filter = ("status", "zone", "required_role")
    search_fields = ("code", "title")


@admin.register(Signup)
class SignupAdmin(admin.ModelAdmin):
    list_display = ("code", "shift", "volunteer", "status", "version", "created_at")
    list_filter = ("status",)
    search_fields = ("code", "shift__code", "volunteer__volunteer_code")


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ("code", "signup", "status", "checked_in_at", "checked_out_at")
    list_filter = ("status",)


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "severity", "zone", "is_active", "created_at")
    list_filter = ("severity", "is_active")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("code", "action", "actor_username", "actor_role", "target_type", "target_id", "result", "created_at")
    list_filter = ("result", "action", "actor_role")
    readonly_fields = [f.name for f in AuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LiveSyncState)
class LiveSyncStateAdmin(admin.ModelAdmin):
    list_display = ("id", "revision", "last_event_summary", "updated_at")

