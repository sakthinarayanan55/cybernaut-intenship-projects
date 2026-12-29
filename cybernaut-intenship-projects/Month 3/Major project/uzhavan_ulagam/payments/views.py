"""Payment checkout, verification, webhook, refund, and invoice views."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from core.models import Role
from core.permissions import get_user_role
from payments.gateways import get_gateway
from payments.invoices import InvoiceService
from payments.models import (
    Invoice,
    InvoiceStatus,
    Payment,
    PaymentGateway,
    PaymentMethod,
    PaymentStatus,
    TransactionType,
)
from payments.services import (
    compute_server_pricing,
    get_target_parties,
    handle_webhook,
    initiate_payment,
    mark_payment_failed,
    refund_payment,
    resolve_target,
    verify_payment,
)


def _target_detail_url(tx_type: str, object_id: int) -> str:
    if tx_type == TransactionType.VEG_ORDER:
        return reverse("market:order_detail", args=[object_id])
    if tx_type == TransactionType.MANURE_ORDER:
        return reverse("waste:manure_orders")
    if tx_type == TransactionType.TRANSPORT_BOOKING:
        return reverse("transport:bookings_list")
    return reverse("waste:requests_list")


def _can_view_invoice(user, invoice: Invoice) -> bool:
    if not user.is_authenticated:
        return False
    role = get_user_role(user)
    if role == Role.ADMIN:
        return True
    return user.id in (invoice.user_id, invoice.seller_id)


@login_required
def checkout_view(request, tx_type: str, object_id: int):
    """Unified checkout page showing server-computed breakdown and Razorpay/Sandbox payment."""
    try:
        target = resolve_target(tx_type, object_id)
    except Exception:
        messages.error(request, _("Transaction record not found."))
        return redirect("core:dashboard")

    payer, seller, order_ref = get_target_parties(target, tx_type)
    role = get_user_role(request.user)
    if payer and request.user.id != payer.id and role != Role.ADMIN:
        raise PermissionDenied(_("You do not have permission to pay for this transaction."))

    try:
        payment = initiate_payment(user=request.user, target=target, tx_type=tx_type)
    except Exception as exc:
        messages.error(request, str(exc))
        return redirect(_target_detail_url(tx_type, object_id))

    if payment.status == PaymentStatus.SUCCESS:
        inv = Invoice.objects.filter(payment=payment).first()
        messages.info(request, _("Payment for %(ref)s is already completed.") % {"ref": order_ref})
        if inv:
            return redirect("payments:invoice_detail", pk=inv.pk)
        return redirect(_target_detail_url(tx_type, object_id))

    pricing = compute_server_pricing(target, tx_type)
    gateway = get_gateway(payment.gateway)
    sandbox_sig = ""
    sandbox_pay_id = ""
    if payment.gateway == PaymentGateway.SANDBOX:
        sandbox_pay_id = f"sbx_pay_{payment.pk}_{payment.gateway_order_id[-6:]}"
        sandbox_sig = gateway.expected_signature(payment.gateway_order_id, sandbox_pay_id)

    return render(
        request,
        "payments/checkout.html",
        {
            "section": "transport" if tx_type == TransactionType.TRANSPORT_BOOKING else "market",
            "payment": payment,
            "tx_type": tx_type,
            "target": target,
            "order_ref": order_ref,
            "seller": seller,
            "pricing": pricing,
            "methods": PaymentMethod.choices,
            "razorpay_key_id": getattr(settings, "RAZORPAY_KEY_ID", ""),
            "sandbox_pay_id": sandbox_pay_id,
            "sandbox_sig": sandbox_sig,
            "return_url": _target_detail_url(tx_type, object_id),
        },
    )


@login_required
@require_POST
def verify_payment_view(request, payment_id: int):
    """Server-side payment verification endpoint (never trusts client amounts)."""
    gw_payment_id = request.POST.get("gateway_payment_id", "").strip()
    gw_signature = request.POST.get("gateway_signature", "").strip()
    method = request.POST.get("method", PaymentMethod.UPI).strip()
    try:
        payment, invoice = verify_payment(
            payment_id=payment_id,
            actor=request.user,
            gateway_payment_id=gw_payment_id,
            gateway_signature=gw_signature,
            method=method,
            async_invoice_pdf=True,
        )
        messages.success(
            request,
            _("Payment %(ref)s confirmed! Invoice %(inv)s has been generated.")
            % {"ref": payment.readable_id, "inv": invoice.invoice_no if invoice else "-"},
        )
        if invoice:
            return redirect("payments:invoice_detail", pk=invoice.pk)
        return redirect(_target_detail_url(payment.transaction_type, payment.object_id))
    except (ValidationError, PermissionDenied) as exc:
        msg = exc.messages[0] if hasattr(exc, "messages") else str(exc)
        messages.error(request, msg)
        p = get_object_or_404(Payment, pk=payment_id)
        return redirect("payments:checkout", tx_type=p.transaction_type, object_id=p.object_id)


@login_required
@require_POST
def fail_payment_view(request, payment_id: int):
    """Record user-cancelled or failed test payment gracefully with retry option."""
    payment = get_object_or_404(Payment, pk=payment_id)
    role = get_user_role(request.user)
    if payment.user_id != request.user.id and role != Role.ADMIN:
        raise PermissionDenied(_("Not authorized."))
    reason = request.POST.get("reason", _("Payment declined or cancelled by user."))
    mark_payment_failed(payment_id=payment.pk, actor=request.user, reason=str(reason))
    messages.warning(
        request,
        _("Payment for %(ref)s did not go through. You can safely retry below.")
        % {"ref": payment.order_ref},
    )
    return redirect("payments:checkout", tx_type=payment.transaction_type, object_id=payment.object_id)


@login_required
@require_POST
def refund_payment_view(request, payment_id: int):
    reason = request.POST.get("reason", "").strip()
    try:
        payment = refund_payment(payment_id=payment_id, actor=request.user, reason=reason)
        messages.success(
            request,
            _("Payment %(ref)s (₹%(amt)s) refunded successfully.")
            % {"ref": payment.readable_id, "amt": payment.amount},
        )
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, exc.messages[0] if hasattr(exc, "messages") else str(exc))
    next_url = request.POST.get("next") or reverse("payments:history")
    return redirect(next_url)


@csrf_exempt
@require_POST
def webhook_view(request, gateway: str):
    """Signature-verified, idempotent webhook endpoint for payment gateways."""
    signature = (
        request.headers.get("X-Razorpay-Signature")
        or request.headers.get("X-Webhook-Signature")
        or ""
    )
    try:
        result = handle_webhook(gateway_name=gateway, raw_body=request.body, signature=signature)
        return JsonResponse(result, status=200)
    except PermissionDenied as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except ValidationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)


@login_required
def payment_history_view(request):
    """Paginated payment history scoped by role."""
    role = get_user_role(request.user)
    status_filter = request.GET.get("status", "").strip()
    q = request.GET.get("q", "").strip()

    if role == Role.ADMIN:
        qs = Payment.objects.all()
    else:
        qs = Payment.objects.filter(
            Q(user=request.user)
            | Q(order__listing__farmer=request.user)
            | Q(invoice__seller=request.user)
        ).distinct()

    qs = qs.select_related("user__profile", "invoice")
    if status_filter in dict(PaymentStatus.choices):
        qs = qs.filter(status=status_filter)
    if q:
        qs = qs.filter(
            Q(readable_id__icontains=q)
            | Q(order_ref__icontains=q)
            | Q(gateway_payment_id__icontains=q)
            | Q(user__username__icontains=q)
        )

    totals = qs.aggregate(
        paid_total=Sum("amount", filter=Q(status=PaymentStatus.SUCCESS)),
        refunded_total=Sum("amount", filter=Q(status=PaymentStatus.REFUNDED)),
    )
    page_obj = Paginator(qs.order_by("-created_at"), 15).get_page(request.GET.get("page"))

    return render(
        request,
        "payments/history.html",
        {
            "section": "admin" if role == Role.ADMIN else "market",
            "page_obj": page_obj,
            "payments": page_obj.object_list,
            "status_filter": status_filter,
            "q": q,
            "statuses": PaymentStatus.choices,
            "totals": totals,
        },
    )


@login_required
def invoices_list_view(request):
    """Paginated invoice directory scoped by role (Buyer / Seller / Transporter / Admin)."""
    role = get_user_role(request.user)
    inv_type = request.GET.get("type", "").strip()
    q = request.GET.get("q", "").strip()

    if role == Role.ADMIN:
        qs = Invoice.objects.all()
    else:
        qs = Invoice.objects.filter(Q(user=request.user) | Q(seller=request.user))

    qs = qs.select_related("user__profile", "seller__profile", "payment")
    if inv_type:
        qs = qs.filter(invoice_type=inv_type)
    if q:
        qs = qs.filter(
            Q(invoice_no__icontains=q)
            | Q(order_ref__icontains=q)
            | Q(user__username__icontains=q)
        )

    page_obj = Paginator(qs.order_by("-created_at"), 15).get_page(request.GET.get("page"))
    return render(
        request,
        "payments/invoices_list.html",
        {
            "section": "admin" if role == Role.ADMIN else "market",
            "page_obj": page_obj,
            "invoices": page_obj.object_list,
            "q": q,
            "inv_type": inv_type,
        },
    )


@login_required
def invoice_detail_view(request, pk: int):
    """Print-friendly HTML invoice with auto-refresh when PDF is still generating."""
    invoice = get_object_or_404(
        Invoice.objects.select_related("user__profile", "seller__profile", "payment"),
        pk=pk,
    )
    if not _can_view_invoice(request.user, invoice):
        raise PermissionDenied(_("You do not have permission to view this invoice."))

    return render(
        request,
        "payments/invoice_detail.html",
        {
            "section": "market",
            "invoice": invoice,
            "company_name": settings.INVOICE_COMPANY_NAME,
            "company_address": settings.INVOICE_COMPANY_ADDRESS,
            "company_gstin": settings.INVOICE_COMPANY_GSTIN,
            "company_email": settings.INVOICE_COMPANY_EMAIL,
            "company_phone": settings.INVOICE_COMPANY_PHONE,
        },
    )


@login_required
@require_GET
def invoice_pdf_download_view(request, pk: int):
    """Download invoice PDF (generates synchronously on-demand if async thread hasn't finished)."""
    invoice = get_object_or_404(Invoice, pk=pk)
    if not _can_view_invoice(request.user, invoice):
        raise PermissionDenied(_("You do not have permission to download this invoice."))

    if not invoice.file or invoice.status == InvoiceStatus.GENERATING:
        InvoiceService.generate_pdf_for_invoice(invoice.pk)
        invoice.refresh_from_db()

    if invoice.file:
        try:
            return FileResponse(
                invoice.file.open("rb"),
                as_attachment=True,
                filename=f"{invoice.invoice_no}.pdf",
                content_type="application/pdf",
            )
        except OSError:
            pass

    pdf_bytes = InvoiceService.render_pdf_bytes(invoice)
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{invoice.invoice_no}.pdf"'
    return resp


@login_required
@require_GET
def invoice_status_api(request, pk: int):
    """Lightweight polling endpoint while invoice PDF is generating asynchronously."""
    invoice = get_object_or_404(Invoice, pk=pk)
    if not _can_view_invoice(request.user, invoice):
        return JsonResponse({"error": "Forbidden"}, status=403)
    return JsonResponse({
        "ok": True,
        "status": invoice.status,
        "ready": bool(invoice.file and invoice.status in (InvoiceStatus.ISSUED, InvoiceStatus.REFUNDED)),
    })
