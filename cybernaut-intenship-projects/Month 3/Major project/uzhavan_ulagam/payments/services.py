"""Unified transactional payment services: pricing, initiate, verify, webhook, refund."""
import json
import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from core.cache_utils import invalidate_dashboard_cache
from core.models import AuditResult, Role
from core.permissions import get_user_role
from core.services import log_status_change, notify
from market.models import Order, OrderStatus, PaymentState
from payments.gateways import GatewayError, get_gateway
from payments.invoices import InvoiceService, _tax_rate_for
from payments.models import (
    Invoice,
    InvoiceStatus,
    Payment,
    PaymentMethod,
    PaymentStatus,
    TransactionType,
    WebhookEvent,
)
from transport.models import VehicleBooking, VehicleBookingStatus
from waste.models import FarmRequest, ManureOrder


def resolve_target(tx_type: str, object_id: int):
    """Fetch the target transaction model instance strictly by type."""
    if tx_type == TransactionType.VEG_ORDER:
        return Order.objects.select_related("listing", "listing__vegetable", "listing__farmer__profile", "buyer__profile").get(pk=object_id)
    if tx_type == TransactionType.MANURE_ORDER:
        return ManureOrder.objects.select_related("manure_listing", "manure_listing__farm_owner__profile", "farmer_buyer__profile").get(pk=object_id)
    if tx_type == TransactionType.TRANSPORT_BOOKING:
        return VehicleBooking.objects.select_related("vehicle", "owner__profile", "renter__profile").get(pk=object_id)
    if tx_type == TransactionType.WASTE_FEED:
        return FarmRequest.objects.select_related("waste_lot", "waste_lot__vegetable", "waste_lot__sorted_by__profile", "farm_owner__profile").get(pk=object_id)
    raise ValidationError(_("Invalid transaction type."))


def get_target_parties(target, tx_type: str):
    """Return (payer_user, seller_user, order_ref)."""
    if tx_type == TransactionType.VEG_ORDER:
        return target.buyer, target.listing.farmer, target.readable_id
    if tx_type == TransactionType.MANURE_ORDER:
        return target.farmer_buyer, target.manure_listing.farm_owner, target.readable_id
    if tx_type == TransactionType.TRANSPORT_BOOKING:
        return target.renter, target.owner, target.readable_id
    if tx_type == TransactionType.WASTE_FEED:
        return target.farm_owner, target.waste_lot.sorted_by, target.readable_id
    return None, None, ""


def compute_server_pricing(target, tx_type: str) -> dict:
    """NEVER trust client-side amounts — always recompute pricing on the server."""
    if tx_type == TransactionType.VEG_ORDER:
        subtotal = (Decimal(target.qty_kg) * Decimal(target.unit_price)).quantize(Decimal("0.01"))
    elif tx_type == TransactionType.MANURE_ORDER:
        subtotal = (Decimal(target.qty_kg) * Decimal(target.unit_price)).quantize(Decimal("0.01"))
    elif tx_type == TransactionType.TRANSPORT_BOOKING:
        subtotal = Decimal(target.total_price).quantize(Decimal("0.01"))
    elif tx_type == TransactionType.WASTE_FEED:
        subtotal = (Decimal(target.qty_kg) * Decimal("1.00")).quantize(Decimal("0.01"))
    else:
        raise ValidationError(_("Unsupported transaction type."))

    tax_pct = _tax_rate_for(tx_type)
    tax = (subtotal * tax_pct / Decimal("100")).quantize(Decimal("0.01"))
    shipping = Decimal("0.00")
    discount = Decimal("0.00")
    total = (subtotal + tax + shipping - discount).quantize(Decimal("0.01"))
    return {
        "subtotal": subtotal,
        "tax_pct": tax_pct,
        "tax": tax,
        "shipping": shipping,
        "discount": discount,
        "total": total,
    }


def _mark_target_payment_state(target, tx_type: str, state: str, *, paid_at=None) -> None:
    if tx_type == TransactionType.VEG_ORDER:
        target.payment_status = state
        if state == PaymentState.PAID:
            target.is_paid = True
            target.paid_at = paid_at or timezone.now()
            if target.status == OrderStatus.ORDERED:
                target.status = OrderStatus.PAID
        elif state == PaymentState.REFUNDED:
            target.status = OrderStatus.REFUNDED
        target.save(update_fields=["payment_status", "is_paid", "paid_at", "status", "updated_at"])
    elif tx_type == TransactionType.MANURE_ORDER:
        target.payment_status = state
        if state == PaymentState.PAID:
            target.is_paid = True
            target.paid_at = paid_at or timezone.now()
            if target.status == OrderStatus.ORDERED:
                target.status = OrderStatus.PAID
        elif state == PaymentState.REFUNDED:
            target.status = OrderStatus.REFUNDED
        target.save(update_fields=["payment_status", "is_paid", "paid_at", "status", "updated_at"])
    elif tx_type == TransactionType.TRANSPORT_BOOKING:
        target.payment_status = state
        if state == PaymentState.PAID:
            target.is_paid = True
            target.paid_at = paid_at or timezone.now()
            if target.status == VehicleBookingStatus.PENDING:
                target.status = VehicleBookingStatus.PAID
        elif state == PaymentState.REFUNDED:
            target.status = VehicleBookingStatus.REFUNDED
        target.save(update_fields=["payment_status", "is_paid", "paid_at", "status", "updated_at"])


def initiate_payment(*, user, target, tx_type: str, idempotency_key: str | None = None) -> Payment:
    """Create (or reuse pending/successful) idempotent Payment with server-computed amount."""
    payer, seller, order_ref = get_target_parties(target, tx_type)
    role = get_user_role(user)
    if payer and user.id != payer.id and role != Role.ADMIN:
        raise PermissionDenied(_("Only the buyer can initiate payment for this transaction."))

    ct = ContentType.objects.get_for_model(target)
    # Reuse already-successful payment to prevent double-charging
    paid_existing = Payment.objects.filter(
        content_type=ct,
        object_id=target.pk,
        status=PaymentStatus.SUCCESS,
    ).first()
    if paid_existing:
        return paid_existing

    # Reuse active pending payment if one exists
    pending_existing = Payment.objects.filter(
        content_type=ct,
        object_id=target.pk,
        status=PaymentStatus.PENDING,
    ).order_by("-created_at").first()
    if pending_existing and pending_existing.gateway_order_id:
        return pending_existing

    if idempotency_key:
        by_key = Payment.objects.filter(idempotency_key=idempotency_key).first()
        if by_key:
            return by_key

    pricing = compute_server_pricing(target, tx_type)
    gateway = get_gateway()
    gw_order = gateway.create_order(
        amount=pricing["total"],
        currency=getattr(settings, "PAYMENT_CURRENCY", "INR"),
        receipt=order_ref or f"{tx_type}-{target.pk}",
        notes={"tx_type": tx_type, "object_id": str(target.pk), "order_ref": order_ref},
    )

    with transaction.atomic():
        payment = Payment.objects.create(
            user=payer or user,
            order=target if tx_type == TransactionType.VEG_ORDER else None,
            content_type=ct,
            object_id=target.pk,
            transaction_type=tx_type,
            order_ref=order_ref,
            subtotal_amount=pricing["subtotal"],
            tax_amount=pricing["tax"],
            shipping_amount=pricing["shipping"],
            discount_amount=pricing["discount"],
            amount=pricing["total"],
            currency=getattr(settings, "PAYMENT_CURRENCY", "INR"),
            gateway=gateway.name,
            gateway_order_id=gw_order["id"],
            idempotency_key=idempotency_key or f"pay-{tx_type}-{target.pk}-{uuid.uuid4().hex[:12]}",
            status=PaymentStatus.PENDING,
            raw_response={"create_order": gw_order},
        )
        _mark_target_payment_state(target, tx_type, PaymentState.PENDING)
        log_status_change(
            actor=user,
            entity_type="payment",
            entity_id=payment.id,
            readable_ref=payment.readable_id,
            old_state="",
            new_state=PaymentStatus.PENDING,
            result=AuditResult.SUCCESS,
            note=f"Initiated {gateway.name} order {gw_order['id']} for {order_ref} (Rs.{pricing['total']})",
        )
        return payment


def verify_payment(
    *,
    payment_id: int,
    actor,
    gateway_payment_id: str,
    gateway_signature: str,
    method: str = PaymentMethod.UPI,
    raw_extra: dict | None = None,
    async_invoice_pdf: bool = True,
) -> tuple[Payment, Invoice | None]:
    """Verify gateway signature server-side, mark paid atomically (idempotent), and generate invoice."""
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment_id)
        role = get_user_role(actor) if actor else None
        if actor and actor.is_authenticated and payment.user_id != actor.id and role != Role.ADMIN:
            raise PermissionDenied(_("You do not have permission to verify this payment."))

        # Strict idempotency: repeated verification returns existing paid state & invoice
        if payment.status == PaymentStatus.SUCCESS:
            existing_inv = Invoice.objects.filter(payment=payment).first()
            return payment, existing_inv

        gateway = get_gateway(payment.gateway)
        sig_valid = gateway.verify_signature(
            gateway_order_id=payment.gateway_order_id,
            gateway_payment_id=gateway_payment_id,
            signature=gateway_signature,
        )
        if not sig_valid:
            payment.status = PaymentStatus.FAILED
            payment.failure_reason = "Invalid payment signature verification failed."
            payment.raw_response = {**(payment.raw_response or {}), "verify_failed": raw_extra or {}}
            payment.save(update_fields=["status", "failure_reason", "raw_response", "updated_at"])
            target = payment.target
            if target is not None:
                _mark_target_payment_state(target, payment.transaction_type, PaymentState.FAILED)
            log_status_change(
                actor=actor,
                entity_type="payment",
                entity_id=payment.id,
                readable_ref=payment.readable_id,
                old_state=PaymentStatus.PENDING,
                new_state=PaymentStatus.FAILED,
                result=AuditResult.FAILED,
                note="Signature mismatch",
            )
            # Raise outside atomic block so the FAILED record persists for retry/audit
            sig_failed = True
        else:
            sig_failed = False

        if not sig_failed:
            valid_methods = {c[0] for c in PaymentMethod.choices}
            payment.gateway_payment_id = gateway_payment_id
            payment.method = method if method in valid_methods else PaymentMethod.UPI
            payment.status = PaymentStatus.SUCCESS
            payment.failure_reason = ""
            payment.raw_response = {
                **(payment.raw_response or {}),
                "verify": {"gateway_payment_id": gateway_payment_id, "method": payment.method, **(raw_extra or {})},
            }
            payment.save(
                update_fields=[
                    "gateway_payment_id",
                    "method",
                    "status",
                    "failure_reason",
                    "raw_response",
                    "updated_at",
                ]
            )

            target = payment.target
            payer, seller, _ref = get_target_parties(target, payment.transaction_type) if target else (payment.user, None, "")
            if target is not None:
                _mark_target_payment_state(target, payment.transaction_type, PaymentState.PAID)

            log_status_change(
                actor=actor,
                entity_type="payment",
                entity_id=payment.id,
                readable_ref=payment.readable_id,
                old_state=PaymentStatus.PENDING,
                new_state=PaymentStatus.SUCCESS,
                result=AuditResult.SUCCESS,
                note=f"Verified {payment.order_ref} via {payment.gateway} ({gateway_payment_id})",
            )

            notify(payment.user, "payment_success", {"ref": payment.order_ref, "amount": str(payment.amount)})
            if seller:
                notify(seller, "payment_received", {"ref": payment.order_ref, "amount": str(payment.amount)})
            invalidate_dashboard_cache(payment.user_id, seller.id if seller else None)

    if sig_failed:
        raise ValidationError(_("Payment signature verification failed. Please retry."))

    invoice = InvoiceService.create_for_payment(payment, async_pdf=async_invoice_pdf)
    return payment, invoice


def mark_payment_failed(*, payment_id: int, actor, reason: str = "Payment cancelled or declined") -> Payment:
    """Record a payment failure gracefully and allow user retry."""
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment_id)
        if payment.status == PaymentStatus.SUCCESS:
            return payment
        payment.status = PaymentStatus.FAILED
        payment.failure_reason = reason[:255]
        payment.raw_response = {**(payment.raw_response or {}), "failure": {"reason": reason}}
        payment.save(update_fields=["status", "failure_reason", "raw_response", "updated_at"])
        target = payment.target
        if target is not None:
            _mark_target_payment_state(target, payment.transaction_type, PaymentState.FAILED)
        log_status_change(
            actor=actor,
            entity_type="payment",
            entity_id=payment.id,
            readable_ref=payment.readable_id,
            old_state=PaymentStatus.PENDING,
            new_state=PaymentStatus.FAILED,
            result=AuditResult.FAILED,
            note=reason[:255],
        )
        notify(payment.user, "payment_failed", {"ref": payment.order_ref})
        return payment


def refund_payment(*, payment_id: int, actor, reason: str = "") -> Payment:
    """Role-checked refund flow: Admin or transaction seller can refund a succeeded payment."""
    role = get_user_role(actor)
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment_id)
        target = payment.target
        payer, seller, _ref = get_target_parties(target, payment.transaction_type) if target else (payment.user, None, "")
        is_seller = seller and actor.id == seller.id
        if not (is_seller or role == Role.ADMIN):
            raise PermissionDenied(_("Only the seller or an Admin can issue a refund."))

        if payment.status == PaymentStatus.REFUNDED:
            return payment
        if payment.status != PaymentStatus.SUCCESS:
            raise ValidationError(_("Only successful payments can be refunded."))

        gateway = get_gateway(payment.gateway)
        try:
            rfnd = gateway.refund(gateway_payment_id=payment.gateway_payment_id, amount=payment.amount)
        except GatewayError as exc:
            raise ValidationError(str(exc)) from exc

        payment.status = PaymentStatus.REFUNDED
        payment.raw_response = {**(payment.raw_response or {}), "refund": rfnd, "refund_reason": reason}
        payment.save(update_fields=["status", "raw_response", "updated_at"])

        if target is not None:
            _mark_target_payment_state(target, payment.transaction_type, PaymentState.REFUNDED)

        Invoice.objects.filter(payment=payment).update(status=InvoiceStatus.REFUNDED)
        log_status_change(
            actor=actor,
            entity_type="payment",
            entity_id=payment.id,
            readable_ref=payment.readable_id,
            old_state=PaymentStatus.SUCCESS,
            new_state=PaymentStatus.REFUNDED,
            result=AuditResult.SUCCESS,
            note=(reason or f"Refunded {payment.order_ref}")[:255],
        )
        notify(payment.user, "payment_refunded", {"ref": payment.order_ref, "amount": str(payment.amount)})
        invalidate_dashboard_cache(payment.user_id, seller.id if seller else None)
        return payment


def handle_webhook(*, gateway_name: str, raw_body: bytes, signature: str) -> dict:
    """Verify HMAC webhook signature, deduplicate events, and apply payment updates."""
    gateway = get_gateway(gateway_name)
    if not gateway.verify_webhook_signature(raw_body=raw_body, signature=signature):
        raise PermissionDenied("Invalid webhook signature.")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValidationError("Invalid JSON payload.") from exc

    event_id = str(payload.get("event_id") or payload.get("id") or "")
    event_type = str(payload.get("event") or payload.get("type") or "")
    if not event_id:
        raise ValidationError("Missing event_id.")

    # Idempotency guard via unique event_id constraint
    try:
        with transaction.atomic():
            WebhookEvent.objects.create(
                gateway=gateway.name,
                event_id=event_id,
                event_type=event_type,
                payload=payload,
            )
    except IntegrityError:
        return {"ok": True, "duplicate": True, "event_id": event_id}

    entity = (
        payload.get("payload", {}).get("payment", {}).get("entity")
        or payload.get("data", {})
        or {}
    )
    gw_order_id = entity.get("order_id", "")
    gw_payment_id = entity.get("id", "") or f"wh_{event_id}"
    method = entity.get("method", PaymentMethod.UPI)

    if not gw_order_id:
        return {"ok": True, "ignored": True, "event_type": event_type}

    payment = Payment.objects.filter(gateway_order_id=gw_order_id).first()
    if not payment:
        return {"ok": True, "not_found": True, "gateway_order_id": gw_order_id}

    if event_type in ("payment.captured", "payment.succeeded"):
        if payment.status != PaymentStatus.SUCCESS:
            with transaction.atomic():
                p = Payment.objects.select_for_update().get(pk=payment.pk)
                if p.status != PaymentStatus.SUCCESS:
                    p.status = PaymentStatus.SUCCESS
                    p.gateway_payment_id = gw_payment_id
                    p.method = method if method in {c[0] for c in PaymentMethod.choices} else PaymentMethod.UPI
                    p.raw_response = {**(p.raw_response or {}), "webhook": payload}
                    p.save(update_fields=["status", "gateway_payment_id", "method", "raw_response", "updated_at"])
                    if p.target is not None:
                        _mark_target_payment_state(p.target, p.transaction_type, PaymentState.PAID)
                    invalidate_dashboard_cache(p.user_id)
            InvoiceService.create_for_payment(payment, async_pdf=False)
    elif event_type == "payment.failed":
        mark_payment_failed(
            payment_id=payment.pk,
            actor=None,
            reason=entity.get("error_description", "Payment failed via webhook"),
        )
    elif event_type == "refund.processed":
        Payment.objects.filter(pk=payment.pk).update(status=PaymentStatus.REFUNDED)
        Invoice.objects.filter(payment=payment).update(status=InvoiceStatus.REFUNDED)
        invalidate_dashboard_cache(payment.user_id)

    return {"ok": True, "event_id": event_id, "event_type": event_type, "payment": payment.readable_id}
