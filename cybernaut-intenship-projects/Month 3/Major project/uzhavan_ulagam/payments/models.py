"""Unified Payment, InvoiceSequence, and Invoice models."""
from decimal import Decimal

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.models import generate_readable_id


class TransactionType(models.TextChoices):
    VEG_ORDER = "veg_order", _("Vegetable Order")
    MANURE_ORDER = "manure_order", _("Manure Order")
    TRANSPORT_BOOKING = "transport_booking", _("Transport Vehicle Booking")
    WASTE_FEED = "waste_feed", _("Wastage Feed Request")


class PaymentStatus(models.TextChoices):
    PENDING = "pending", _("Pending")
    SUCCESS = "success", _("Success")
    FAILED = "failed", _("Failed")
    REFUNDED = "refunded", _("Refunded")


class PaymentGateway(models.TextChoices):
    RAZORPAY = "razorpay", _("Razorpay")
    SANDBOX = "sandbox", _("Sandbox / Test")


class PaymentMethod(models.TextChoices):
    UPI = "upi", _("UPI")
    CARD = "card", _("Credit / Debit Card")
    NETBANKING = "netbanking", _("Net Banking")
    WALLET = "wallet", _("Wallet")
    SANDBOX = "sandbox", _("Sandbox Test")


class Payment(models.Model):
    """Unified payment record for every buy, sell, booking, and transport transaction."""

    readable_id = models.CharField(max_length=20, unique=True, blank=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="payments",
        db_index=True,
    )
    # Direct FK for fast market Order queries, plus generic target for manure/transport/waste
    order = models.ForeignKey(
        "market.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="payments",
    )
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, null=True, blank=True)
    object_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    target = GenericForeignKey("content_type", "object_id")

    transaction_type = models.CharField(
        max_length=24,
        choices=TransactionType.choices,
        default=TransactionType.VEG_ORDER,
        db_index=True,
    )
    order_ref = models.CharField(max_length=40, blank=True, default="", db_index=True)
    subtotal_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    tax_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    shipping_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    discount_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text=_("Grand total ALWAYS computed server-side."),
    )
    currency = models.CharField(max_length=8, default="INR")
    gateway = models.CharField(
        max_length=20,
        choices=PaymentGateway.choices,
        default=PaymentGateway.SANDBOX,
        db_index=True,
    )
    gateway_order_id = models.CharField(max_length=120, blank=True, default="", db_index=True)
    gateway_payment_id = models.CharField(max_length=120, blank=True, default="", db_index=True)
    idempotency_key = models.CharField(max_length=80, unique=True, db_index=True)
    status = models.CharField(
        max_length=16,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PENDING,
        db_index=True,
    )
    method = models.CharField(
        max_length=24,
        choices=PaymentMethod.choices,
        default=PaymentMethod.UPI,
    )
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    raw_response = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Payment")
        verbose_name_plural = _("Payments")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="pay_status_created_idx"),
            models.Index(fields=["user", "status"], name="pay_user_status_idx"),
            models.Index(fields=["transaction_type", "status"], name="pay_txtype_status_idx"),
            models.Index(fields=["content_type", "object_id"], name="pay_generic_target_idx"),
        ]

    def save(self, *args, **kwargs):
        if self.pk is None and not self.readable_id:
            super().save(*args, **kwargs)
            self.readable_id = generate_readable_id("PAY", self.pk)
            Payment.objects.filter(pk=self.pk).update(readable_id=self.readable_id)
            return
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.readable_id} ({self.order_ref}) - ₹{self.amount} [{self.status}]"


class WebhookEvent(models.Model):
    """Deduplication log ensuring webhook events are processed exactly once."""

    gateway = models.CharField(max_length=20, db_index=True)
    event_id = models.CharField(max_length=120, unique=True, db_index=True)
    event_type = models.CharField(max_length=80)
    payload = models.JSONField(default=dict, blank=True)
    processed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Webhook Event")
        verbose_name_plural = _("Webhook Events")
        ordering = ["-processed_at"]

    def __str__(self) -> str:
        return f"{self.gateway}:{self.event_type} ({self.event_id})"


class InvoiceSequence(models.Model):
    """Atomic per-year sequence counter for immutable INV-YYYY-XXXX numbering."""

    year = models.PositiveIntegerField(unique=True)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = _("Invoice Sequence")
        verbose_name_plural = _("Invoice Sequences")

    def __str__(self) -> str:
        return f"{self.year}: {self.last_number}"


class InvoiceStatus(models.TextChoices):
    GENERATING = "generating", _("Generating")
    ISSUED = "issued", _("Issued")
    FAILED = "failed", _("Failed")
    REFUNDED = "refunded", _("Refunded")
    VOID = "void", _("Void")


class InvoiceType(models.TextChoices):
    VEG_SALE = "veg_sale", _("Vegetable Sale Invoice")
    MANURE_SALE = "manure_sale", _("Manure Sale Invoice")
    TRANSPORT_BOOKING = "transport_booking", _("Transport Service Invoice")
    WASTE_FEED = "waste_feed", _("Wastage Feed Invoice")


class Invoice(models.Model):
    """Immutable tax invoice auto-generated for every paid transaction."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="invoices",
        help_text=_("Buyer / payer receiving this invoice."),
        db_index=True,
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="issued_invoices",
        help_text=_("Seller / vendor / transporter issuing this invoice."),
        db_index=True,
    )
    payment = models.OneToOneField(
        Payment,
        on_delete=models.PROTECT,
        related_name="invoice",
        null=True,
        blank=True,
    )
    order = models.ForeignKey(
        "market.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invoices",
    )
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, null=True, blank=True)
    object_id = models.PositiveIntegerField(null=True, blank=True)
    target = GenericForeignKey("content_type", "object_id")

    invoice_type = models.CharField(
        max_length=24,
        choices=InvoiceType.choices,
        default=InvoiceType.VEG_SALE,
        db_index=True,
    )
    invoice_no = models.CharField(max_length=32, unique=True, db_index=True)
    invoice_date = models.DateField()
    due_date = models.DateField()
    order_ref = models.CharField(max_length=40, blank=True, default="", db_index=True)
    is_b2b = models.BooleanField(default=False)

    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    shipping_charges = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    currency = models.CharField(max_length=8, default="INR")
    amount_in_words = models.CharField(max_length=255, blank=True, default="")

    seller_snapshot = models.JSONField(default=dict, blank=True)
    buyer_snapshot = models.JSONField(default=dict, blank=True)
    line_items = models.JSONField(default=list, blank=True)
    meta = models.JSONField(default=dict, blank=True)

    payment_method = models.CharField(max_length=32, blank=True, default="")
    payment_ref = models.CharField(max_length=120, blank=True, default="")
    file = models.FileField(upload_to="invoices/%Y/%m/", blank=True, null=True)
    status = models.CharField(
        max_length=16,
        choices=InvoiceStatus.choices,
        default=InvoiceStatus.GENERATING,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Invoice")
        verbose_name_plural = _("Invoices")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="inv_status_created_idx"),
            models.Index(fields=["user", "invoice_type"], name="inv_user_type_idx"),
            models.Index(fields=["seller", "created_at"], name="inv_seller_created_idx"),
        ]

    def save(self, *args, **kwargs):
        # Preserve immutability of invoice_no once saved
        if self.pk is not None:
            orig_no = Invoice.objects.filter(pk=self.pk).values_list("invoice_no", flat=True).first()
            if orig_no and self.invoice_no != orig_no:
                self.invoice_no = orig_no
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.invoice_no} ({self.order_ref}) - ₹{self.total}"
