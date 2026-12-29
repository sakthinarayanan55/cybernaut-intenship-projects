from django.contrib import admin

from payments.models import Invoice, InvoiceSequence, Payment, WebhookEvent


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        "readable_id",
        "order_ref",
        "transaction_type",
        "user",
        "amount",
        "gateway",
        "status",
        "method",
        "created_at",
    )
    list_filter = ("status", "gateway", "transaction_type", "method")
    search_fields = ("readable_id", "order_ref", "gateway_order_id", "gateway_payment_id", "user__username")
    readonly_fields = ("raw_response", "created_at", "updated_at")


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ("invoice_no", "order_ref", "invoice_type", "user", "seller", "total", "tax", "status", "invoice_date")
    list_filter = ("invoice_type", "status", "is_b2b")
    search_fields = ("invoice_no", "order_ref", "user__username", "seller__username")
    readonly_fields = ("invoice_no", "created_at", "updated_at")


@admin.register(InvoiceSequence)
class InvoiceSequenceAdmin(admin.ModelAdmin):
    list_display = ("year", "last_number")


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ("gateway", "event_id", "event_type", "processed_at")
    list_filter = ("gateway", "event_type")
    readonly_fields = ("payload", "processed_at")
