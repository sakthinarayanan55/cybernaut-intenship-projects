"""Role-based and object-level permission helpers."""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.utils.translation import gettext as _

from core.models import AuditResult, Role, StatusHistory


def get_user_role(user) -> str | None:
    """Return user's role string, treating Django superusers as admin."""
    if not user or not user.is_authenticated:
        return None
    if user.is_superuser:
        return Role.ADMIN
    profile = getattr(user, "profile", None)
    return profile.role if profile else None


def log_denied_access(user, entity_type: str, readable_ref: str = "", note: str = "") -> None:
    """Record a denied access attempt in StatusHistory for admin audit review."""
    StatusHistory.objects.create(
        actor=user if (user and user.is_authenticated) else None,
        entity_type=entity_type,
        readable_ref=readable_ref,
        old_state="",
        new_state="",
        result=AuditResult.DENIED,
        note=note[:255],
    )


def role_required(*allowed_roles: str):
    """Decorator enforcing authenticated role membership on views and APIs."""

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            role = get_user_role(request.user)
            if role not in allowed_roles and role != Role.ADMIN:
                log_denied_access(
                    request.user,
                    entity_type="route",
                    readable_ref=request.path[:40],
                    note=f"Role '{role}' blocked; allowed={','.join(allowed_roles)}",
                )
                raise PermissionDenied(_("You do not have permission to view this page."))
            # Block unverified vendor accounts from accessing vendor dashboards/selling routes
            if role not in (Role.BUYER, Role.ADMIN):
                profile = getattr(request.user, "profile", None)
                if profile and not profile.is_verified:
                    return redirect("core:pending_approval")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


def farmer_only_required(view_func):
    """Strict decorator: ONLY authenticated, verified Farmer accounts may access. No guests, no other roles, no Admin."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        role = get_user_role(request.user)
        if role != Role.FARMER:
            log_denied_access(
                request.user,
                entity_type="route",
                readable_ref=request.path[:40],
                note=f"Strict farmer-only route blocked role='{role}'",
            )
            raise PermissionDenied(_("Only logged-in Farmers can access the Irrigation section."))
        profile = getattr(request.user, "profile", None)
        if profile and not profile.is_verified:
            return redirect("core:pending_approval")
        return view_func(request, *args, **kwargs)

    return _wrapped


def farm_owner_only_required(view_func):
    """Strict decorator: ONLY authenticated, verified Animal Farm Owner accounts may access. No guests, no other roles, no Admin."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        role = get_user_role(request.user)
        if role != Role.FARM_OWNER:
            log_denied_access(
                request.user,
                entity_type="route",
                readable_ref=request.path[:40],
                note=f"Strict farm-owner-only route blocked role='{role}'",
            )
            raise PermissionDenied(_("Only logged-in Animal Farm Owners can access Farm Management."))
        profile = getattr(request.user, "profile", None)
        if profile and not profile.is_verified:
            return redirect("core:pending_approval")
        return view_func(request, *args, **kwargs)

    return _wrapped


def ensure_owner_or_admin(user, owner_id: int, entity_type: str, readable_ref: str = "") -> None:
    """Raise 403 and audit-log if user is neither the object owner nor Admin."""
    role = get_user_role(user)
    if role == Role.ADMIN:
        return
    if not user.is_authenticated or user.id != owner_id:
        log_denied_access(
            user,
            entity_type=entity_type,
            readable_ref=readable_ref,
            note="Object-level ownership check failed",
        )
        raise PermissionDenied(_("You do not have permission to access this record."))
