"""Core views: landing, auth, language switch, 6 role dashboards, notifications, audit logs, errors."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import translation
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.forms import RegistrationForm, StyledLoginForm
from core.models import Notification, Role, StatusHistory, UserProfile, Vegetable
from core.permissions import get_user_role, role_required
from core.services import (
    log_status_change,
    notify,
    render_notification,
    role_dashboard_url_name,
)
from market.models import Listing, Order
from transport.models import Trip, Vehicle
from waste.models import FarmRequest, ManureListing, ManureOrder, WasteLot


def landing_view(request):
    """Public landing page showing bilingual vegetable catalog preview and live listings."""
    vegetables = Vegetable.objects.filter(is_active=True)[:8]
    featured_listings = (
        Listing.objects.filter(status="listed", available_qty_kg__gt=0)
        .select_related("vegetable", "farmer", "farmer__profile")
        .order_by("-created_at")[:6]
    )
    stats = {
        "vegetables": Vegetable.objects.filter(is_active=True).count(),
        "farmers": UserProfile.objects.filter(role=Role.FARMER).count(),
        "listings": Listing.objects.filter(status="listed", available_qty_kg__gt=0).count(),
        "waste_lots": WasteLot.objects.count(),
    }
    return render(
        request,
        "core/landing.html",
        {
            "vegetables": vegetables,
            "featured_listings": featured_listings,
            "stats": stats,
            "section": "market",
        },
    )


def explore_view(request):
    """Shared hub allowing every role (incl. Animal Farm Owners) to visit & explore all sections."""
    from waste.services import expire_overdue_listings

    expire_overdue_listings()
    context = {
        "section": "market",
        "market_listings": (
            Listing.objects.filter(status="listed", available_qty_kg__gt=0)
            .select_related("vegetable", "farmer", "farmer__profile")[:6]
        ),
        "manure_listings": (
            ManureListing.objects.filter(is_active=True, available_qty_kg__gt=0)
            .select_related("farm_owner", "farm_owner__profile")[:4]
        ),
        "stats": {
            "market_count": Listing.objects.filter(status="listed", available_qty_kg__gt=0).count(),
            "waste_total": WasteLot.objects.count(),
            "feed_safe_count": WasteLot.objects.filter(disposition="feed_safe", available_qty_kg__gt=0).count(),
            "farm_count": UserProfile.objects.filter(role=Role.FARM_OWNER).count(),
            "manure_count": ManureListing.objects.filter(is_active=True, available_qty_kg__gt=0).count(),
            "vehicle_count": Vehicle.objects.filter(is_active=True).count(),
            "trip_count": Trip.objects.count(),
        },
    }
    return render(request, "core/explore.html", context)


def poll_status_view(request):
    """Lightweight 5-second JSON polling endpoint (also triggers idempotent auto-expiry)."""
    from waste.services import expire_overdue_listings

    expire_overdue_listings()
    unread = 0
    if request.user.is_authenticated:
        unread = Notification.objects.filter(recipient=request.user, is_read=False).count()
    return JsonResponse(
        {
            "ok": True,
            "market_count": Listing.objects.filter(status="listed", available_qty_kg__gt=0).count(),
            "waste_count": WasteLot.objects.filter(disposition="feed_safe", available_qty_kg__gt=0).count(),
            "manure_count": ManureListing.objects.filter(is_active=True, available_qty_kg__gt=0).count(),
            "unread_alerts": unread,
        }
    )


def assistant_api_view(request):
    """Mini-AI live data analysis & voice navigation API (Tamil + English + Tanglish)."""
    from core.assistant import answer_query
    from waste.services import expire_overdue_listings

    expire_overdue_listings()
    query = request.GET.get("q", "").strip()
    lang = request.GET.get("lang") or translation.get_language() or "en"
    result = answer_query(query, user=request.user, lang=lang)
    return JsonResponse(result)


def login_view(request):
    if request.user.is_authenticated:
        return redirect(role_dashboard_url_name(get_user_role(request.user)))

    if request.method == "POST":
        form = StyledLoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            # Apply saved user language preference if present
            profile = getattr(user, "profile", None)
            lang = profile.preferred_lang if profile else request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME, "en")
            translation.activate(lang)
            log_status_change(
                actor=user,
                entity_type="auth",
                entity_id=user.id,
                readable_ref=user.username,
                old_state="anonymous",
                new_state="logged_in",
                note="User login",
            )
            messages.success(request, _("Welcome back!"))
            next_url = request.POST.get("next") or request.GET.get("next") or ""
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                response = redirect(next_url)
            else:
                response = redirect(role_dashboard_url_name(get_user_role(user)))
            response.set_cookie(
                settings.LANGUAGE_COOKIE_NAME,
                lang,
                max_age=settings.LANGUAGE_COOKIE_AGE,
                samesite=settings.LANGUAGE_COOKIE_SAMESITE,
            )
            return response
    else:
        form = StyledLoginForm(request)

    return render(
        request,
        "core/login.html",
        {
            "form": form,
            "next": request.GET.get("next", ""),
            "section": "market",
        },
    )


def register_view(request):
    if request.user.is_authenticated:
        return redirect(role_dashboard_url_name(get_user_role(request.user)))

    if request.method == "POST":
        form = RegistrationForm(request.POST, request.FILES)
        if form.is_valid():
            user = form.save()
            current_lang = translation.get_language() or "en"
            user.profile.preferred_lang = "ta" if current_lang.startswith("ta") else "en"
            user.profile.save(update_fields=["preferred_lang"])
            notify(user, "welcome", {"name": user.profile.display_name})
            is_vendor = user.profile.is_vendor
            log_status_change(
                actor=user,
                entity_type="auth",
                entity_id=user.id,
                readable_ref=user.username,
                old_state="new",
                new_state=f"registered:{user.profile.role}" + (":pending" if is_vendor else ":verified"),
                note=("Vendor registration queued for admin approval" if is_vendor else "Buyer registered"),
            )
            login(request, user)
            if is_vendor:
                messages.info(
                    request,
                    _("Registration submitted! Your vendor account and business photo are waiting for Admin verification."),
                )
                return redirect("core:pending_approval")
            messages.success(request, _("Account created successfully."))
            return redirect(role_dashboard_url_name(user.profile.role))
    else:
        form = RegistrationForm()

    return render(request, "core/register.html", {"form": form, "section": "market"})


@login_required
def pending_approval_view(request):
    """Status page for vendor registrations awaiting (or rejected by) Admin verification."""
    profile = getattr(request.user, "profile", None)
    if not profile or profile.is_verified or profile.role in (Role.BUYER, Role.ADMIN):
        return redirect(role_dashboard_url_name(get_user_role(request.user)))
    return render(
        request,
        "core/pending_approval.html",
        {"section": "market", "profile": profile},
    )


@login_required
def profile_view(request):
    """Role-aware Profile page clearly indicating the user's current role, verification & business photo."""
    from core.forms import ProfileUpdateForm
    from market.models import Order
    from payments.models import Invoice
    from transport.models import VehicleBooking

    profile = getattr(request.user, "profile", None)
    if profile is None:
        profile = UserProfile.objects.create(user=request.user, role=Role.BUYER, is_verified=True)

    if request.method == "POST":
        form = ProfileUpdateForm(request.POST, request.FILES, instance=profile)
        if form.is_valid():
            prof = form.save(commit=False)
            if form.cleaned_data.get("encoded_business_photo"):
                prof.business_photo = form.cleaned_data["encoded_business_photo"]
            prof.save()
            request.user.first_name = form.cleaned_data["first_name"]
            request.user.email = form.cleaned_data.get("email", "")
            request.user.save(update_fields=["first_name", "email"])
            messages.success(request, _("Profile updated successfully."))
            return redirect("core:profile")
    else:
        form = ProfileUpdateForm(
            instance=profile,
            initial={"first_name": request.user.first_name, "email": request.user.email},
        )

    role = get_user_role(request.user)
    stats = {
        "orders": Order.objects.filter(buyer=request.user).count(),
        "invoices": Invoice.objects.filter(user=request.user).count(),
        "bookings": VehicleBooking.objects.filter(renter=request.user).count(),
    }
    return render(
        request,
        "core/profile.html",
        {
            "section": "admin" if role == Role.ADMIN else ("transport" if role == Role.TRANSPORTER else "market"),
            "profile": profile,
            "role": role,
            "form": form,
            "stats": stats,
        },
    )


@role_required(Role.ADMIN)
def admin_vendors_view(request):
    """Admin Vendor Verification Queue with business photos and Approve/Reject actions."""
    from django.core.paginator import Paginator
    from core.models import VerificationStatus

    status_filter = request.GET.get("status", "pending").strip()
    qs = (
        UserProfile.objects.filter(
            role__in=[Role.FARMER, Role.FARM_OWNER, Role.TRANSPORTER, Role.WASTE_MANAGER]
        )
        .select_related("user")
        .order_by("-created_at")
    )
    if status_filter == "pending":
        qs = qs.filter(verification_status=VerificationStatus.PENDING)
    elif status_filter == "approved":
        qs = qs.filter(verification_status=VerificationStatus.APPROVED)
    elif status_filter == "rejected":
        qs = qs.filter(verification_status=VerificationStatus.REJECTED)

    counts = {
        "pending": UserProfile.objects.filter(
            role__in=[Role.FARMER, Role.FARM_OWNER, Role.TRANSPORTER, Role.WASTE_MANAGER],
            verification_status=VerificationStatus.PENDING,
        ).count(),
        "approved": UserProfile.objects.filter(
            role__in=[Role.FARMER, Role.FARM_OWNER, Role.TRANSPORTER, Role.WASTE_MANAGER],
            verification_status=VerificationStatus.APPROVED,
        ).count(),
        "rejected": UserProfile.objects.filter(
            role__in=[Role.FARMER, Role.FARM_OWNER, Role.TRANSPORTER, Role.WASTE_MANAGER],
            verification_status=VerificationStatus.REJECTED,
        ).count(),
    }
    page_obj = Paginator(qs, 12).get_page(request.GET.get("page"))
    return render(
        request,
        "core/admin_vendors.html",
        {
            "section": "admin",
            "vendors": page_obj.object_list,
            "page_obj": page_obj,
            "status_filter": status_filter,
            "counts": counts,
        },
    )


@role_required(Role.ADMIN)
@require_POST
def admin_vendor_action_view(request, profile_id: int):
    from django.shortcuts import get_object_or_404
    from core.models import VerificationStatus

    prof = get_object_or_404(UserProfile.objects.select_related("user"), pk=profile_id)
    action = request.POST.get("action", "").strip()
    note = request.POST.get("note", "").strip()[:255]
    if action == "approve":
        prof.is_verified = True
        prof.verification_status = VerificationStatus.APPROVED
        prof.verification_note = note
        prof.save(update_fields=["is_verified", "verification_status", "verification_note", "updated_at"])
        log_status_change(
            actor=request.user,
            entity_type="vendor_verify",
            entity_id=prof.user_id,
            readable_ref=prof.user.username,
            old_state="pending",
            new_state="approved",
            note=note or "Vendor approved by admin",
        )
        notify(prof.user, "welcome", {"name": prof.display_name})
        messages.success(request, _("%(name)s has been verified and can now use all vendor features.") % {"name": prof.display_name})
    elif action == "reject":
        prof.is_verified = False
        prof.verification_status = VerificationStatus.REJECTED
        prof.verification_note = note or "Please upload a clearer business photo and resubmit details."
        prof.save(update_fields=["is_verified", "verification_status", "verification_note", "updated_at"])
        log_status_change(
            actor=request.user,
            entity_type="vendor_verify",
            entity_id=prof.user_id,
            readable_ref=prof.user.username,
            old_state="pending",
            new_state="rejected",
            note=prof.verification_note,
        )
        messages.warning(request, _("%(name)s registration rejected.") % {"name": prof.display_name})
    return redirect("core:admin_vendors")


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        log_status_change(
            actor=request.user,
            entity_type="auth",
            entity_id=request.user.id,
            readable_ref=request.user.username,
            old_state="logged_in",
            new_state="logged_out",
            note="User logout",
        )
    logout(request)
    messages.info(request, _("You have been signed out."))
    return redirect("core:landing")


@require_POST
def set_language_view(request):
    """Switch between English ('en') and Tamil ('ta'), persisted via cookie & UserProfile."""
    lang = request.POST.get("language", "en")
    valid_langs = {code for code, _name in settings.LANGUAGES}
    if lang not in valid_langs:
        lang = "en"

    translation.activate(lang)
    if request.user.is_authenticated and hasattr(request.user, "profile"):
        UserProfile.objects.filter(user=request.user).update(preferred_lang=lang)

    next_url = request.POST.get("next") or request.META.get("HTTP_REFERER") or "/"
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        next_url = "/"

    response = redirect(next_url)
    response.set_cookie(
        settings.LANGUAGE_COOKIE_NAME,
        lang,
        max_age=settings.LANGUAGE_COOKIE_AGE,
        samesite=settings.LANGUAGE_COOKIE_SAMESITE,
    )
    return response


@login_required
def dashboard_redirect(request):
    return redirect(role_dashboard_url_name(get_user_role(request.user)))


@role_required(Role.FARMER)
def farmer_home(request):
    from django.db.models import Count, Q, Sum
    from core.cache_utils import get_cached_dashboard_stats
    from payments.models import Invoice, Payment, PaymentStatus

    def _build_stats():
        lst_stats = Listing.objects.filter(farmer=request.user).aggregate(
            listings_count=Count("id"),
            active_listings=Count("id", filter=Q(status="listed")),
        )
        ord_stats = Order.objects.filter(listing__farmer=request.user).aggregate(
            incoming_orders=Count("id"),
            pending_orders=Count("id", filter=Q(status__in=["ordered", "paid"])),
            sales_revenue=Sum("total_price", filter=Q(is_paid=True)),
        )
        inv_count = Invoice.objects.filter(seller=request.user).count()
        manure_count = ManureOrder.objects.filter(farmer_buyer=request.user).count()
        return {
            "listings_count": lst_stats["listings_count"] or 0,
            "active_listings": lst_stats["active_listings"] or 0,
            "incoming_orders": ord_stats["incoming_orders"] or 0,
            "pending_orders": ord_stats["pending_orders"] or 0,
            "sales_revenue": str(ord_stats["sales_revenue"] or 0),
            "invoices_issued": inv_count,
            "manure_orders": manure_count,
        }

    stats = get_cached_dashboard_stats(Role.FARMER, request.user.id, _build_stats)
    recent_listings = (
        Listing.objects.filter(farmer=request.user)
        .select_related("vegetable")
        .defer("uploaded_photo")[:5]
    )
    recent_orders = (
        Order.objects.filter(listing__farmer=request.user)
        .select_related("listing__vegetable", "buyer__profile")
        .defer("listing__uploaded_photo")
        .order_by("-created_at")[:5]
    )
    recent_invoices = Invoice.objects.filter(seller=request.user).select_related("user__profile")[:5]
    return render(
        request,
        "core/dashboards/farmer.html",
        {
            "section": "market",
            "stats": stats,
            "recent_listings": recent_listings,
            "recent_orders": recent_orders,
            "recent_invoices": recent_invoices,
        },
    )


@role_required(Role.BUYER)
def buyer_home(request):
    from django.db.models import Count, Q, Sum
    from core.cache_utils import get_cached_dashboard_stats
    from payments.models import Invoice, Payment, PaymentStatus
    from transport.models import VehicleBooking

    def _build_stats():
        ord_stats = Order.objects.filter(buyer=request.user).aggregate(
            my_orders=Count("id"),
            paid_orders=Count("id", filter=Q(is_paid=True)),
            pending_orders=Count("id", filter=Q(is_paid=False, status__in=["ordered"])),
        )
        pay_stats = Payment.objects.filter(user=request.user).aggregate(
            total_spent=Sum("amount", filter=Q(status=PaymentStatus.SUCCESS)),
            payments_count=Count("id"),
        )
        return {
            "available_listings": Listing.objects.filter(status="listed").count(),
            "my_orders": ord_stats["my_orders"] or 0,
            "paid_orders": ord_stats["paid_orders"] or 0,
            "pending_orders": ord_stats["pending_orders"] or 0,
            "total_spent": str(pay_stats["total_spent"] or 0),
            "payments_count": pay_stats["payments_count"] or 0,
            "invoices_count": Invoice.objects.filter(user=request.user).count(),
            "bookings_count": VehicleBooking.objects.filter(renter=request.user).count(),
        }

    stats = get_cached_dashboard_stats(Role.BUYER, request.user.id, _build_stats)
    recent_orders = (
        Order.objects.filter(buyer=request.user)
        .select_related("listing__vegetable", "listing__farmer__profile")
        .defer("listing__uploaded_photo")
        .order_by("-created_at")[:5]
    )
    recent_payments = Payment.objects.filter(user=request.user).order_by("-created_at")[:5]
    recent_invoices = Invoice.objects.filter(user=request.user).order_by("-created_at")[:5]
    recent_bookings = (
        VehicleBooking.objects.filter(renter=request.user)
        .select_related("vehicle")
        .order_by("-created_at")[:5]
    )
    return render(
        request,
        "core/dashboards/buyer.html",
        {
            "section": "market",
            "stats": stats,
            "recent_orders": recent_orders,
            "recent_payments": recent_payments,
            "recent_invoices": recent_invoices,
            "recent_bookings": recent_bookings,
        },
    )


@role_required(Role.TRANSPORTER)
def transporter_home(request):
    from django.db.models import Count, Q, Sum
    from core.cache_utils import get_cached_dashboard_stats
    from payments.models import Invoice
    from transport.models import VehicleBooking

    def _build_stats():
        veh = Vehicle.objects.filter(transporter=request.user).aggregate(
            vehicles_count=Count("id"),
            available_vehicles=Count("id", filter=Q(is_active=True, is_available=True)),
        )
        bk = VehicleBooking.objects.filter(owner=request.user).aggregate(
            bookings_count=Count("id"),
            earnings=Sum("total_price", filter=Q(is_paid=True)),
        )
        return {
            "vehicles_count": veh["vehicles_count"] or 0,
            "available_vehicles": veh["available_vehicles"] or 0,
            "assigned_trips": Trip.objects.filter(transporter=request.user).count(),
            "bookings_count": bk["bookings_count"] or 0,
            "earnings": str(bk["earnings"] or 0),
            "invoices_count": Invoice.objects.filter(seller=request.user).count(),
        }

    stats = get_cached_dashboard_stats(Role.TRANSPORTER, request.user.id, _build_stats)
    vehicles = Vehicle.objects.filter(transporter=request.user).defer("uploaded_photo")
    recent_trips = Trip.objects.filter(transporter=request.user).select_related("vehicle").order_by("-assigned_at")[:5]
    recent_bookings = (
        VehicleBooking.objects.filter(owner=request.user)
        .select_related("vehicle", "renter__profile")
        .order_by("-created_at")[:5]
    )
    return render(
        request,
        "core/dashboards/transporter.html",
        {
            "section": "transport",
            "stats": stats,
            "vehicles": vehicles,
            "recent_trips": recent_trips,
            "recent_bookings": recent_bookings,
        },
    )


@role_required(Role.WASTE_MANAGER)
def waste_home(request):
    from django.db.models import Count, Q
    from core.cache_utils import get_cached_dashboard_stats

    def _build_stats():
        lot_stats = WasteLot.objects.aggregate(
            unsorted_lots=Count("id", filter=Q(disposition="unsorted")),
            feed_safe_lots=Count("id", filter=Q(disposition="feed_safe")),
            compost_lots=Count("id", filter=Q(disposition="compost_only")),
        )
        return {
            "unsorted_lots": lot_stats["unsorted_lots"] or 0,
            "feed_safe_lots": lot_stats["feed_safe_lots"] or 0,
            "compost_lots": lot_stats["compost_lots"] or 0,
            "pending_requests": FarmRequest.objects.filter(status="requested").count(),
        }

    stats = get_cached_dashboard_stats(Role.WASTE_MANAGER, request.user.id, _build_stats)
    lots = WasteLot.objects.select_related("vegetable").order_by("-created_at")[:5]
    return render(
        request,
        "core/dashboards/waste_manager.html",
        {
            "section": "waste",
            "stats": stats,
            "recent_lots": lots,
        },
    )


@role_required(Role.FARM_OWNER)
def farm_home(request):
    from django.db.models import Sum
    from django.urls import reverse
    from core.cache_utils import get_cached_dashboard_stats
    from waste.models import FARM_TYPE_PRODUCTS, get_foreign_product_codes

    profile = getattr(request.user, "profile", None)
    farm_type = getattr(profile, "farm_animal_type", "") or ""
    farm_type_label = profile.get_farm_animal_type_display() if (profile and farm_type) else _("Farm")
    foreign_codes = get_foreign_product_codes(farm_type)
    product_shortcuts = list(FARM_TYPE_PRODUCTS.get(farm_type, []))

    if farm_type in ("poultry", "goat", "fish", "duck"):
        farm_market_url = f"{reverse('market:meat_animals')}?category={farm_type}"
    elif farm_type == "cattle":
        farm_market_url = f"{reverse('waste:manure_market')}?type={farm_type}"
    else:
        farm_market_url = reverse("waste:manure_market")

    base_products_qs = ManureListing.objects.filter(farm_owner=request.user)
    if foreign_codes:
        base_products_qs = base_products_qs.exclude(manure_type__in=foreign_codes)

    def _build_stats():
        rev_qs = ManureOrder.objects.filter(manure_listing__farm_owner=request.user, is_paid=True)
        if foreign_codes:
            rev_qs = rev_qs.exclude(manure_listing__manure_type__in=foreign_codes)
        manure_rev = rev_qs.aggregate(rev=Sum("total_price"))["rev"] or 0

        feed_qs = WasteLot.objects.filter(disposition="feed_safe", available_qty_kg__gt=0)
        if farm_type:
            feed_qs = feed_qs.filter(suitable_animals__icontains=farm_type)

        return {
            "feed_safe_available": feed_qs.count(),
            "my_requests": FarmRequest.objects.filter(farm_owner=request.user).count(),
            "manure_listings": base_products_qs.count(),
            "manure_revenue": str(manure_rev),
        }

    stats = get_cached_dashboard_stats(Role.FARM_OWNER, f"{request.user.id}_{farm_type or 'all'}", _build_stats)
    my_requests = FarmRequest.objects.filter(farm_owner=request.user).select_related("waste_lot__vegetable")[:5]
    my_products = base_products_qs.defer("uploaded_photo").order_by("-created_at")[:6]
    return render(
        request,
        "core/dashboards/farm_owner.html",
        {
            "section": "market",
            "stats": stats,
            "farm_type": farm_type,
            "farm_type_label": farm_type_label,
            "farm_market_url": farm_market_url,
            "product_shortcuts": product_shortcuts,
            "recent_products": my_products,
            "recent_requests": my_requests,
        },
    )


@role_required(Role.ADMIN)
def admin_home(request):
    from django.db.models import Count, Q, Sum
    from core.cache_utils import get_cached_dashboard_stats
    from payments.models import Invoice, Payment, PaymentStatus
    from transport.models import VehicleBooking

    def _build_stats():
        pay_stats = Payment.objects.aggregate(
            total_payments=Count("id"),
            success_count=Count("id", filter=Q(status=PaymentStatus.SUCCESS)),
            pending_count=Count("id", filter=Q(status=PaymentStatus.PENDING)),
            refunded_count=Count("id", filter=Q(status=PaymentStatus.REFUNDED)),
            revenue=Sum("amount", filter=Q(status=PaymentStatus.SUCCESS)),
        )
        return {
            "users_total": User.objects.count(),
            "unverified_users": UserProfile.objects.filter(is_verified=False).count(),
            "vegetables_count": Vegetable.objects.count(),
            "audit_events": StatusHistory.objects.count(),
            "orders_total": Order.objects.count(),
            "bookings_total": VehicleBooking.objects.count(),
            "invoices_total": Invoice.objects.count(),
            "payments_success": pay_stats["success_count"] or 0,
            "payments_pending": pay_stats["pending_count"] or 0,
            "payments_refunded": pay_stats["refunded_count"] or 0,
            "total_revenue": str(pay_stats["revenue"] or 0),
        }

    stats = get_cached_dashboard_stats(Role.ADMIN, "global", _build_stats)
    recent_transactions = Payment.objects.select_related("user__profile", "invoice").order_by("-created_at")[:8]
    recent_audit = StatusHistory.objects.select_related("actor")[:10]
    return render(
        request,
        "core/dashboards/admin_home.html",
        {
            "section": "admin",
            "stats": stats,
            "recent_transactions": recent_transactions,
            "recent_audit": recent_audit,
        },
    )


@login_required
def notifications_view(request):
    from django.core.paginator import Paginator

    qs = Notification.objects.filter(recipient=request.user).order_by("-created_at")
    if request.method == "POST":
        qs.filter(is_read=False).update(is_read=True)
        messages.success(request, _("All notifications marked as read."))
        return redirect("core:notifications")
    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))
    items = [{"obj": n, "text": render_notification(n)} for n in page_obj.object_list]
    return render(request, "core/notifications.html", {"items": items, "page_obj": page_obj})


@role_required(Role.ADMIN)
def audit_logs_view(request):
    from django.core.paginator import Paginator

    result_filter = request.GET.get("result", "").strip()
    logs = StatusHistory.objects.select_related("actor").order_by("-created_at")
    if result_filter in {"success", "denied", "failed"}:
        logs = logs.filter(result=result_filter)
    page_obj = Paginator(logs, 40).get_page(request.GET.get("page"))
    return render(
        request,
        "core/audit_logs.html",
        {
            "section": "admin",
            "logs": page_obj.object_list,
            "page_obj": page_obj,
            "result_filter": result_filter,
        },
    )


def error_403(request, exception=None):
    return render(request, "errors/403.html", status=403)


def error_404(request, exception=None):
    return render(request, "errors/404.html", status=404)


def error_500(request):
    return render(request, "errors/500.html", status=500)


@login_required
def export_csv_view(request, report_type: str):
    """One-click UTF-8 BOM CSV exports (Excel + Tamil friendly) with strict role authorization."""
    import csv
    from django.http import HttpResponse
    from django.core.exceptions import PermissionDenied
    from waste.models import WasteLot

    role = get_user_role(request.user)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response.write("\ufeff")  # UTF-8 BOM so Microsoft Excel opens Tamil text cleanly
    writer = csv.writer(response)

    if report_type == "farmer_sales":
        if role not in (Role.FARMER, Role.ADMIN):
            raise PermissionDenied(_("You do not have permission to download this report."))
        response["Content-Disposition"] = 'attachment; filename="uzhavan_farmer_sales.csv"'
        qs = Order.objects.select_related("listing__vegetable", "buyer__profile")
        if role != Role.ADMIN:
            qs = qs.filter(listing__farmer=request.user)
        writer.writerow(["Order ID", "Vegetable", "Buyer", "Qty (kg)", "Unit Price (INR)", "Total (INR)", "Status", "Payment", "Date"])
        for o in qs.order_by("-created_at"):
            writer.writerow([
                o.readable_id,
                o.listing.vegetable.name_en,
                o.buyer.profile.display_name,
                f"{o.qty_kg:.2f}",
                f"{o.unit_price:.2f}",
                f"{o.total_price:.2f}",
                o.status,
                o.payment_status,
                o.created_at.strftime("%Y-%m-%d %H:%M"),
            ])
        return response

    if report_type == "waste_lots":
        if role not in (Role.WASTE_MANAGER, Role.ADMIN):
            raise PermissionDenied(_("You do not have permission to download this report."))
        response["Content-Disposition"] = 'attachment; filename="uzhavan_green_wastage.csv"'
        writer.writerow(["Lot ID", "Vegetable", "Location", "Total (kg)", "Available (kg)", "Disposition", "Suitable Animals", "Status", "Date"])
        for w in WasteLot.objects.select_related("vegetable").order_by("-created_at"):
            writer.writerow([
                w.readable_id,
                w.vegetable.name_en,
                w.village_area,
                f"{w.qty_kg:.2f}",
                f"{w.available_qty_kg:.2f}",
                w.disposition,
                w.suitable_animals,
                w.status,
                w.created_at.strftime("%Y-%m-%d %H:%M"),
            ])
        return response

    if report_type == "admin_revenue":
        if role != Role.ADMIN:
            raise PermissionDenied(_("You do not have permission to download this report."))
        from payments.models import Payment

        response["Content-Disposition"] = 'attachment; filename="uzhavan_admin_revenue.csv"'
        writer.writerow(["Payment ID", "User", "Type", "Order Ref", "Amount (INR)", "Method", "Status", "Date"])
        for p in Payment.objects.select_related("user").order_by("-created_at"):
            writer.writerow([
                p.readable_id,
                p.user.username,
                p.transaction_type,
                p.order_ref,
                f"{p.amount:.2f}",
                p.method,
                p.status,
                p.created_at.strftime("%Y-%m-%d %H:%M"),
            ])
        return response

    return HttpResponse("Unknown report type", status=404)
