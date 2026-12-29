"""Django admin configuration for core accounts, vegetables, audit logs, and notifications."""
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import User

from core.models import Notification, StatusHistory, UserProfile, Vegetable


class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    extra = 0
    fields = ("role", "business_name", "gstin", "rating", "village_area", "contact_phone", "base_lat", "base_lng", "farm_animal_type", "is_verified", "verification_status", "verification_note", "preferred_lang")


admin.site.unregister(User)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    inlines = (UserProfileInline,)
    list_display = ("username", "first_name", "email", "get_role", "get_verified", "is_active")
    list_filter = ("profile__role", "profile__is_verified", "is_active")

    @admin.display(description="Role")
    def get_role(self, obj):
        return obj.profile.get_role_display() if hasattr(obj, "profile") else "-"

    @admin.display(boolean=True, description="Verified")
    def get_verified(self, obj):
        return obj.profile.is_verified if hasattr(obj, "profile") else False


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "business_name", "village_area", "farm_animal_type", "is_verified", "verification_status")
    list_filter = ("role", "is_verified", "verification_status", "farm_animal_type")
    search_fields = ("user__username", "user__first_name", "business_name", "village_area")
    actions = ["mark_verified"]

    @admin.action(description="Verify & approve selected vendor users")
    def mark_verified(self, request, queryset):
        queryset.update(is_verified=True, verification_status="approved")


@admin.register(Vegetable)
class VegetableAdmin(admin.ModelAdmin):
    list_display = ("code", "name_en", "name_ta", "shelf_life_hours", "is_active")
    list_filter = ("is_active",)
    search_fields = ("code", "name_en", "name_ta")


@admin.register(StatusHistory)
class StatusHistoryAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor", "entity_type", "readable_ref", "old_state", "new_state", "result")
    list_filter = ("result", "entity_type")
    search_fields = ("readable_ref", "note", "actor__username")
    readonly_fields = (
        "actor",
        "entity_type",
        "entity_id",
        "readable_ref",
        "old_state",
        "new_state",
        "result",
        "note",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("recipient", "message_key", "is_read", "created_at")
    list_filter = ("is_read", "message_key")
    search_fields = ("recipient__username", "message_key")
