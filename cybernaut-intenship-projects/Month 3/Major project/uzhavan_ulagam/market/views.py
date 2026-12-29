"""Market views: browse/filter for everyone, listing CRUD for Farmers, booking & order management."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.models import AuditResult, Role, Vegetable
from core.permissions import ensure_owner_or_admin, get_user_role, role_required
from core.services import log_status_change
from market.forms import ListingForm, OrderBookingForm
from market.models import Listing, ListingStatus, Order, OrderStatus, QualityGrade
from market.services import place_order, sync_listing_status, transition_order


def market_browse_view(request):
    """Open vegetable market catalog: anyone can browse and book. Runs idempotent expiry check."""
    from waste.services import expire_overdue_listings

    expire_overdue_listings()

    veg_code = request.GET.get("veg", "").strip()
    grade = request.GET.get("grade", "").strip().upper()
    area = request.GET.get("area", "").strip()
    max_price = request.GET.get("max_price", "").strip()
    sort_by = request.GET.get("sort", "newest").strip()

    now = timezone.now()
    listings = (
        Listing.objects.filter(
            status=ListingStatus.LISTED,
            available_qty_kg__gt=Decimal("0.00"),
            expires_at__gt=now,
        )
        .select_related("vegetable", "farmer", "farmer__profile")
    )

    if veg_code:
        listings = listings.filter(vegetable__code=veg_code)
    if grade in (QualityGrade.A, QualityGrade.B, QualityGrade.C):
        listings = listings.filter(grade=grade)
    if area:
        listings = listings.filter(
            Q(village_area__icontains=area)
            | Q(farmer__first_name__icontains=area)
            | Q(vegetable__name_en__icontains=area)
            | Q(vegetable__name_ta__icontains=area)
        )
    if max_price:
        try:
            mp = Decimal(max_price)
            if mp > 0:
                listings = listings.filter(price_per_kg__lte=mp)
        except InvalidOperation:
            pass

    if sort_by == "price_asc":
        listings = listings.order_by("price_per_kg")
    elif sort_by == "price_desc":
        listings = listings.order_by("-price_per_kg")
    elif sort_by == "expiring":
        listings = listings.order_by("expires_at")
    else:
        listings = listings.order_by("-created_at")

    page_obj = Paginator(listings, 12).get_page(request.GET.get("page"))

    return render(
        request,
        "market/browse.html",
        {
            "section": "market",
            "listings": page_obj.object_list,
            "page_obj": page_obj,
            "vegetables": Vegetable.objects.filter(is_active=True),
            "grades": QualityGrade.choices,
            "filters": {
                "veg": veg_code,
                "grade": grade,
                "area": area,
                "max_price": max_price,
                "sort": sort_by,
            },
        },
    )


def meat_animals_showcase_view(request):
    """Dedicated Meat, Eggs & Live Animals showcase (strictly EXCLUDES manure/waste products)."""
    from waste.models import MEAT_ANIMAL_PRODUCT_TYPES, ManureListing, ManureType, ProductCategory

    role = get_user_role(request.user) if request.user.is_authenticated else None
    profile = getattr(request.user, "profile", None) if request.user.is_authenticated else None
    owner_farm_type = getattr(profile, "farm_animal_type", "") if (role == Role.FARM_OWNER and profile) else ""
    owner_farm_label = profile.get_farm_animal_type_display() if (owner_farm_type and profile) else ""

    all_meat_categories = [
        (ProductCategory.POULTRY, _("Chicken (Poultry) Farm")),
        (ProductCategory.GOAT, _("Goat Farm")),
        (ProductCategory.FISH, _("Fish Farm")),
        (ProductCategory.DUCK, _("Duck Farm")),
    ]
    all_meat_types = [
        (ManureType.EGGS, _("Eggs")),
        (ManureType.LIVE_CHICKEN, _("Live Chicken")),
        (ManureType.CHICKEN_MEAT, _("Chicken Meat")),
        (ManureType.LIVE_GOAT, _("Live Goats")),
        (ManureType.MUTTON_MEAT, _("Mutton Meat")),
        (ManureType.FISH_MEAT, _("Fish Meat")),
        (ManureType.LIVE_FISH, _("Live Fish")),
        (ManureType.DUCK_EGGS, _("Duck Eggs")),
        (ManureType.LIVE_DUCK, _("Live Duck")),
        (ManureType.DUCK_MEAT, _("Duck Meat")),
    ]
    types_by_cat = {
        ProductCategory.POULTRY: {ManureType.EGGS, ManureType.LIVE_CHICKEN, ManureType.CHICKEN_MEAT},
        ProductCategory.GOAT: {ManureType.LIVE_GOAT, ManureType.MUTTON_MEAT},
        ProductCategory.FISH: {ManureType.FISH_MEAT, ManureType.LIVE_FISH},
        ProductCategory.DUCK: {ManureType.DUCK_EGGS, ManureType.LIVE_DUCK, ManureType.DUCK_MEAT},
    }

    category = request.GET.get("category", "").strip()
    product_type = request.GET.get("type", "").strip()
    q = request.GET.get("q", "").strip()
    sort_by = request.GET.get("sort", "newest").strip()

    qs = (
        ManureListing.objects.filter(
            is_active=True,
            available_qty_kg__gt=Decimal("0.00"),
            manure_type__in=MEAT_ANIMAL_PRODUCT_TYPES,
        )
        .select_related("farm_owner", "farm_owner__profile")
    )

    if owner_farm_type:
        # Strict isolation for Animal Farm Owners: show ONLY their registered farm type's products
        if owner_farm_type in types_by_cat:
            allowed_types = types_by_cat[owner_farm_type]
            if owner_farm_type == ProductCategory.DUCK:
                qs = qs.filter(manure_type__in=allowed_types, farm_owner__profile__farm_animal_type=ProductCategory.DUCK)
            else:
                qs = qs.filter(category=owner_farm_type)
            meat_categories = [c for c in all_meat_categories if c[0] == owner_farm_type]
            meat_types = [t for t in all_meat_types if t[0] in allowed_types]
            category = owner_farm_type
            if product_type and product_type not in allowed_types:
                product_type = ""
        else:
            # e.g., Cow (Cattle) owners only have manure, not meat/live animals
            qs = qs.none()
            meat_categories = []
            meat_types = []
            category = ""
            product_type = ""
    else:
        meat_categories = all_meat_categories
        meat_types = all_meat_types
        if category == ProductCategory.DUCK:
            qs = qs.filter(farm_owner__profile__farm_animal_type=ProductCategory.DUCK)
        elif category in (ProductCategory.POULTRY, ProductCategory.GOAT, ProductCategory.FISH):
            qs = qs.filter(category=category)

    if product_type in MEAT_ANIMAL_PRODUCT_TYPES:
        qs = qs.filter(manure_type=product_type)
    if q:
        qs = qs.filter(
            Q(village_area__icontains=q)
            | Q(farm_owner__first_name__icontains=q)
            | Q(notes__icontains=q)
        )

    if sort_by == "price_asc":
        qs = qs.order_by("price_per_kg")
    elif sort_by == "price_desc":
        qs = qs.order_by("-price_per_kg")
    else:
        qs = qs.order_by("-created_at")

    page_obj = Paginator(qs, 12).get_page(request.GET.get("page"))

    return render(
        request,
        "market/meat_animals.html",
        {
            "section": "market",
            "products": page_obj.object_list,
            "page_obj": page_obj,
            "category": category,
            "product_type": product_type,
            "q": q,
            "sort_by": sort_by,
            "owner_farm_type": owner_farm_type,
            "owner_farm_label": owner_farm_label,
            "meat_categories": meat_categories,
            "meat_types": meat_types,
        },
    )


def listing_detail_view(request, pk: int):
    """Detail page with photo, grade, farmer-set price, live countdown, and booking form."""
    listing = get_object_or_404(
        Listing.objects.select_related("vegetable", "farmer", "farmer__profile"),
        pk=pk,
    )
    is_owner = request.user.is_authenticated and request.user.id == listing.farmer_id
    can_book = (
        request.user.is_authenticated
        and not is_owner
        and listing.status == ListingStatus.LISTED
        and listing.available_qty_kg > Decimal("0.00")
        and not listing.is_expired
    )

    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect(f"/login/?next={request.path}")
        form = OrderBookingForm(request.POST)
        if form.is_valid():
            try:
                order, created = place_order(
                    listing_id=listing.pk,
                    buyer=request.user,
                    qty_kg=form.cleaned_data["qty_kg"],
                    drop_area=form.cleaned_data["drop_area"],
                    note=form.cleaned_data["note"],
                    idempotency_key=form.cleaned_data["idempotency_key"],
                )
                if created:
                    messages.success(
                        request,
                        _("Order %(ref)s created! Complete payment to confirm and generate your invoice.")
                        % {"ref": order.readable_id},
                    )
                    return redirect("payments:checkout", tx_type="veg_order", object_id=order.pk)
                else:
                    messages.info(
                        request,
                        _("Order %(ref)s was already submitted.") % {"ref": order.readable_id},
                    )
                    return redirect("market:order_detail", pk=order.pk)
            except (ValidationError, PermissionDenied) as exc:
                msg = exc.messages[0] if hasattr(exc, "messages") else str(exc)
                messages.error(request, msg)
    else:
        default_area = ""
        if request.user.is_authenticated and hasattr(request.user, "profile"):
            default_area = request.user.profile.village_area
        form = OrderBookingForm(initial={"drop_area": default_area})

    return render(
        request,
        "market/listing_detail.html",
        {
            "section": "market",
            "listing": listing,
            "is_owner": is_owner,
            "can_book": can_book,
            "form": form,
        },
    )


@role_required(Role.FARMER)
def my_listings_view(request):
    """Farmer manages own vegetable listings (Admin sees all)."""
    role = get_user_role(request.user)
    if role == Role.ADMIN:
        listings = Listing.objects.select_related("vegetable", "farmer")
    else:
        listings = Listing.objects.filter(farmer=request.user).select_related("vegetable")
    return render(
        request,
        "market/my_listings.html",
        {
            "section": "market",
            "listings": listings,
        },
    )


@role_required(Role.FARMER)
def listing_create_view(request):
    """Create a new vegetable listing with farmer's own price per kg and optional photo upload."""
    if request.method == "POST":
        form = ListingForm(request.POST, request.FILES)
        if form.is_valid():
            listing = form.save(commit=False)
            listing.vegetable = form.cleaned_vegetable
            listing.farmer = request.user
            listing.available_qty_kg = listing.initial_qty_kg
            listing.reserved_qty_kg = Decimal("0.00")
            listing.expires_at = timezone.now() + timedelta(hours=listing.vegetable.shelf_life_hours)
            listing.status = ListingStatus.LISTED
            encoded_photo = form.cleaned_data.get("encoded_photo", "")
            if encoded_photo:
                listing.uploaded_photo = encoded_photo
            listing.save()
            log_status_change(
                actor=request.user,
                entity_type="listing",
                entity_id=listing.id,
                readable_ref=listing.readable_id,
                old_state="",
                new_state=ListingStatus.LISTED,
                result=AuditResult.SUCCESS,
                note=f"Listed {listing.initial_qty_kg} kg {listing.vegetable.code} @ ₹{listing.price_per_kg}",
            )
            messages.success(
                request,
                _("Listing %(ref)s created!") % {"ref": listing.readable_id},
            )
            return redirect("market:my_listings")
    else:
        default_area = request.user.profile.village_area if hasattr(request.user, "profile") else ""
        form = ListingForm(initial={"village_area": default_area})

    return render(
        request,
        "market/listing_form.html",
        {
            "section": "market",
            "form": form,
            "is_edit": False,
        },
    )


@role_required(Role.FARMER)
def listing_edit_view(request, pk: int):
    """Edit own vegetable listing (object-level check enforced)."""
    listing = get_object_or_404(Listing.objects.select_related("vegetable"), pk=pk)
    ensure_owner_or_admin(request.user, listing.farmer_id, "listing", listing.readable_id)

    if request.method == "POST":
        old_avail = listing.available_qty_kg
        form = ListingForm(request.POST, request.FILES, instance=listing)
        if form.is_valid():
            updated = form.save(commit=False)
            updated.vegetable = form.cleaned_vegetable
            updated.available_qty_kg = max(
                Decimal("0.00"),
                updated.initial_qty_kg - updated.reserved_qty_kg,
            )
            encoded_photo = form.cleaned_data.get("encoded_photo", "")
            if encoded_photo:
                updated.uploaded_photo = encoded_photo
            sync_listing_status(updated)
            updated.save()
            log_status_change(
                actor=request.user,
                entity_type="listing",
                entity_id=updated.id,
                readable_ref=updated.readable_id,
                old_state=f"avail:{old_avail}",
                new_state=f"avail:{updated.available_qty_kg}",
                result=AuditResult.SUCCESS,
                note="Listing updated",
            )
            messages.success(request, _("Listing updated."))
            return redirect("market:my_listings")
    else:
        form = ListingForm(instance=listing)

    return render(
        request,
        "market/listing_form.html",
        {
            "section": "market",
            "form": form,
            "listing": listing,
            "is_edit": True,
        },
    )


@role_required(Role.FARMER)
@require_POST
def listing_delete_view(request, pk: int):
    """Delete own listing only if no orders reference it."""
    listing = get_object_or_404(Listing, pk=pk)
    ensure_owner_or_admin(request.user, listing.farmer_id, "listing", listing.readable_id)

    if listing.orders.exists() or listing.waste_lots.exists():
        messages.error(request, _("Cannot delete a listing that already has orders or wastage records."))
        return redirect("market:my_listings")

    ref = listing.readable_id
    listing.delete()
    log_status_change(
        actor=request.user,
        entity_type="listing",
        entity_id=pk,
        readable_ref=ref,
        old_state=ListingStatus.LISTED,
        new_state="deleted",
        result=AuditResult.SUCCESS,
        note="Listing deleted by owner",
    )
    messages.success(request, _("Listing removed."))
    return redirect("market:my_listings")


@login_required
def orders_list_view(request):
    """Order management with status filter, search, date range, pagination, and invoice/payment links."""
    role = get_user_role(request.user)
    status_filter = request.GET.get("status", "").strip()
    q = request.GET.get("q", "").strip()
    date_from = request.GET.get("date_from", "").strip()
    date_to = request.GET.get("date_to", "").strip()

    def _apply_filters(qs):
        if status_filter == "pending":
            qs = qs.filter(status__in=[OrderStatus.ORDERED])
        elif status_filter == "shipped":
            qs = qs.filter(status__in=[OrderStatus.PICKED_UP, OrderStatus.IN_TRANSIT])
        elif status_filter in dict(OrderStatus.choices):
            qs = qs.filter(status=status_filter)
        if q:
            qs = qs.filter(
                Q(readable_id__icontains=q)
                | Q(buyer__username__icontains=q)
                | Q(buyer__first_name__icontains=q)
                | Q(listing__farmer__username__icontains=q)
                | Q(listing__vegetable__name_en__icontains=q)
            )
        if date_from:
            qs = qs.filter(created_at__date__gte=date_from)
        if date_to:
            qs = qs.filter(created_at__date__lte=date_to)
        return qs

    my_bookings_qs = _apply_filters(
        Order.objects.filter(buyer=request.user)
        .select_related("listing", "listing__vegetable", "listing__farmer__profile")
        .defer("listing__uploaded_photo")
        .prefetch_related("invoices", "payments")
        .order_by("-created_at")
    )
    my_page = Paginator(my_bookings_qs, 10).get_page(request.GET.get("page"))

    incoming_qs = Order.objects.none()
    if role == Role.FARMER:
        incoming_qs = _apply_filters(
            Order.objects.filter(listing__farmer=request.user)
            .select_related("listing", "listing__vegetable", "buyer__profile")
            .defer("listing__uploaded_photo")
            .prefetch_related("invoices", "payments")
            .order_by("-created_at")
        )
    elif role == Role.ADMIN:
        incoming_qs = _apply_filters(
            Order.objects.all()
            .select_related("listing", "listing__vegetable", "buyer__profile", "listing__farmer__profile")
            .defer("listing__uploaded_photo")
            .prefetch_related("invoices", "payments")
            .order_by("-created_at")
        )
    incoming_page = Paginator(incoming_qs, 10).get_page(request.GET.get("in_page"))

    return render(
        request,
        "market/orders_list.html",
        {
            "section": "admin" if role == Role.ADMIN else "market",
            "my_bookings": my_page.object_list,
            "my_page": my_page,
            "incoming_orders": incoming_page.object_list,
            "incoming_page": incoming_page,
            "show_incoming": role in (Role.FARMER, Role.ADMIN),
            "filters": {
                "status": status_filter,
                "q": q,
                "date_from": date_from,
                "date_to": date_to,
            },
            "status_choices": [
                ("", _("All")),
                ("pending", _("Pending")),
                ("paid", _("Paid")),
                ("accepted", _("Accepted")),
                ("shipped", _("Shipped / In transit")),
                ("delivered", _("Delivered")),
                ("cancelled", _("Cancelled")),
                ("refunded", _("Refunded")),
            ],
        },
    )


@login_required
def order_detail_view(request, pk: int):
    """Strict privacy: only buyer, listing farmer, or admin can view an order."""
    order = get_object_or_404(
        Order.objects.select_related(
            "listing", "listing__vegetable", "listing__farmer__profile", "buyer__profile"
        ).defer("listing__uploaded_photo"),
        pk=pk,
    )
    role = get_user_role(request.user)
    is_buyer = request.user.id == order.buyer_id
    is_farmer = request.user.id == order.listing.farmer_id
    if not (is_buyer or is_farmer or role == Role.ADMIN):
        log_status_change(
            actor=request.user,
            entity_type="order",
            entity_id=order.id,
            readable_ref=order.readable_id,
            result=AuditResult.DENIED,
            note="Unauthorized order detail access",
        )
        raise PermissionDenied(_("You do not have permission to view this order."))

    can_accept_reject = (is_farmer or role == Role.ADMIN) and order.status in (
        OrderStatus.ORDERED,
        OrderStatus.PAID,
    )
    can_cancel = (is_buyer or role == Role.ADMIN) and order.status in (
        OrderStatus.ORDERED,
        OrderStatus.PAID,
        OrderStatus.ACCEPTED,
    )
    latest_payment = order.payments.order_by("-created_at").first()
    invoice = order.invoices.order_by("-created_at").first()
    can_pay = (is_buyer or role == Role.ADMIN) and not order.is_paid and order.status not in (
        OrderStatus.REJECTED,
        OrderStatus.CANCELLED,
        OrderStatus.REFUNDED,
    )
    can_refund = (is_farmer or role == Role.ADMIN) and latest_payment and latest_payment.status == "success"
    from core.models import Review

    existing_review = Review.objects.filter(order=order, reviewer=order.buyer).first()
    can_review = is_buyer and order.status == OrderStatus.DELIVERED and not existing_review

    return render(
        request,
        "market/order_detail.html",
        {
            "section": "market",
            "order": order,
            "is_buyer": is_buyer,
            "is_farmer": is_farmer,
            "can_accept_reject": can_accept_reject,
            "can_cancel": can_cancel,
            "can_pay": can_pay,
            "can_refund": can_refund,
            "can_review": can_review,
            "existing_review": existing_review,
            "latest_payment": latest_payment,
            "invoice": invoice,
        },
    )


@login_required
@require_POST
def order_action_view(request, pk: int):
    """POST handler for Accept / Reject / Cancel actions with strict server validation."""
    new_status = request.POST.get("action", "").strip()
    try:
        order = transition_order(order_id=pk, actor=request.user, new_status=new_status)
        messages.success(
            request,
            _("Order %(ref)s updated to %(status)s.")
            % {"ref": order.readable_id, "status": order.get_status_display()},
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0] if hasattr(exc, "messages") else str(exc))
    return redirect("market:order_detail", pk=pk)


def price_board_view(request):
    """Live Daily Market Price Board with Min / Average / Max reference bar chart (read-only; farmers set prices)."""
    from django.db.models import Avg, Count, Max, Min, Sum

    now = timezone.now()
    rows = []
    global_max = Decimal("1.00")
    active = Listing.objects.filter(
        status=ListingStatus.LISTED, available_qty_kg__gt=0, expires_at__gt=now
    )
    for veg in Vegetable.objects.filter(is_active=True).order_by("name_en"):
        agg = active.filter(vegetable=veg).aggregate(
            cnt=Count("id"),
            min_p=Min("price_per_kg"),
            avg_p=Avg("price_per_kg"),
            max_p=Max("price_per_kg"),
            total_kg=Sum("available_qty_kg"),
        )
        if agg["cnt"]:
            max_val = Decimal(str(agg["max_p"])).quantize(Decimal("0.01"))
            if max_val > global_max:
                global_max = max_val
            rows.append(
                {
                    "veg": veg,
                    "count": agg["cnt"],
                    "min_price": Decimal(str(agg["min_p"])).quantize(Decimal("0.01")),
                    "avg_price": Decimal(str(agg["avg_p"])).quantize(Decimal("0.01")),
                    "max_price": max_val,
                    "total_kg": Decimal(str(agg["total_kg"] or 0)).quantize(Decimal("0.01")),
                }
            )
    for r in rows:
        r["avg_pct"] = int(min(100, round((r["avg_price"] / global_max) * 100)))
        r["max_pct"] = int(min(100, round((r["max_price"] / global_max) * 100)))
    return render(
        request,
        "market/price_board.html",
        {
            "section": "market",
            "rows": rows,
            "global_max": global_max,
        },
    )


@login_required
@require_POST
def submit_review_view(request, pk: int):
    """Allow the buyer of a DELIVERED order to submit a 1-5 star review and update seller rating live."""
    from django.db import transaction
    from django.db.models import Avg
    from core.models import Review, UserProfile

    order = get_object_or_404(Order.objects.select_related("listing__farmer"), pk=pk)
    if request.user.id != order.buyer_id:
        raise PermissionDenied(_("Only the buyer of this order can leave a review."))
    if order.status != OrderStatus.DELIVERED:
        messages.error(request, _("You can review an order only after it is delivered."))
        return redirect("market:order_detail", pk=pk)
    if Review.objects.filter(order=order, reviewer=request.user).exists():
        messages.info(request, _("You have already reviewed this order."))
        return redirect("market:order_detail", pk=pk)

    try:
        rating_val = int(request.POST.get("rating", "0"))
    except ValueError:
        rating_val = 0
    if rating_val < 1 or rating_val > 5:
        messages.error(request, _("Please select a rating between 1 and 5 stars."))
        return redirect("market:order_detail", pk=pk)

    comment = request.POST.get("comment", "").strip()[:300]
    with transaction.atomic():
        Review.objects.create(
            order=order,
            reviewer=request.user,
            seller=order.listing.farmer,
            rating=rating_val,
            comment=comment,
        )
        avg_rating = Review.objects.filter(seller=order.listing.farmer).aggregate(a=Avg("rating"))["a"] or rating_val
        UserProfile.objects.filter(user=order.listing.farmer).update(rating=round(float(avg_rating), 2))
        log_status_change(
            actor=request.user,
            entity_type="review",
            entity_id=order.id,
            readable_ref=order.readable_id,
            old_state="",
            new_state=f"{rating_val}star",
            result=AuditResult.SUCCESS,
            note=f"Buyer reviewed order {order.readable_id}",
        )
    messages.success(request, _("Thank you! Your %(stars)s-star review has been saved.") % {"stars": rating_val})
    return redirect("market:order_detail", pk=pk)
