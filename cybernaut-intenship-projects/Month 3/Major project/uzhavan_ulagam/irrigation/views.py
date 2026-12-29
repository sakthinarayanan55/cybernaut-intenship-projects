"""Irrigation views: strictly Farmer-only land, water motor ON/OFF controls, and crop cultivations."""
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.models import AuditResult
from core.permissions import farmer_only_required
from core.services import log_status_change
from irrigation.forms import CropCultivationForm, FarmLandForm, IrrigationMotorForm
from irrigation.models import CropCultivation, CultivationStatus, FarmLand, IrrigationMotor
from irrigation.weather import get_farm_weather


@farmer_only_required
def dashboard_view(request):
    """Main Irrigation dashboard (Transport-style photo carousel + live weather + motor photo cards + land & crop summary)."""
    farmer = request.user
    lands = FarmLand.objects.filter(farmer=farmer).prefetch_related("motors", "cultivations")
    motors = IrrigationMotor.objects.filter(farmer=farmer).select_related("land")
    cultivations = CropCultivation.objects.filter(farmer=farmer).select_related("land")

    total_land_acres = lands.aggregate(total=Sum("area_acres"))["total"] or Decimal("0.00")
    total_motors = motors.count()
    running_motors = motors.filter(is_running=True).count()
    stopped_motors = total_motors - running_motors
    active_cultivations = cultivations.exclude(status=CultivationStatus.HARVESTED).count()

    profile = getattr(farmer, "profile", None)
    weather = get_farm_weather(
        float(profile.base_lat) if (profile and profile.base_lat) else 11.0168,
        float(profile.base_lng) if (profile and profile.base_lng) else 76.9558,
    )

    return render(
        request,
        "irrigation/dashboard.html",
        {
            "section": "market",
            "lands": lands,
            "motors": motors,
            "cultivations": cultivations,
            "cultivation_statuses": CultivationStatus.choices,
            "weather": weather,
            "stats": {
                "total_land_acres": total_land_acres,
                "lands_count": lands.count(),
                "total_motors": total_motors,
                "running_motors": running_motors,
                "stopped_motors": stopped_motors,
                "active_cultivations": active_cultivations,
            },
        },
    )


@farmer_only_required
def add_land_view(request):
    if request.method == "POST":
        form = FarmLandForm(request.POST)
        if form.is_valid():
            land = form.save(commit=False)
            land.farmer = request.user
            land.save()
            log_status_change(
                actor=request.user,
                entity_type="farm_land",
                entity_id=land.id,
                readable_ref=land.name[:20],
                old_state="",
                new_state=f"{land.area_acres}ac",
                result=AuditResult.SUCCESS,
                note=f"Added land plot {land.name} ({land.area_acres} acres)",
            )
            messages.success(request, _("Farm land plot '%(name)s' added!") % {"name": land.name})
            return redirect("irrigation:dashboard")
    else:
        default_area = request.user.profile.village_area if hasattr(request.user, "profile") else ""
        form = FarmLandForm(initial={"village_area": default_area})

    return render(
        request,
        "irrigation/land_form.html",
        {"section": "market", "form": form},
    )


@farmer_only_required
@require_POST
def delete_land_view(request, pk: int):
    land = get_object_or_404(FarmLand, pk=pk)
    if land.farmer_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    name = land.name
    land.delete()
    messages.success(request, _("Removed land plot '%(name)s'.") % {"name": name})
    return redirect("irrigation:dashboard")


@farmer_only_required
def add_motor_view(request):
    if not FarmLand.objects.filter(farmer=request.user).exists():
        messages.warning(request, _("Please add your farm land plot first before adding a motor."))
        return redirect("irrigation:add_land")

    if request.method == "POST":
        form = IrrigationMotorForm(request.POST, request.FILES, farmer=request.user)
        if form.is_valid():
            motor = form.save(commit=False)
            motor.farmer = request.user
            now = timezone.now()
            if motor.is_running:
                motor.last_started_at = now
            else:
                motor.last_stopped_at = now
            encoded = form.cleaned_data.get("encoded_photo", "")
            if encoded:
                motor.uploaded_photo = encoded
            motor.save()
            log_status_change(
                actor=request.user,
                entity_type="irrigation_motor",
                entity_id=motor.id,
                readable_ref=motor.name[:20],
                old_state="",
                new_state="running" if motor.is_running else "stopped",
                result=AuditResult.SUCCESS,
                note=f"Added motor {motor.name} ({motor.hp_rating} HP) on {motor.land.name}",
            )
            messages.success(request, _("Motor '%(name)s' added!") % {"name": motor.name})
            return redirect("irrigation:dashboard")
    else:
        form = IrrigationMotorForm(farmer=request.user)

    return render(
        request,
        "irrigation/motor_form.html",
        {"section": "market", "form": form},
    )


@farmer_only_required
@require_POST
def toggle_motor_view(request, pk: int):
    motor = get_object_or_404(IrrigationMotor, pk=pk)
    if motor.farmer_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    old_state = "running" if motor.is_running else "stopped"
    motor.is_running = not motor.is_running
    now = timezone.now()
    if motor.is_running:
        motor.last_started_at = now
    else:
        motor.last_stopped_at = now
    motor.save(update_fields=["is_running", "last_started_at", "last_stopped_at", "updated_at"])
    new_state = "running" if motor.is_running else "stopped"
    log_status_change(
        actor=request.user,
        entity_type="irrigation_motor",
        entity_id=motor.id,
        readable_ref=motor.name[:20],
        old_state=old_state,
        new_state=new_state,
        result=AuditResult.SUCCESS,
        note=f"Motor {motor.name} turned {'ON' if motor.is_running else 'OFF'}",
    )
    if motor.is_running:
        messages.success(request, _("%(name)s is now RUNNING (ON).") % {"name": motor.name})
    else:
        messages.info(request, _("%(name)s is now STOPPED (OFF).") % {"name": motor.name})
    return redirect("irrigation:dashboard")


@farmer_only_required
@require_POST
def delete_motor_view(request, pk: int):
    motor = get_object_or_404(IrrigationMotor, pk=pk)
    if motor.farmer_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    name = motor.name
    motor.delete()
    messages.success(request, _("Removed motor '%(name)s'.") % {"name": name})
    return redirect("irrigation:dashboard")


@farmer_only_required
def add_cultivation_view(request):
    if not FarmLand.objects.filter(farmer=request.user).exists():
        messages.warning(request, _("Please add your farm land plot first before adding a cultivation."))
        return redirect("irrigation:add_land")

    if request.method == "POST":
        form = CropCultivationForm(request.POST, farmer=request.user)
        if form.is_valid():
            cult = form.save(commit=False)
            cult.farmer = request.user
            cult.save()
            log_status_change(
                actor=request.user,
                entity_type="cultivation",
                entity_id=cult.id,
                readable_ref=cult.crop_name[:20],
                old_state="",
                new_state=cult.status,
                result=AuditResult.SUCCESS,
                note=f"Added {cult.crop_name} ({cult.area_acres} ac) on {cult.land.name}",
            )
            messages.success(request, _("Cultivation '%(crop)s' added!") % {"crop": cult.crop_name})
            return redirect("irrigation:dashboard")
    else:
        form = CropCultivationForm(farmer=request.user)

    return render(
        request,
        "irrigation/cultivation_form.html",
        {"section": "market", "form": form},
    )


@farmer_only_required
@require_POST
def update_cultivation_status_view(request, pk: int):
    cult = get_object_or_404(CropCultivation, pk=pk)
    if cult.farmer_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    new_status = request.POST.get("status", "").strip()
    valid_codes = {k for k, _ in CultivationStatus.choices}
    if new_status in valid_codes:
        cult.status = new_status
        cult.save(update_fields=["status", "updated_at"])
        messages.success(
            request,
            _("%(crop)s updated to %(status)s.") % {"crop": cult.crop_name, "status": cult.get_status_display()},
        )
    return redirect("irrigation:dashboard")


@farmer_only_required
@require_POST
def delete_cultivation_view(request, pk: int):
    cult = get_object_or_404(CropCultivation, pk=pk)
    if cult.farmer_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    name = cult.crop_name
    cult.delete()
    messages.success(request, _("Removed cultivation '%(crop)s'.") % {"crop": name})
    return redirect("irrigation:dashboard")
