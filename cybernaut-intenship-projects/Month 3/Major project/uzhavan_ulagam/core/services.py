"""Shared services: audit logging, bilingual notifications, state transitions."""
from django.utils.translation import gettext as _

from core.models import AuditResult, Notification, Role, StatusHistory

# Registry of translatable notification templates keyed by message_key
NOTIFICATION_TEMPLATES = {
    "welcome": _("Welcome to Uzhavan Ulagam, %(name)s!"),
    "order_placed": _("New order %(ref)s placed for %(qty)s kg."),
    "order_status": _("Order %(ref)s status changed to %(status)s."),
    "listing_expired": _("Listing %(ref)s expired. %(qty)s kg moved to Wastage Store."),
    "waste_sorted": _("Wastage lot %(ref)s sorted as %(status)s."),
    "farm_request_status": _("Feed request %(ref)s status changed to %(status)s."),
    "manure_order_status": _("Manure order %(ref)s status changed to %(status)s."),
    "trip_assigned": _("Trip %(ref)s assigned to you."),
    "trip_status": _("Trip %(ref)s updated to %(status)s."),
    "payment_success": _("Payment confirmed for %(ref)s (₹%(amount)s). Invoice ready."),
    "payment_received": _("Payment received for %(ref)s (₹%(amount)s)."),
    "payment_failed": _("Payment failed for %(ref)s. Please retry."),
    "payment_refunded": _("Payment refunded for %(ref)s (₹%(amount)s)."),
}


def render_notification(notification: Notification) -> str:
    """Render a Notification dynamically in the currently active language."""
    template = str(NOTIFICATION_TEMPLATES.get(notification.message_key, notification.message_key))
    ctx = notification.context_json or {}
    # Translate status code inside context if provided
    translated_ctx = dict(ctx)
    if "status" in translated_ctx:
        translated_ctx["status"] = str(_(translated_ctx["status"]))
    try:
        return template % translated_ctx
    except (KeyError, TypeError, ValueError):
        return template


def log_status_change(
    *,
    actor,
    entity_type: str,
    entity_id: int | None = None,
    readable_ref: str = "",
    old_state: str = "",
    new_state: str = "",
    result: str = AuditResult.SUCCESS,
    note: str = "",
) -> StatusHistory:
    """Create an audit record in StatusHistory."""
    return StatusHistory.objects.create(
        actor=actor if (actor and getattr(actor, "is_authenticated", False)) else None,
        entity_type=entity_type,
        entity_id=entity_id,
        readable_ref=readable_ref,
        old_state=old_state,
        new_state=new_state,
        result=result,
        note=note[:255],
    )


def notify(recipient, message_key: str, context: dict | None = None) -> Notification:
    """Store a language-independent notification for a user."""
    return Notification.objects.create(
        recipient=recipient,
        message_key=message_key,
        context_json=context or {},
    )


def role_dashboard_url_name(role: str | None) -> str:
    """Return named URL for each role's dedicated dashboard."""
    mapping = {
        Role.FARMER: "core:farmer_home",
        Role.BUYER: "core:buyer_home",
        Role.TRANSPORTER: "core:transporter_home",
        Role.WASTE_MANAGER: "core:waste_home",
        Role.FARM_OWNER: "core:farm_home",
        Role.ADMIN: "core:admin_home",
    }
    return mapping.get(role or "", "core:landing")


def role_section_name(role: str | None) -> str:
    """Return CSS theme section key matching the unified green theme across dashboards."""
    if role == Role.WASTE_MANAGER:
        return "waste"
    if role == Role.TRANSPORTER:
        return "transport"
    if role == Role.ADMIN:
        return "admin"
    return "market"
