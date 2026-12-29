"""Global template context processor for role, section theme, unread notifications, and datalist suggestions."""
from django.utils.translation import gettext as _

from core.models import Notification, UserProfile
from core.permissions import get_user_role
from core.services import role_section_name

DEFAULT_VILLAGES = [
    "Thondamuthur Village",
    "Pollachi North",
    "Gandhipuram Market",
    "RS Puram Point",
    "Ukkadam Hub",
    "Singanallur Hub",
    "Vellalore Waste Store",
    "Kinathukadavu Farm",
    "Annur Poultry Point",
    "Mettupalayam",
    "Sulur",
    "Avinashi",
]


def site_context(request):
    user = getattr(request, "user", None)
    role = get_user_role(user) if (user and user.is_authenticated) else None
    profile = getattr(user, "profile", None) if (user and user.is_authenticated) else None
    active_role_label = ""
    if user and user.is_authenticated:
        if user.is_superuser:
            active_role_label = _("Admin")
        elif profile:
            active_role_label = profile.role_badge_label
    unread_count = 0
    if user and user.is_authenticated:
        unread_count = Notification.objects.filter(recipient=user, is_read=False).count()

    db_villages = list(
        UserProfile.objects.exclude(village_area="")
        .values_list("village_area", flat=True)
        .distinct()[:30]
    )
    village_suggestions = sorted(set(DEFAULT_VILLAGES) | set(db_villages))

    return {
        "user_role": role,
        "active_role_label": active_role_label,
        "is_vendor_verified": bool(profile.is_verified) if profile else False,
        "default_section": role_section_name(role),
        "unread_notification_count": unread_count,
        "village_suggestions": village_suggestions,
    }
