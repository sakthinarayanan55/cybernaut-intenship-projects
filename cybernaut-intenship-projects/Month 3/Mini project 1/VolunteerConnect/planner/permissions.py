"""Server-side role-based access control and hierarchical delegation checks."""
from django.core.exceptions import PermissionDenied

from .models import Announcement, PortalRole, ShiftRoleType, Volunteer, Zone


def get_volunteer_profile(user) -> Volunteer:
    """Return the authenticated user's active Volunteer profile or deny access."""
    if not user or not user.is_authenticated:
        raise PermissionDenied("Authentication is required.")
    try:
        profile = user.profile
    except Volunteer.DoesNotExist as exc:
        if user.is_superuser:
            profile = Volunteer.objects.create(
                user=user,
                display_name=user.get_full_name() or user.username,
                role=PortalRole.ADMIN,
                is_role_approved=True,
                approved_roles=[label for _, label in ShiftRoleType.choices],
            )
        else:
            raise PermissionDenied("No volunteer portal profile is associated with this account.") from exc
    if not profile.is_active_member:
        raise PermissionDenied("This account is currently deactivated.")
    return profile


def is_admin(profile: Volunteer) -> bool:
    return profile.role == PortalRole.ADMIN


def is_organizer_or_admin(profile: Volunteer) -> bool:
    return profile.role in {PortalRole.ORGANIZER, PortalRole.ADMIN}


def is_coordinator(profile: Volunteer) -> bool:
    """True for Team Leaders (Zone Leads), Organizers, and Administrators."""
    return profile.role in {PortalRole.ZONE_LEAD, PortalRole.ORGANIZER, PortalRole.ADMIN}


def can_manage_zone(profile: Volunteer, zone: Zone | None) -> bool:
    """Check whether the user can manage shifts/signups/attendance in the given zone."""
    if is_organizer_or_admin(profile):
        return True
    if profile.role == PortalRole.ZONE_LEAD and zone is not None:
        return profile.assigned_zones.filter(pk=zone.pk).exists()
    return False


def can_create_event(profile: Volunteer) -> bool:
    return is_organizer_or_admin(profile)


def can_manage_zones(profile: Volunteer) -> bool:
    return is_organizer_or_admin(profile)


def can_approve_roles(profile: Volunteer) -> bool:
    """Admin, Organizer, and Team Leader (for volunteers) can manage shift role eligibility."""
    return is_coordinator(profile)


def can_manage_team_leaders(profile: Volunteer) -> bool:
    """Organizers and Administrators can assign/manage Team Leaders (Zone Leads) and their zones."""
    return is_organizer_or_admin(profile)


def can_change_portal_role(profile: Volunteer) -> bool:
    return is_admin(profile)


def can_manage_users(profile: Volunteer) -> bool:
    return is_admin(profile)


def can_delete_announcement(profile: Volunteer, announcement: Announcement | None = None) -> bool:
    """Organizers and Admins can delete any announcement; Team Leaders only in their assigned zones."""
    if is_organizer_or_admin(profile):
        return True
    if profile.role == PortalRole.ZONE_LEAD:
        if announcement is None:
            return True
        effective_zone = announcement.zone or (
            announcement.shift.zone if announcement.shift_id and announcement.shift else None
        )
        return effective_zone is not None and can_manage_zone(profile, effective_zone)
    return False


def can_export_roster(profile: Volunteer) -> bool:
    return is_coordinator(profile)


def manageable_zone_ids(profile: Volunteer) -> list[int]:
    """Return zone IDs this profile is allowed to manage."""
    if is_organizer_or_admin(profile):
        return list(Zone.objects.values_list("id", flat=True))
    if profile.role == PortalRole.ZONE_LEAD:
        return list(profile.assigned_zones.values_list("id", flat=True))
    return []
