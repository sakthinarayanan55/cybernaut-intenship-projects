"""Signals to keep cached dashboard aggregates fresh on writes."""
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from core.cache_utils import invalidate_dashboard_cache
from market.models import Listing, Order
from payments.models import Invoice, Payment
from transport.models import Trip, Vehicle, VehicleBooking
from waste.models import FarmRequest, ManureListing, ManureOrder, WasteLot


@receiver([post_save, post_delete], sender=Order)
def _inv_order(sender, instance, **kwargs):
    farmer_id = getattr(instance.listing, "farmer_id", None) if instance.listing_id else None
    invalidate_dashboard_cache(instance.buyer_id, farmer_id)


@receiver([post_save, post_delete], sender=Listing)
def _inv_listing(sender, instance, **kwargs):
    invalidate_dashboard_cache(instance.farmer_id)


@receiver([post_save, post_delete], sender=Payment)
def _inv_payment(sender, instance, **kwargs):
    invalidate_dashboard_cache(instance.user_id)


@receiver([post_save, post_delete], sender=Invoice)
def _inv_invoice(sender, instance, **kwargs):
    invalidate_dashboard_cache(instance.user_id, instance.seller_id)


@receiver([post_save, post_delete], sender=Vehicle)
def _inv_vehicle(sender, instance, **kwargs):
    invalidate_dashboard_cache(instance.transporter_id)


@receiver([post_save, post_delete], sender=VehicleBooking)
def _inv_vbooking(sender, instance, **kwargs):
    invalidate_dashboard_cache(instance.renter_id, instance.owner_id)


@receiver([post_save, post_delete], sender=Trip)
def _inv_trip(sender, instance, **kwargs):
    invalidate_dashboard_cache(instance.transporter_id)


@receiver([post_save, post_delete], sender=ManureOrder)
def _inv_morder(sender, instance, **kwargs):
    invalidate_dashboard_cache(instance.farmer_buyer_id)


@receiver([post_save, post_delete], sender=ManureListing)
def _inv_mlisting(sender, instance, **kwargs):
    invalidate_dashboard_cache(instance.farm_owner_id)


@receiver([post_save, post_delete], sender=WasteLot)
@receiver([post_save, post_delete], sender=FarmRequest)
def _inv_waste(sender, instance, **kwargs):
    invalidate_dashboard_cache()
