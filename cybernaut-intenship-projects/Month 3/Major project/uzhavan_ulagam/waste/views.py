"""Waste Store, Feed Requests, Manure Market & Daily Cron views."""
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from core.models import AuditResult, Role
from core.permissions import ensure_owner_or_admin, get_user_role, role_required
from core.services import log_status_change
from waste.forms import FarmRequestForm, ManureListingForm, ManureOrderForm, WasteSortForm
from waste.models import (
    FarmRequest,
    FarmRequestStatus,
    ManureListing,
    ManureOrder,
    OrderStatus,
    WasteDisposition,
    WasteLot,
)
from waste.services import (
    expire_overdue_listings,
    place_manure_order,
    request_waste_feed,
    sort_waste_lot,
    transition_farm_request,
    transition_manure_order,
)


def waste_store_view(request):
    """Open Waste Store view: EVERYONE can browse waste lots and request feed-safe stock."""
    expire_overdue_listings()

    disposition = request.GET.get("disposition", "").strip()
    animal = request.GET.get("animal", "").strip()

    lots = WasteLot.objects.select_related("vegetable", "listing").order_by("-created_at")
    if disposition in (WasteDisposition.UNSORTED, WasteDisposition.FEED_SAFE, WasteDisposition.COMPOST_ONLY):
        lots = lots.filter(disposition=disposition)
    if animal in ("poultry", "goat", "cattle", "duck", "fish"):
        lots = lots.filter(suitable_animals__icontains=animal)

    stats = WasteLot.objects.aggregate(
        total=Count("id"),
        unsorted=Count("id", filter=Q(disposition=WasteDisposition.UNSORTED)),
        feed_safe=Count("id", filter=Q(disposition=WasteDisposition.FEED_SAFE, available_qty_kg__gt=0)),
        compost=Count("id", filter=Q(disposition=WasteDisposition.COMPOST_ONLY)),
    )
    page_obj = Paginator(lots, 12).get_page(request.GET.get("page"))
    return render(
        request,
        "waste/store.html",
        {
            "section": "waste",
            "lots": page_obj.object_list,
            "page_obj": page_obj,
            "stats": stats,
            "disposition_filter": disposition,
            "animal_filter": animal,
        },
    )


def waste_lot_detail_view(request, pk: int):
    """View a waste lot, sort (Waste Manager/Admin), or request feed (any logged-in user if Feed-safe)."""
    lot = get_object_or_404(WasteLot.objects.select_related("vegetable", "listing", "sorted_by"), pk=pk)
    role = get_user_role(request.user) if request.user.is_authenticated else None
    is_manager = role in (Role.WASTE_MANAGER, Role.ADMIN)
    can_request = (
        request.user.is_authenticated
        and lot.disposition == WasteDisposition.FEED_SAFE
        and lot.status != "composted"
        and lot.available_qty_kg > Decimal("0.00")
    )

    default_area = ""
    if request.user.is_authenticated and hasattr(request.user, "profile"):
        default_area = request.user.profile.village_area

    sort_form = WasteSortForm(
        initial={
            "disposition": lot.disposition if lot.disposition != WasteDisposition.UNSORTED else WasteDisposition.FEED_SAFE,
            "suitable_animals": lot.suitable_animals_list(),
            "note": lot.notes,
        }
    )
    req_form = FarmRequestForm(initial={"drop_area": default_area})

    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect(f"/login/?next={request.path}")
        form_kind = request.POST.get("form_kind", "request")
        if form_kind == "sort":
            sort_form = WasteSortForm(request.POST)
            if sort_form.is_valid():
                try:
                    sort_waste_lot(
                        lot_id=lot.pk,
                        actor=request.user,
                        disposition=sort_form.cleaned_data["disposition"],
                        suitable_animals=sort_form.cleaned_data["suitable_animals"],
                        mark_composted=sort_form.cleaned_data["mark_composted"],
                        note=sort_form.cleaned_data["note"],
                    )
                    messages.success(request, _("Wastage lot sorted successfully."))
                    return redirect("waste:lot_detail", pk=lot.pk)
                except (ValidationError, PermissionDenied) as exc:
                    messages.error(request, exc.messages[0] if hasattr(exc, "messages") else str(exc))
        else:
            req_form = FarmRequestForm(request.POST)
            if req_form.is_valid():
                try:
                    fr, created = request_waste_feed(
                        lot_id=lot.pk,
                        requester=request.user,
                        qty_kg=req_form.cleaned_data["qty_kg"],
                        drop_area=req_form.cleaned_data["drop_area"],
                        note=req_form.cleaned_data["note"],
                        idempotency_key=req_form.cleaned_data["idempotency_key"],
                    )
                    msg = _("Feed request %(ref)s submitted!") if created else _("Feed request %(ref)s was already submitted.")
                    messages.success(request, msg % {"ref": fr.readable_id})
                    return redirect("waste:requests_list")
                except (ValidationError, PermissionDenied) as exc:
                    messages.error(request, exc.messages[0] if hasattr(exc, "messages") else str(exc))

    return render(
        request,
        "waste/lot_detail.html",
        {
            "section": "waste",
            "lot": lot,
            "is_manager": is_manager,
            "can_request": can_request,
            "sort_form": sort_form,
            "req_form": req_form,
        },
    )


@login_required
def feed_requests_list_view(request):
    """Shows user's own waste feed requests; Waste Managers & Admins also see all incoming requests."""
    role = get_user_role(request.user)
    is_manager = role in (Role.WASTE_MANAGER, Role.ADMIN)
    my_requests = FarmRequest.objects.filter(farm_owner=request.user).select_related("waste_lot", "waste_lot__vegetable")
    all_requests = (
        FarmRequest.objects.select_related("waste_lot", "waste_lot__vegetable", "farm_owner")
        if is_manager
        else FarmRequest.objects.none()
    )
    return render(
        request,
        "waste/requests_list.html",
        {
            "section": "waste",
            "my_requests": my_requests,
            "all_requests": all_requests,
            "is_manager": is_manager,
        },
    )


@login_required
@require_POST
def feed_request_action_view(request, pk: int):
    new_status = request.POST.get("action", "").strip()
    try:
        fr = transition_farm_request(req_id=pk, actor=request.user, new_status=new_status)
        messages.success(
            request,
            _("Feed request %(ref)s updated to %(status)s.")
            % {"ref": fr.readable_id, "status": fr.get_status_display()},
        )
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, exc.messages[0] if hasattr(exc, "messages") else str(exc))
    return redirect("waste:requests_list")


def manure_market_view(request):
    """Open Organic Manure Market: shows ONLY animal manures & compost (strictly excludes meat/eggs/live animals).
    For logged-in Animal Farm Owners, strictly scopes to their registered farm type's manure products.
    """
    from waste.models import MANURE_PRODUCT_TYPES, get_allowed_product_codes

    role = get_user_role(request.user) if request.user.is_authenticated else None
    profile = getattr(request.user, "profile", None) if request.user.is_authenticated else None
    owner_farm_type = getattr(profile, "farm_animal_type", "") if (role == Role.FARM_OWNER and profile) else ""
    owner_farm_label = profile.get_farm_animal_type_display() if (owner_farm_type and profile) else ""

    all_manure_chips = [
        ("cattle", _("Cow / Cattle Manure")),
        ("poultry", _("Chicken Wastage / Manure")),
        ("goat", _("Goat Wastage / Manure")),
        ("duck", _("Duck Manure")),
        ("vermicompost", _("Vermicompost")),
    ]

    manure_type = request.GET.get("type", "").strip()
    listings = (
        ManureListing.objects.filter(
            is_active=True,
            available_qty_kg__gt=Decimal("0.00"),
            manure_type__in=MANURE_PRODUCT_TYPES,
        )
        .select_related("farm_owner", "farm_owner__profile")
        .order_by("-created_at")
    )

    if owner_farm_type:
        allowed_codes = [c for c in get_allowed_product_codes(owner_farm_type) if c in MANURE_PRODUCT_TYPES]
        listings = listings.filter(manure_type__in=allowed_codes)
        manure_chips = [c for c in all_manure_chips if c[0] in allowed_codes]
        if manure_type and manure_type not in allowed_codes:
            manure_type = ""
    else:
        manure_chips = all_manure_chips

    if manure_type in MANURE_PRODUCT_TYPES:
        listings = listings.filter(manure_type=manure_type)

    return render(
        request,
        "waste/manure_market.html",
        {
            "section": "farm",
            "listings": listings,
            "manure_type": manure_type,
            "owner_farm_type": owner_farm_type,
            "owner_farm_label": owner_farm_label,
            "manure_chips": manure_chips,
        },
    )


@role_required(Role.FARM_OWNER)
def manure_create_view(request):
    """Farm Owner publishes ONLY products belonging to their registered farm type."""
    from waste.models import DEFAULT_PRODUCT_UNIT, FARM_TYPE_PRODUCTS, ManureType, get_allowed_product_codes

    profile = getattr(request.user, "profile", None)
    farm_animal_type = getattr(profile, "farm_animal_type", "") or ""
    farm_type_label = profile.get_farm_animal_type_display() if (profile and farm_animal_type) else _("Farm")
    allowed_codes = get_allowed_product_codes(farm_animal_type)
    allowed_product_labels = [str(lbl) for _, lbl in FARM_TYPE_PRODUCTS.get(farm_animal_type, [])]

    preselect_type = request.GET.get("type", "").strip()
    if preselect_type not in dict(ManureType.choices):
        preselect_type = ""
    elif allowed_codes and preselect_type not in allowed_codes:
        preselect_type = ""

    if request.method == "POST":
        form = ManureListingForm(request.POST, request.FILES, farm_animal_type=farm_animal_type)
        if form.is_valid():
            ml = form.save(commit=False)
            ml.farm_owner = request.user
            ml.available_qty_kg = ml.initial_qty_kg
            ml.reserved_qty_kg = Decimal("0.00")
            ml.is_active = True
            encoded_photo = form.cleaned_data.get("encoded_photo", "")
            if encoded_photo:
                ml.uploaded_photo = encoded_photo
            ml.save()
            log_status_change(
                actor=request.user,
                entity_type="manure_listing",
                entity_id=ml.id,
                readable_ref=ml.readable_id,
                old_state="",
                new_state="listed",
                result=AuditResult.SUCCESS,
                note=f"Listed {ml.initial_qty_kg} {ml.unit} {ml.manure_type}",
            )
            messages.success(request, _("Product listing %(ref)s published!") % {"ref": ml.readable_id})
            return redirect("core:farm_home")
    else:
        default_area = profile.village_area if profile else ""
        initial = {"village_area": default_area}
        if preselect_type:
            initial["manure_type"] = preselect_type
            initial["unit"] = DEFAULT_PRODUCT_UNIT.get(preselect_type, "kg")
        form = ManureListingForm(initial=initial, farm_animal_type=farm_animal_type)

    return render(
        request,
        "waste/manure_form.html",
        {
            "section": "farm",
            "form": form,
            "farm_animal_type": farm_animal_type,
            "farm_type_label": farm_type_label,
            "allowed_product_labels": allowed_product_labels,
        },
    )


def manure_detail_view(request, pk: int):
    """Order natural manure (any logged-in user except listing owner)."""
    ml = get_object_or_404(ManureListing.objects.select_related("farm_owner", "farm_owner__profile"), pk=pk)
    is_owner = request.user.is_authenticated and request.user.id == ml.farm_owner_id
    can_order = request.user.is_authenticated and not is_owner and ml.is_active and ml.available_qty_kg > 0

    default_area = ""
    if request.user.is_authenticated and hasattr(request.user, "profile"):
        default_area = request.user.profile.village_area
    form = ManureOrderForm(initial={"drop_area": default_area})

    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect(f"/login/?next={request.path}")
        form = ManureOrderForm(request.POST)
        if form.is_valid():
            try:
                order, created = place_manure_order(
                    manure_listing_id=ml.pk,
                    buyer=request.user,
                    qty_kg=form.cleaned_data["qty_kg"],
                    drop_area=form.cleaned_data["drop_area"],
                    note=form.cleaned_data["note"],
                    idempotency_key=form.cleaned_data["idempotency_key"],
                )
                if created:
                    messages.success(
                        request,
                        _("Manure order %(ref)s created! Complete payment to confirm and get your invoice.")
                        % {"ref": order.readable_id},
                    )
                    return redirect("payments:checkout", tx_type="manure_order", object_id=order.pk)
                messages.info(
                    request,
                    _("Manure order %(ref)s was already submitted.") % {"ref": order.readable_id},
                )
                return redirect("waste:manure_orders")
            except (ValidationError, PermissionDenied) as exc:
                messages.error(request, exc.messages[0] if hasattr(exc, "messages") else str(exc))

    return render(
        request,
        "waste/manure_detail.html",
        {
            "section": "farm",
            "listing": ml,
            "is_owner": is_owner,
            "can_order": can_order,
            "form": form,
        },
    )


@login_required
def manure_orders_view(request):
    """Show manure orders placed by current user + incoming orders with payment & invoice links."""
    from django.contrib.contenttypes.models import ContentType
    from payments.models import Invoice

    role = get_user_role(request.user)
    my_orders_qs = (
        ManureOrder.objects.filter(farmer_buyer=request.user)
        .select_related("manure_listing", "manure_listing__farm_owner__profile")
        .defer("manure_listing__uploaded_photo")
        .order_by("-created_at")
    )
    incoming_qs = ManureOrder.objects.none()
    if role == Role.FARM_OWNER:
        from waste.models import get_foreign_product_codes

        owner_farm_type = getattr(getattr(request.user, "profile", None), "farm_animal_type", "") or ""
        foreign_codes = get_foreign_product_codes(owner_farm_type)
        incoming_qs = (
            ManureOrder.objects.filter(manure_listing__farm_owner=request.user)
            .select_related("manure_listing", "farmer_buyer__profile")
            .defer("manure_listing__uploaded_photo")
            .order_by("-created_at")
        )
        if foreign_codes:
            incoming_qs = incoming_qs.exclude(manure_listing__manure_type__in=foreign_codes)
    elif role == Role.ADMIN:
        incoming_qs = (
            ManureOrder.objects.all()
            .select_related("manure_listing", "farmer_buyer__profile")
            .defer("manure_listing__uploaded_photo")
            .order_by("-created_at")
        )

    my_page = Paginator(my_orders_qs, 10).get_page(request.GET.get("page"))
    incoming_page = Paginator(incoming_qs, 10).get_page(request.GET.get("in_page"))

    # Batch-fetch invoices in ONE query (no N+1)
    ct = ContentType.objects.get_for_model(ManureOrder)
    order_ids = [o.pk for o in my_page.object_list] + [o.pk for o in incoming_page.object_list]
    inv_map = {
        inv.object_id: inv
        for inv in Invoice.objects.filter(content_type=ct, object_id__in=order_ids)
    } if order_ids else {}
    for o in my_page.object_list:
        o.invoice_obj = inv_map.get(o.pk)
    for o in incoming_page.object_list:
        o.invoice_obj = inv_map.get(o.pk)

    return render(
        request,
        "waste/manure_orders.html",
        {
            "section": "farm",
            "my_orders": my_page.object_list,
            "my_page": my_page,
            "incoming": incoming_page.object_list,
            "incoming_page": incoming_page,
            "show_incoming": role in (Role.FARM_OWNER, Role.ADMIN),
        },
    )


@login_required
@require_POST
def manure_order_action_view(request, pk: int):
    new_status = request.POST.get("action", "").strip()
    try:
        order = transition_manure_order(order_id=pk, actor=request.user, new_status=new_status)
        messages.success(
            request,
            _("Manure order %(ref)s updated to %(status)s.")
            % {"ref": order.readable_id, "status": order.get_status_display()},
        )
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, exc.messages[0] if hasattr(exc, "messages") else str(exc))
    return redirect("waste:manure_orders")


@require_GET
def cron_expire_view(request):
    """Daily Vercel Cron endpoint (secured with Authorization: Bearer <CRON_SECRET>)."""
    expected = settings.CRON_SECRET
    auth_header = request.headers.get("Authorization", "")
    if expected and auth_header != f"Bearer {expected}":
        return JsonResponse({"error": "Unauthorized"}, status=401)
    moved = expire_overdue_listings()
    return JsonResponse({"ok": True, "moved_waste_lots": moved})
