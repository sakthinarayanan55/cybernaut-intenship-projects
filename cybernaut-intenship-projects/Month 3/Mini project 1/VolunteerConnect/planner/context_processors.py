"""Template context processors for role metadata, announcements, and live sync state."""
from .models import Announcement
from .permissions import (
    can_approve_roles,
    can_change_portal_role,
    can_create_event,
    can_delete_announcement,
    can_export_roster,
    can_manage_users,
    can_manage_zones,
    is_admin,
    is_coordinator,
    is_organizer_or_admin,
)
from .services import get_live_sync_state


def portal_context(request):
    """Provide authenticated profile, role permissions, global notices, and live sync cursor."""
    profile = None
    home_route = "login"
    perms = {
        "is_coordinator": False,
        "is_organizer_or_admin": False,
        "is_admin": False,
        "can_create_event": False,
        "can_manage_zones": False,
        "can_approve_roles": False,
        "can_change_portal_role": False,
        "can_manage_users": False,
        "can_export_roster": False,
    }
    global_announcements = []
    if request.user.is_authenticated:
        profile = getattr(request.user, "profile", None)
        if profile is None and request.user.is_superuser:
            from .permissions import get_volunteer_profile
            try:
                profile = get_volunteer_profile(request.user)
            except Exception:
                profile = None
        if profile is not None and profile.is_active_member:
            perms = {
                "is_coordinator": is_coordinator(profile),
                "is_organizer_or_admin": is_organizer_or_admin(profile),
                "is_admin": is_admin(profile),
                "can_create_event": can_create_event(profile),
                "can_manage_zones": can_manage_zones(profile),
                "can_approve_roles": can_approve_roles(profile),
                "can_change_portal_role": can_change_portal_role(profile),
                "can_manage_users": can_manage_users(profile),
                "can_export_roster": can_export_roster(profile),
            }
            if is_admin(profile):
                home_route = "admin_console"
            elif is_organizer_or_admin(profile):
                home_route = "organizer_console"
            elif is_coordinator(profile):
                home_route = "zone_control"
            else:
                home_route = "volunteer_portal"

            global_announcements = list(
                Announcement.objects.select_related("zone", "shift__zone").filter(is_active=True)[:6]
            )
            for ann in global_announcements:
                ann.can_delete = can_delete_announcement(profile, ann)

    sync_state = get_live_sync_state()
    return {
        "APP_TITLE": "VolunteerConnect - Live Shift Planner",
        "portal_profile": profile,
        "portal_perms": perms,
        "portal_home_route": home_route,
        "initial_sync_state": sync_state,
        "global_announcements": global_announcements,
    }
