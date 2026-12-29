"""Farm Operations views: strictly private per Animal Farm Owner (matching Irrigation UI)."""
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.models import AuditResult
from core.permissions import farm_owner_only_required
from core.services import log_status_change
from farm_ops.forms import FarmEquipmentForm, FarmUnitForm, LivestockBatchForm
from farm_ops.models import (
    DEFAULT_FARM_OPS_CONFIG,
    FARM_OPS_CONFIG,
    FarmEquipment,
    FarmUnit,
    HealthStatus,
    LivestockBatch,
)


def _get_owner_farm_context(user):
    profile = getattr(user, "profile", None)
    farm_type = getattr(profile, "farm_animal_type", "") or "poultry"
    cfg = FARM_OPS_CONFIG.get(farm_type, DEFAULT_FARM_OPS_CONFIG)
    farm_type_label = profile.get_farm_animal_type_display() if (profile and profile.farm_animal_type) else _("Farm")
    return farm_type, farm_type_label, cfg


@farm_owner_only_required
def dashboard_view(request):
    """Private Farm Management dashboard (3-slide photo carousel + 4 KPI cards + equipment photo cards with ON/OFF toggle)."""
    owner = request.user
    farm_type, farm_type_label, cfg = _get_owner_farm_context(owner)

    units = FarmUnit.objects.filter(owner=owner).prefetch_related("batches", "equipment")
    equipment = FarmEquipment.objects.filter(owner=owner).select_related("unit")
    batches = LivestockBatch.objects.filter(owner=owner).select_related("unit")

    total_stock = batches.aggregate(total=Sum("count"))["total"] or 0
    total_feed_kg = batches.aggregate(total=Sum("daily_feed_kg"))["total"] or Decimal("0.00")
    total_equip_units = equipment.aggregate(total=Sum("quantity"))["total"] or 0
    running_equip_units = equipment.filter(is_running=True).aggregate(total=Sum("quantity"))["total"] or 0

    return render(
        request,
        "farm_ops/dashboard.html",
        {
            "section": "market",
            "farm_type": farm_type,
            "farm_type_label": farm_type_label,
            "cfg": cfg,
            "units": units,
            "equipment": equipment,
            "batches": batches,
            "health_statuses": HealthStatus.choices,
            "stats": {
                "units_count": units.count(),
                "total_stock": total_stock,
                "total_feed_kg": total_feed_kg,
                "total_equip_units": total_equip_units,
                "running_equip_units": running_equip_units,
            },
        },
    )


@farm_owner_only_required
def add_unit_view(request):
    farm_type, farm_type_label, cfg = _get_owner_farm_context(request.user)
    if request.method == "POST":
        form = FarmUnitForm(request.POST, farm_type=farm_type)
        if form.is_valid():
            unit = form.save(commit=False)
            unit.owner = request.user
            unit.farm_type = farm_type
            unit.save()
            log_status_change(
                actor=request.user,
                entity_type="farm_unit",
                entity_id=unit.id,
                readable_ref=unit.name[:20],
                old_state="",
                new_state=f"cap:{unit.capacity}",
                result=AuditResult.SUCCESS,
                note=f"Added {farm_type} unit {unit.name}",
            )
            messages.success(request, _("%(name)s added successfully!") % {"name": unit.name})
            return redirect("farm_ops:dashboard")
    else:
        default_area = request.user.profile.village_area if hasattr(request.user, "profile") else ""
        form = FarmUnitForm(initial={"village_area": default_area}, farm_type=farm_type)

    return render(
        request,
        "farm_ops/unit_form.html",
        {"section": "market", "form": form, "farm_type_label": farm_type_label, "cfg": cfg},
    )


@farm_owner_only_required
@require_POST
def delete_unit_view(request, pk: int):
    unit = get_object_or_404(FarmUnit, pk=pk)
    if unit.owner_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    name = unit.name
    unit.delete()
    messages.success(request, _("Removed '%(name)s'.") % {"name": name})
    return redirect("farm_ops:dashboard")


@farm_owner_only_required
def add_equipment_view(request):
    farm_type, farm_type_label, cfg = _get_owner_farm_context(request.user)
    if not FarmUnit.objects.filter(owner=request.user).exists():
        messages.warning(request, _("Please add a shed / pen / pond first before adding equipment."))
        return redirect("farm_ops:add_unit")

    if request.method == "POST":
        form = FarmEquipmentForm(request.POST, request.FILES, owner=request.user, farm_type=farm_type)
        if form.is_valid():
            eq = form.save(commit=False)
            eq.owner = request.user
            now = timezone.now()
            if eq.is_running:
                eq.last_started_at = now
            else:
                eq.last_stopped_at = now
            encoded = form.cleaned_data.get("encoded_photo", "")
            if encoded:
                eq.uploaded_photo = encoded
            eq.save()
            log_status_change(
                actor=request.user,
                entity_type="farm_equipment",
                entity_id=eq.id,
                readable_ref=eq.name[:20],
                old_state="",
                new_state="running" if eq.is_running else "stopped",
                result=AuditResult.SUCCESS,
                note=f"Added {eq.name} x{eq.quantity}",
            )
            messages.success(request, _("Equipment '%(name)s' added!") % {"name": eq.name})
            return redirect("farm_ops:dashboard")
    else:
        form = FarmEquipmentForm(owner=request.user, farm_type=farm_type)

    return render(
        request,
        "farm_ops/equipment_form.html",
        {"section": "market", "form": form, "farm_type_label": farm_type_label, "cfg": cfg},
    )


@farm_owner_only_required
@require_POST
def toggle_equipment_view(request, pk: int):
    eq = get_object_or_404(FarmEquipment, pk=pk)
    if eq.owner_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    old_state = "running" if eq.is_running else "stopped"
    eq.is_running = not eq.is_running
    now = timezone.now()
    if eq.is_running:
        eq.last_started_at = now
    else:
        eq.last_stopped_at = now
    eq.save(update_fields=["is_running", "last_started_at", "last_stopped_at", "updated_at"])
    log_status_change(
        actor=request.user,
        entity_type="farm_equipment",
        entity_id=eq.id,
        readable_ref=eq.name[:20],
        old_state=old_state,
        new_state="running" if eq.is_running else "stopped",
        result=AuditResult.SUCCESS,
        note=f"Equipment {eq.name} turned {'ON' if eq.is_running else 'OFF'}",
    )
    if eq.is_running:
        messages.success(request, _("%(name)s is now RUNNING (ON).") % {"name": eq.name})
    else:
        messages.info(request, _("%(name)s is now STOPPED (OFF).") % {"name": eq.name})
    return redirect("farm_ops:dashboard")


@farm_owner_only_required
@require_POST
def delete_equipment_view(request, pk: int):
    eq = get_object_or_404(FarmEquipment, pk=pk)
    if eq.owner_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    name = eq.name
    eq.delete()
    messages.success(request, _("Removed '%(name)s'.") % {"name": name})
    return redirect("farm_ops:dashboard")


@farm_owner_only_required
def add_stock_view(request):
    farm_type, farm_type_label, cfg = _get_owner_farm_context(request.user)
    if not FarmUnit.objects.filter(owner=request.user).exists():
        messages.warning(request, _("Please add a shed / pen / pond first before adding livestock count."))
        return redirect("farm_ops:add_unit")

    if request.method == "POST":
        form = LivestockBatchForm(request.POST, owner=request.user, farm_type=farm_type)
        if form.is_valid():
            batch = form.save(commit=False)
            batch.owner = request.user
            batch.save()
            log_status_change(
                actor=request.user,
                entity_type="livestock_batch",
                entity_id=batch.id,
                readable_ref=batch.batch_name[:20],
                old_state="",
                new_state=f"count:{batch.count}",
                result=AuditResult.SUCCESS,
                note=f"Added {batch.batch_name} ({batch.count})",
            )
            messages.success(request, _("%(name)s count saved!") % {"name": batch.batch_name})
            return redirect("farm_ops:dashboard")
    else:
        form = LivestockBatchForm(owner=request.user, farm_type=farm_type)

    return render(
        request,
        "farm_ops/stock_form.html",
        {"section": "market", "form": form, "farm_type_label": farm_type_label, "cfg": cfg},
    )


@farm_owner_only_required
@require_POST
def update_stock_status_view(request, pk: int):
    batch = get_object_or_404(LivestockBatch, pk=pk)
    if batch.owner_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    new_status = request.POST.get("health_status", "").strip()
    if new_status in {k for k, _ in HealthStatus.choices}:
        batch.health_status = new_status
        batch.save(update_fields=["health_status", "updated_at"])
        messages.success(
            request,
            _("%(name)s updated to %(status)s.") % {"name": batch.batch_name, "status": batch.get_health_status_display()},
        )
    return redirect("farm_ops:dashboard")


@farm_owner_only_required
@require_POST
def delete_stock_view(request, pk: int):
    batch = get_object_or_404(LivestockBatch, pk=pk)
    if batch.owner_id != request.user.id:
        raise PermissionDenied(_("You do not have permission to access this record."))
    name = batch.batch_name
    batch.delete()
    messages.success(request, _("Removed '%(name)s'.") % {"name": name})
    return redirect("farm_ops:dashboard")
